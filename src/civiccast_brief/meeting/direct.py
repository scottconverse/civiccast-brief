"""Capture a meeting from a source's own media address and its public caption file.

CivicClerk, eScribe and Vimeo listings name a direct MP4 or HLS address. The source usually
also publishes the captions it made for the meeting (CivicClerk's closed-caption URL, eScribe's
iSiLive ``.vtt`` beside the MP4, a Vimeo text track). That file is the transcript: it is
downloaded into ``raw/`` and parsed with the same WebVTT reader the archives use.

A source that lists media but no caption file (Erie and Superior's CivicClerk MP4s do not) is
transcribed on this machine: the audio is fetched with ffmpeg, and the local speech program
(``python -m civiccast_brief.speech transcribe``) turns it into the same caption items, through
the helpers of :mod:`civiccast_brief.record.stt.textflowkit` that the record pipeline uses. No
hosted model is called and nothing beyond the source's own media is downloaded. A meeting with
neither captions nor media stops the run with that reason.

The media address is also what ``--diarize`` asks for audio, as Granicus and Cablecast do.
"""

from __future__ import annotations

import http.client
import re
import subprocess
import urllib.request
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from civiccast_brief.record.captions.parse import CaptionParseError, parse_vtt
from civiccast_brief.record.stt.textflowkit import (
    parse_textflowkit_json,
    speech_command,
    textflowkit_argv,
    transcription_timeout_s,
)
from civiccast_brief.speech.windows_process import hidden_process_kwargs

FETCH_TIMEOUT_S = 120
AUDIO_TIMEOUT_S = 3600
#: The largest caption file read. A real four-hour meeting's, with a time on each word, is 2 MB.
CAPTION_BYTES = 50_000_000
#: The most audio kept: 24 hours of 16 kHz mono WAV. The longest meeting seen is 6 h 15 min.
AUDIO_BYTES = 24 * 3600 * 16000 * 2

#: How far the audio may fall short of the recording's stated length: a minute, or this share of a
#: long one. A stream with a few lost parts is still the meeting.
SHORT_S = 60.0
SHORT_SHARE = 0.05
#: What ffmpeg says about its input: the length it states, that the length is only a guess, and
#: that a part of it did not come.
_LENGTH_RE = re.compile(rb"^\s*Duration: (\d+):(\d\d):(\d\d(?:\.\d+)?)", re.MULTILINE)
_LENGTH_GUESSED = b"Estimating duration from bitrate"
_READ_ERROR_RE = re.compile(rb"Stream ends prematurely|: partial file|Failed to open segment")
#: How far into the recording it had come, on its last line.
_REACHED_RE = re.compile(rb"\btime=(\d+):(\d\d):(\d\d(?:\.\d+)?)")
#: The file beside the audio that says how it is short of the recording's length.
SHORT_NOTE = ".short.txt"
#: Two tries that end this near each other ended at the same place.
SAME_S = 2.0
#: Fetches the recording once more, to the path given; returns what ffmpeg said.
Fetch = Callable[[Path], bytes]

#: The name the audio fetch gives, in the usual crawler form; some video hosts refuse
#: ffmpeg's own name.
FETCH_USER_AGENT = "Mozilla/5.0 (compatible; CivicCastBrief; +https://civiccastbrief.org)"

#: The reason recorded when a direct-media meeting has no media address at all.
NO_MEDIA = "the source lists no playable media for this meeting"

#: How one child process is run. Tests pass a fake that writes the transcript the speech
#: program would have written, so no test runs a model or reaches the network.
Runner = Callable[[list[str], float], subprocess.CompletedProcess[bytes]]


def input_args(media_url: str) -> list[str]:
    """ffmpeg's input arguments for a media address, naming this program on an HTTP fetch."""
    if media_url.lower().startswith(("http://", "https://")):
        return ["-user_agent", FETCH_USER_AGENT, "-i", media_url]
    return ["-i", media_url]


class DirectError(RuntimeError):
    """A caption file or media address could not be read, with the reason."""


@dataclass
class DirectCapture:
    caption_file: Path
    caption_reused: bool
    items: list[dict[str, Any]]
    #: True when the lines came from this machine's speech program rather than the source.
    transcribed: bool = False


