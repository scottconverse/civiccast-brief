"""Voice diarization: who spoke when, as voice labels on the caption lines.

1. The meeting audio is fetched once with yt-dlp (CivicCast Brief's private yt-dlp runtime), as
   16 kHz mono WAV.
2. The diarizer copied into CivicCast Brief from textflowkit runs as a child process
   (``python -m civiccast_brief.speech diarize``), from the local model cache, offline. It needs
   the optional ``diarize`` extra. It writes diarization.json: a list of (start, end, label)
   spans.
3. Each caption line gets the voice that overlaps it most. Labels are renumbered "voice 01",
   "voice 02", ... in order of first appearance.

A voice label is not a name: it says two lines are the same voice, never who that is. Names still
come only from the roll call (speakers.py).
"""

from __future__ import annotations

import json
import subprocess
import sys
import wave
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from civiccast_brief.meeting.capture import CaptureError, ytdlp
from civiccast_brief.meeting.transcript import Segment
from civiccast_brief.speech.windows_process import hidden_process_kwargs

#: The speech program, run by the same Python that runs CivicCast Brief.
SPEECH = [sys.executable, "-m", "civiccast_brief.speech"]
AUDIO_TIMEOUT_S = 1800
DIARIZE_TIMEOUT_S = 7200


class DiarizeError(RuntimeError):
    """Audio fetch or diarization failed, with the reason."""


@dataclass(frozen=True)
class Span:
    start: float
    end: float
    label: str


def fetch_audio(
    video_id: str,
    work_dir: Path,
    *,
    python: str | None = None,
    expected_seconds: float | None = None,
) -> Path:
    """The meeting audio as ``<work_dir>/<video_id>.wav``. Reused when it is already there."""
    work_dir.mkdir(parents=True, exist_ok=True)
    wav = work_dir / f"{video_id}.wav"
    if wav.exists() and wav.stat().st_size > 0:
        if expected_seconds is not None:
            _check_audio(wav, expected_seconds)
        return wav
    if expected_seconds is None:
        return _download_audio(video_id, work_dir, python, strict=False)
    with TemporaryDirectory(prefix=".youtube-audio-", dir=work_dir) as scratch:
        downloaded = _download_audio(video_id, Path(scratch), python, strict=True)
        _check_audio(downloaded, expected_seconds)
        downloaded.replace(wav)
    return wav


def _download_audio(video_id: str, work_dir: Path, python: str | None, *, strict: bool) -> Path:
    try:
        tool = ytdlp(python)
    except CaptureError as exc:
        raise DiarizeError(str(exc)) from exc
    argv = [
        tool.python,
        "-I",
        "-m",
        "yt_dlp",
        "-q",
        "--no-progress",
    ]
    if strict:
        # yt-dlp otherwise skips unavailable fragments and may return partial audio successfully.
        argv.extend(["--abort-on-unavailable-fragments", "--no-playlist"])
        if tool.js_runtime:
            argv.extend(["--js-runtimes", tool.js_runtime])
    argv += [
        "-f",
        "bestaudio",
        "-x",
        "--audio-format",
        "wav",
        "--postprocessor-args",
        "ffmpeg:-ac 1 -ar 16000",
        "-o",
        str(work_dir / "%(id)s.%(ext)s"),
        f"https://www.youtube.com/watch?v={video_id}",
    ]
    wav = work_dir / f"{video_id}.wav"
    try:
        done = subprocess.run(
            argv,
            capture_output=True,
            timeout=AUDIO_TIMEOUT_S,
            check=False,
            **hidden_process_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DiarizeError(f"could not run yt-dlp for the audio: {exc}") from exc
    if done.returncode != 0 or not wav.exists():
        if strict:
            # yt-dlp's error can contain a temporary media URL.
            raise DiarizeError(f"audio fetch failed for {video_id} (exit {done.returncode})")
        tail = done.stderr.decode("utf-8", errors="replace").strip().splitlines()[-1:]
        raise DiarizeError(f"audio fetch failed for {video_id}: {tail}")
    return wav


def _check_audio(wav: Path, expected_seconds: float) -> None:
    """Reject incomplete audio before speech or diarization reads it."""
    try:
        with wave.open(str(wav), "rb") as source:
            frames = source.getnframes()
            duration = frames / source.getframerate()
            if frames == 0:
                raise ValueError("empty WAV")
            source.setpos(frames - 1)
            if len(source.readframes(1)) != source.getnchannels() * source.getsampwidth():
                raise ValueError("truncated WAV")
    except (OSError, EOFError, ValueError, wave.Error) as exc:
        raise DiarizeError(f"invalid audio for {wav.stem}: {exc}") from exc
    if abs(duration - expected_seconds) > 10:
        raise DiarizeError(
            f"incomplete or changed audio for {wav.stem}: {duration:.0f}s of "
            f"{expected_seconds:.0f}s expected"
        )


def run_diarization(audio: Path, out_json: Path) -> dict[str, Any]:
    """Run the speech program's diarizer on ``audio`` into ``out_json``. Reused when it exists."""
    if not out_json.exists():
        argv = [*SPEECH, "diarize", str(audio), str(out_json)]
        try:
            done = subprocess.run(
                argv,
                capture_output=True,
                timeout=DIARIZE_TIMEOUT_S,
                check=False,
                **hidden_process_kwargs(),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DiarizeError(f"could not run the diarizer: {exc}") from exc
        lines = done.stdout.decode("utf-8", errors="replace").strip().splitlines()
        payload = json.loads(lines[-1]) if lines else {"error": "no output from the diarizer"}
        if done.returncode != 0 or "error" in payload or not out_json.exists():
            raise DiarizeError(f"diarization failed: {payload.get('error', payload)}")
    return dict(json.loads(out_json.read_text(encoding="utf-8")))


def spans_from(data: dict[str, Any]) -> list[Span]:
    return [Span(float(t["start"]), float(t["end"]), str(t["speaker"])) for t in data["turns"]]


def assign_voices(segments: list[Segment], spans: list[Span]) -> dict[str, Any]:
    """Give each caption line the voice that overlaps it most; lines no voice overlaps get none.

    Spans are sorted by start, so one forward pass is enough. Returns counts for the report.
    """
    ordered = sorted(spans, key=lambda s: (s.start, s.end))
    names: dict[str, str] = {}
    first = 0
    labelled = 0
    for segment in segments:
        while first < len(ordered) and ordered[first].end <= segment.start:
            first += 1
        best: Span | None = None
        best_overlap = 0.0
        for span in ordered[first:]:
            if span.start >= segment.end:
                break
            amount = min(segment.end, span.end) - max(segment.start, span.start)
            if amount > best_overlap:
                best, best_overlap = span, amount
        if best is None:
            segment.voice = None
            continue
        if best.label not in names:
            names[best.label] = f"voice {len(names) + 1:02d}"
        segment.voice = names[best.label]
        labelled += 1
    return {
        "voices": len(names),
        "segments_with_voice": labelled,
        "segments_without_voice": len(segments) - labelled,
        "labels": names,
    }


def not_run(reason: str) -> dict[str, Any]:
    return {"status": "not run", "reason": reason}