def is_web_address(url: str) -> bool:
    """Whether ``url`` is http or https. A listing gives the address, and a ``file:`` address or
    a network path would read this computer or send its sign-in to another one."""
    try:
        parts = urlsplit(url)
        return parts.scheme in ("http", "https") and bool(parts.hostname)
    except ValueError:
        return False


def _need_web_address(url: str) -> None:
    if not is_web_address(url):
        raise DirectError(f"{url} is not a web address (http or https), so it was not opened")


def _fetch(url: str) -> str:
    _need_web_address(url)
    request = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_S) as response:
            content = response.read(CAPTION_BYTES + 1)
            if len(content) <= CAPTION_BYTES:
                # A read with a size returns a body cut off on the way as if it were whole. A
                # read of the rest, which is empty for a whole body, raises IncompleteRead.
                content += response.read()
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise DirectError(f"could not fetch {url}: {exc}") from exc
    if len(content) > CAPTION_BYTES:
        raise DirectError(f"{url} is larger than {CAPTION_BYTES} bytes, too large for captions")
    return content.decode("utf-8-sig", errors="replace")


def capture(
    media_url: str,
    captions_url: str | None,
    raw_dir: Path,
    *,
    meeting_id: str = "",
) -> DirectCapture:
    """The meeting's captions, saved in ``raw_dir`` and parsed. Reused when already saved.

    The source's own caption file is read when it lists one. Otherwise the audio of
    ``media_url`` is transcribed on this machine; a meeting with no media address cannot run.
    """
    name = meeting_id or "meeting"
    if media_url:
        # Checked also when there are captions: the site takes its picture from this address.
        _need_web_address(media_url)
    if not captions_url:
        if not media_url:
            raise DirectError(f"{name} cannot run: {NO_MEDIA}")
        return transcribe(media_url, raw_dir, name)
    raw_dir.mkdir(parents=True, exist_ok=True)
    caption_file = raw_dir / "captions.vtt"
    reused = caption_file.exists() and caption_file.stat().st_size > 0
    if not reused:
        text = _fetch(captions_url)
        if not text.strip():
            raise DirectError(f"the caption file for {name} is empty ({captions_url})")
        caption_file.write_text(text, encoding="utf-8", newline="\n")
    try:
        items = [
            {"start_ms": s.start_ms, "end_ms": s.end_ms, "text": s.text}
            for s in parse_vtt(caption_file.read_bytes())
        ]
    except CaptionParseError as exc:
        raise DirectError(f"the caption file for {name} could not be read: {exc}") from exc
    if not items:
        raise DirectError(f"the caption file for {name} holds no caption lines ({captions_url})")
    return DirectCapture(caption_file=caption_file, caption_reused=reused, items=items)


def _run(argv: list[str], timeout_s: float) -> subprocess.CompletedProcess[bytes]:
    """Run the speech program as a child of this process."""
    return subprocess.run(
        argv, capture_output=True, timeout=timeout_s, check=False, **hidden_process_kwargs()
    )


def _wav_seconds(path: Path) -> float | None:
    """How long the WAV is, in seconds, or None when it cannot be read."""
    try:
        with wave.open(str(path), "rb") as handle:
            rate = handle.getframerate()
            return handle.getnframes() / rate if rate else None
    except (OSError, EOFError, wave.Error):
        return None


def _transcript_file(stdout: bytes, out_dir: Path) -> Path | None:
    """The JSON file the speech program wrote: the path it printed, else the newest here."""
    text = stdout.decode("utf-8", errors="replace") if stdout else ""
    for line in text.splitlines():
        candidate = line.strip().strip("'\"")
        if not candidate.endswith(".json"):
            continue
        path = Path(candidate)
        if not path.is_absolute():
            path = out_dir / candidate
        if path.is_file():
            return path
    written = [entry for entry in out_dir.glob("*.json") if entry.is_file()]
    return max(written, key=lambda entry: entry.stat().st_mtime) if written else None


def transcribe(
    media_url: str,
    raw_dir: Path,
    meeting_id: str,
    *,
    audio: Path | None = None,
    ffmpeg: str = "ffmpeg",
    speech: list[str] | None = None,
    runner: Runner | None = None,
) -> DirectCapture:
    """Transcribe the meeting's audio on this machine, as caption items.

    The audio comes from ``fetch_audio`` (16 kHz mono WAV; the video is not downloaded), and
    the speech program is the one the record pipeline runs. Its JSON is kept in
    ``raw/transcript/`` and reused on a later run. A failed or empty transcription stops the
    run with its reason.
    """
    out_dir = raw_dir / "transcript"
    name = meeting_id or "meeting"
    reused: list[Path] = (
        sorted(out_dir.glob("*.json"), key=lambda entry: entry.stat().st_mtime)
        if out_dir.is_dir()
        else []
    )
    if reused:
        transcript_file = reused[-1]
    else:
        if audio is None:
            audio = fetch_audio(media_url, raw_dir / "audio", name, ffmpeg=ffmpeg)
        out_dir.mkdir(parents=True, exist_ok=True)
        argv = [*(speech or speech_command()), *textflowkit_argv(str(audio), str(out_dir))[1:]]
        run = runner or _run
        try:
            done = run(argv, transcription_timeout_s(_wav_seconds(audio)))
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DirectError(f"could not run the speech program for {name}: {exc}") from exc
        if done.returncode != 0:
            tail = done.stderr.decode("utf-8", errors="replace").strip().splitlines()[-1:]
            raise DirectError(f"transcription failed for {name}: {tail}")
        found = _transcript_file(done.stdout, out_dir)
        if found is None:
            raise DirectError(f"the speech program wrote no transcript for {name}")
        transcript_file = found
    try:
        segments = parse_textflowkit_json(transcript_file.read_bytes())
    except (CaptionParseError, OSError) as exc:
        raise DirectError(f"the transcript for {name} could not be read: {exc}") from exc
    items = [
        {"start_ms": segment.start_ms, "end_ms": segment.end_ms, "text": segment.text}
        for segment in segments
    ]
    if not items:
        raise DirectError(f"the speech program transcribed {name} to no lines")
    return DirectCapture(
        caption_file=transcript_file,
        caption_reused=bool(reused),
        items=items,
        transcribed=True,
    )


def _seconds(clock: tuple[bytes, ...]) -> float:
    hours, minutes, seconds = clock
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _stated_seconds(said: bytes) -> float | None:
    """The recording's length as ffmpeg read it from the media, or None when it has none."""
    match = _LENGTH_RE.search(said)
    if match is None or _LENGTH_GUESSED in said:
        return None
    return _seconds(match.groups())


def _sound_seconds(media_url: str, ffmpeg: str) -> float | None:
    """The length of the recording's sound alone, or None when the media does not give it."""
    ffprobe = str(Path(ffmpeg).with_name(Path(ffmpeg).name.replace("ffmpeg", "ffprobe")))
    argv = [ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=duration"]
    argv += ["-of", "default=nw=1:nk=1", *input_args(media_url)]
    try:
        done = subprocess.run(
            argv,
            capture_output=True,
            timeout=FETCH_TIMEOUT_S,
            check=False,
            **hidden_process_kwargs(),
        )
        return float(done.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None


def _is_short(got: float, stated: float) -> bool:
    return stated - got > max(SHORT_S, stated * SHORT_SHARE)


def _reached_seconds(said: bytes) -> float:
    """The time in the recording at which ffmpeg stopped. A gap in the sound does not count
    against it."""
    times = _REACHED_RE.findall(said)
    return _seconds(times[-1]) if times else 0.0


def _ends_early_at_the_source(got: float, stated: float, said: bytes, sound: float | None) -> bool:
    """Whether the recording itself has less sound than picture: a gap, or an early end."""
    if not _is_short(_reached_seconds(said), stated):
        return True
    return sound is not None and not _is_short(got, sound)


def _whole(
    part: Path, said: bytes, meeting_id: str, sound: Callable[[], float | None], again: Fetch
) -> str:
    """Raise when ``part`` is only the start of the recording. Returns how a complete one is short
    of its stated length, or "". ffmpeg ends with exit code 0 when
    the connection drops, so what it got is measured.

    Being short is not enough: a complete recording can have less sound than its stated length.
    It is refused when ffmpeg had read errors too, or when a second try ends somewhere else."""
    got = _wav_seconds(part)
    stated = _stated_seconds(said)
    broken = _READ_ERROR_RE.search(said) is not None
    if got is None or stated is None:
        if broken:
            arrived = f"only {got / 60:.0f} min of it" if got is not None else "only a part of it"
            raise DirectError(
                f"the recording of {meeting_id} is not whole: {arrived} arrived before the "
                "connection ended"
            )
        print(
            f"[{meeting_id}] audio: the source states no length, so it could not be checked "
            "that the recording is whole"
        )
        return ""
    if not _is_short(got, stated):
        return ""
    if not broken and not _ends_early_at_the_source(got, stated, said, sound()):
        other = part.with_suffix(".again.wav")
        try:
            broken = _READ_ERROR_RE.search(again(other)) is not None
            second = _wav_seconds(other)
            if second is not None and not _is_short(second, stated):
                other.replace(part)
                return ""
            broken = broken or second is None or abs(second - got) > SAME_S
        finally:
            other.unlink(missing_ok=True)
    if broken:
        raise DirectError(
            f"the recording of {meeting_id} is not whole: only {got / 60:.0f} min of its "
            f"{stated / 60:.0f} min arrived"
        )
    short = (
        f"{got / 60:.0f} min of sound for a recording of {stated / 60:.0f} min; the source has "
        "no more, so it is used as it is"
    )
    print(f"[{meeting_id}] audio: {short}")
    return short


def short_recordings(folder: Path) -> list[str]:
    """What :func:`fetch_audio` noted, for a meeting folder's report, about a recording with less
    sound than its length. The audio is fetched to transcribe it, to label voices, or both."""
    notes = [*folder.glob(f"raw/audio/*{SHORT_NOTE}"), *folder.glob(f"audio/*{SHORT_NOTE}")]
    return list(dict.fromkeys(note.read_text(encoding="utf-8") for note in notes))


def _download(media_url: str, part: Path, meeting_id: str, ffmpeg: str) -> bytes:
    """Write the recording's sound to ``part``. Returns what ffmpeg said."""
    argv = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "info",  # the recording's stated length is an info line
        "-y",
        *input_args(media_url),
        "-vn",
        "-ac",
        "1",
    ]
    argv += ["-ar", "16000", "-fs", str(AUDIO_BYTES), str(part)]
    try:
        done = subprocess.run(
            argv,
            capture_output=True,
            timeout=AUDIO_TIMEOUT_S,
            check=False,
            **hidden_process_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DirectError(f"could not run ffmpeg for the audio: {exc}") from exc
    if done.returncode != 0 or not part.exists():
        tail = done.stderr.decode("utf-8", errors="replace").strip().splitlines()[-1:]
        raise DirectError(f"audio fetch failed for {meeting_id}: {tail}")
    if part.stat().st_size >= AUDIO_BYTES:
        # ffmpeg stopped at the limit, so the end of the recording is missing.
        part.unlink()
        raise DirectError(f"the recording of {meeting_id} is longer than 24 hours of audio")
    return done.stderr


def fetch_audio(media_url: str, work_dir: Path, meeting_id: str, *, ffmpeg: str = "ffmpeg") -> Path:
    """The meeting audio as 16 kHz mono WAV, ``<work_dir>/<meeting id>.wav``. Reused when present."""
    work_dir.mkdir(parents=True, exist_ok=True)
    wav = work_dir / f"{meeting_id}.wav"
    if wav.exists() and wav.stat().st_size > 0:
        return wav
    _need_web_address(media_url)
    part = wav.with_suffix(".part.wav")
    said = _download(media_url, part, meeting_id, ffmpeg)
    try:
        short = _whole(
            part,
            said,
            meeting_id,
            sound=lambda: _sound_seconds(media_url, ffmpeg),
            again=lambda other: _download(media_url, other, meeting_id, ffmpeg),
        )
    except DirectError:
        part.unlink()
        raise
    note = work_dir / f"{meeting_id}{SHORT_NOTE}"
    if short:
        note.write_text(short, encoding="utf-8")
    else:
        note.unlink(missing_ok=True)
    part.replace(wav)
    return wav
