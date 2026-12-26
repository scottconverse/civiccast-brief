"""Direct-media capture: the source's captions, or this machine's speech program.

Every test uses fakes: no network, no GPU and no real transcription.
"""

import io
import json
import socket
import subprocess
import threading
import wave
from pathlib import Path

import pytest

from civiccast_brief.meeting import cablecast, direct, granicus


def _audio(monkeypatch):
    """A stand-in for fetch_audio that writes an empty WAV where the real one would go."""

    def fetch_audio(media_url, work_dir, meeting_id, *, ffmpeg="ffmpeg"):
        work_dir.mkdir(parents=True, exist_ok=True)
        wav = work_dir / f"{meeting_id}.wav"
        wav.write_bytes(b"RIFF")
        return wav

    monkeypatch.setattr(direct, "fetch_audio", fetch_audio)


def _runner(argv_seen: list[list[str]], segments=None):
    """A stand-in for the speech program: writes its JSON and prints the path."""
    written = segments if segments is not None else [{"start": 1.0, "end": 2.5, "text": "Hello"}]

    def run(argv, timeout_s):
        argv_seen.append(argv)
        out_dir = Path(argv[argv.index("--output-dir") + 1])
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / "meeting.json"
        path.write_text(json.dumps({"segments": written}), encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0, stdout=f"{path}\n".encode(), stderr=b"")

    return run


def test_a_meeting_without_captions_is_transcribed_from_its_audio(tmp_path, monkeypatch):
    _audio(monkeypatch)
    seen: list[list[str]] = []

    captured = direct.transcribe(
        "https://cdn.test/9.mp4", tmp_path / "raw", "civicclerk-erieco-9", runner=_runner(seen)
    )

    assert captured.transcribed is True
    assert captured.caption_reused is False
    assert captured.caption_file.name == "meeting.json"
    assert captured.items == [{"start_ms": 1000, "end_ms": 2500, "text": "Hello"}]
    assert "transcribe" in seen[0]
    speech = direct.speech_command()
    assert seen[0][: len(speech)] == speech


def test_the_timeout_comes_from_the_wav_length(tmp_path, monkeypatch):
    wav = tmp_path / "meeting-9.wav"
    with wave.open(str(wav), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * 32000)  # two seconds at 16 kHz
    monkeypatch.setattr(direct, "fetch_audio", lambda *a, **k: wav)
    timeouts: list[float] = []

    def run(argv, timeout_s):
        timeouts.append(timeout_s)
        out_dir = Path(argv[argv.index("--output-dir") + 1])
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / "meeting.json"
        path.write_text(
            json.dumps({"segments": [{"start": 1.0, "end": 2.5, "text": "Hello"}]}),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(argv, 0, stdout=f"{path}\n".encode(), stderr=b"")

    direct.transcribe("https://cdn.test/9.mp4", tmp_path / "raw", "meeting-9", runner=run)

    assert timeouts == [direct.transcription_timeout_s(2.0)]


def test_a_saved_transcript_is_reused_without_running_the_speech_program(tmp_path, monkeypatch):
    _audio(monkeypatch)
    raw = tmp_path / "raw"
    direct.transcribe("https://cdn.test/9.mp4", raw, "meeting-9", runner=_runner([]))

    def refuse(argv, timeout_s):
        raise AssertionError("the speech program ran again")

    again = direct.transcribe("https://cdn.test/9.mp4", raw, "meeting-9", runner=refuse)

    assert again.caption_reused is True
    assert again.transcribed is True
    assert again.items[0]["text"] == "Hello"


def test_an_empty_transcription_is_a_failure_with_the_reason(tmp_path, monkeypatch):
    _audio(monkeypatch)

    with pytest.raises(direct.DirectError, match="transcribed .* to no lines"):
        direct.transcribe(
            "https://cdn.test/9.mp4", tmp_path / "raw", "meeting-9", runner=_runner([], segments=[])
        )


def test_a_failed_speech_program_is_a_failure_with_the_reason(tmp_path, monkeypatch):
    _audio(monkeypatch)

    def failed(argv, timeout_s):
        return subprocess.CompletedProcess(argv, 1, stdout=b"", stderr=b"model load failed\n")

    with pytest.raises(direct.DirectError, match="transcription failed.*model load failed"):
        direct.transcribe("https://cdn.test/9.mp4", tmp_path / "raw", "meeting-9", runner=failed)


def test_capture_reads_captions_when_listed_and_transcribes_otherwise(tmp_path, monkeypatch):
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHello town\n"
    monkeypatch.setattr(direct, "_fetch", lambda url: vtt)

    listed = direct.capture("https://cdn.test/9.mp4", "https://cdn.test/9.vtt", tmp_path / "raw")
    assert listed.transcribed is False
    assert listed.items[0]["text"] == "Hello town"

    transcribed = direct.DirectCapture(Path("transcript.json"), False, [], transcribed=True)
    monkeypatch.setattr(direct, "transcribe", lambda *a, **k: transcribed)
    assert direct.capture("https://cdn.test/9.mp4", None, tmp_path / "other") is transcribed

    with pytest.raises(direct.DirectError, match=direct.NO_MEDIA):
        direct.capture("", None, tmp_path / "none")


NOT_WEB = [
    "file:///C:/Users/x/secret.mp4",
    "C:/Users/x/secret.mp4",
    r"\\server\share\meeting.mp4",
    "//server/share/meeting.mp4",
    "ftp://cdn.test/9.mp4",
    "https:///9.mp4",
    "https://[/9.mp4",
]


@pytest.mark.parametrize("address", NOT_WEB)
def test_a_media_address_that_is_not_on_the_web_is_never_opened(tmp_path, monkeypatch, address):
    monkeypatch.setattr(direct.subprocess, "run", lambda *a, **k: pytest.fail("ffmpeg was run"))
    with pytest.raises(direct.DirectError, match="not a web address"):
        direct.fetch_audio(address, tmp_path, "meeting-9")


@pytest.mark.parametrize("address", NOT_WEB)
def test_a_caption_address_that_is_not_on_the_web_is_never_opened(tmp_path, monkeypatch, address):
    monkeypatch.setattr(
        direct.urllib.request, "urlopen", lambda *a, **k: pytest.fail("the address was opened")
    )
    with pytest.raises(direct.DirectError, match="not a web address"):
        direct.capture("https://cdn.test/9.mp4", address, tmp_path)


def test_captions_are_read_up_to_the_limit_and_not_past_it(monkeypatch):
    body = b"WEBVTT\n\n"
    monkeypatch.setattr(direct.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(body))
    monkeypatch.setattr(direct, "CAPTION_BYTES", len(body), raising=False)
    assert direct._fetch("https://cdn.test/9.vtt") == "WEBVTT\n\n"
    monkeypatch.setattr(direct, "CAPTION_BYTES", len(body) - 1)
    with pytest.raises(direct.DirectError, match="larger than"):
        direct._fetch("https://cdn.test/9.vtt")


@pytest.mark.parametrize("address", NOT_WEB)
def test_a_meeting_with_captions_still_needs_a_web_address_for_its_media(
    tmp_path, monkeypatch, address
):
    monkeypatch.setattr(direct, "_fetch", lambda url: pytest.fail("the captions were read"))
    with pytest.raises(direct.DirectError, match="not a web address"):
        direct.capture(address, "https://cdn.test/9.vtt", tmp_path / "raw")
    assert not (tmp_path / "raw").exists()


def answer_once(answer: bytes) -> str:
    """The address of a server on this computer that sends ``answer`` once and hangs up."""
    server = socket.create_server(("127.0.0.1", 0))

    def run() -> None:
        with server, server.accept()[0] as caller:
            caller.recv(9999)
            caller.sendall(answer)

    threading.Thread(target=run, daemon=True).start()
    return f"http://127.0.0.1:{server.getsockname()[1]}/c.vtt"


CUES = b"WEBVTT\n\n00:01.000 --> 00:02.000\nHello town\n"
CHUNK = b"%x\r\n%s\r\n" % (len(CUES), CUES)
SIZED = b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s"
CHUNKED = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"


@pytest.mark.parametrize(
    "answer",
    [
        SIZED % (len(CUES) + 1000, CUES),
        CHUNKED + CHUNK,
        CHUNKED + CHUNK + b"400\r\nmore",
        b"not http\r\n\r\n",
    ],
    ids=["length", "chunked", "inside a chunk", "no status line"],
)
def test_captions_cut_off_on_the_way_are_an_error_and_not_saved(tmp_path, answer):
    with pytest.raises(direct.DirectError, match="could not fetch"):
        direct.capture("https://cdn.test/9.mp4", answer_once(answer), tmp_path)
    assert not (tmp_path / "captions.vtt").exists()


@pytest.mark.parametrize("module", [granicus, cablecast])
def test_a_granicus_or_cablecast_page_cut_off_on_the_way_is_their_own_error(module):
    error = granicus.GranicusError if module is granicus else cablecast.CablecastError
    with pytest.raises(error, match="could not fetch"):
        module._fetch(answer_once(SIZED % (len(CUES) + 1000, CUES)))


@pytest.mark.parametrize("answer", [SIZED % (len(CUES), CUES), CHUNKED + CHUNK + b"0\r\n\r\n"])
def test_captions_that_arrive_whole_are_read(tmp_path, answer):
    found = direct.capture("https://cdn.test/9.mp4", answer_once(answer), tmp_path)
    assert found.items[0]["text"] == "Hello town"


def test_audio_that_reaches_the_limit_is_refused_not_cut_short(tmp_path, monkeypatch):
    size = 100

    def ffmpeg(argv, **_):
        assert argv[argv.index("-fs") + 1] == "100"
        Path(argv[-1]).write_bytes(b"x" * size)
        return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(direct, "AUDIO_BYTES", 100, raising=False)
    monkeypatch.setattr(direct.subprocess, "run", ffmpeg)
    with pytest.raises(direct.DirectError, match="longer than"):
        direct.fetch_audio("https://cdn.test/9.mp4", tmp_path, "meeting-9")
    assert list(tmp_path.iterdir()) == []

    size = 99
    assert direct.fetch_audio("HTTP://cdn.test/9.mp4", tmp_path, "meeting-9").exists()


def test_real_meetings_fit_under_the_limits():
    """The four-hour meeting's caption file in tests/record, and a meeting of 6 h 15 min 1 s."""
    evidence = Path(__file__).parents[1] / "record/evidence/youtube/captions-vtt"
    assert (evidence / "3qfQAkAAC9U.en.vtt").stat().st_size * 20 < direct.CAPTION_BYTES
    assert 22501 * 16000 * 2 * 3 < direct.AUDIO_BYTES


def test_input_args_names_the_program_only_on_an_http_fetch():
    assert direct.input_args("https://x/a.mp4") == [
        "-user_agent",
        direct.FETCH_USER_AGENT,
        "-i",
        "https://x/a.mp4",
    ]
    assert direct.input_args("C:/a.mp4") == ["-i", "C:/a.mp4"]


def test_the_audio_fetch_names_the_program_to_the_host(tmp_path, monkeypatch):
    seen = {}

    def run(argv, **kw):
        seen["argv"] = argv
        Path(argv[-1]).write_bytes(b"wav")
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setattr(direct.subprocess, "run", run)
    direct.fetch_audio("https://x/a.mp4", tmp_path / "audio", "m1")
    argv = seen["argv"]
    assert argv[argv.index("-user_agent") + 1] == direct.FETCH_USER_AGENT
    assert argv.index("-user_agent") < argv.index("-i")


HOUR = b"Input #0, mov,mp4 from 'x':\n  Duration: 01:00:00.00, start: 0.000000, bitrate: 54 kb/s\n"
CUT = b"[http @ 0] Stream ends prematurely at 2400257, should be 4800514\n"
GUESS = b"[mp3 @ 0] Estimating duration from bitrate, this may be inaccurate\n"


def _fetch_audio(
    tmp_path, monkeypatch, *, got_s: int, said: bytes, track: bytes = b"3600.0\n", again_s: int = 0
):
    """fetch_audio over an ffmpeg that writes ``got_s`` seconds (``again_s`` from the second try
    on) and says ``said``, and an ffprobe that says ``track`` is the length of the sound."""
    lengths = iter([got_s])

    def run(argv, **_):
        if argv[0] == "ffprobe":
            return subprocess.CompletedProcess(argv, 0, stdout=track, stderr=b"")
        with wave.open(argv[-1], "wb") as out:
            out.setparams((1, 2, 10, 0, "NONE", ""))
            out.writeframes(b"\0\0" * 10 * next(lengths, again_s or got_s))
        return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=said)

    monkeypatch.setattr(direct.subprocess, "run", run)
    return direct.fetch_audio("https://cdn.test/9.mp4", tmp_path, "meeting-9")


PART = b"[in#0/mov @ 0] stream 1, offset 0x27f99f: partial file\n"
LOST = b"[in#0 @ 0] Failed to open segment 7 of playlist 0\n"


@pytest.mark.parametrize(
    ("said", "track"),
    [(HOUR + CUT, b"3600.0\n"), (HOUR + PART, b""), (HOUR + LOST, b""), (GUESS + HOUR + CUT, b"")]
    + [(CUT, b"")],
    ids=["cut answer", "cut file", "lost parts", "guessed length, cut answer", "no length"],
)
def test_a_recording_cut_off_on_the_way_is_refused_and_not_kept(tmp_path, monkeypatch, said, track):
    """ffmpeg ends with exit code 0 when the connection drops or the file stops short."""
    with pytest.raises(direct.DirectError, match="meeting-9 is not whole: only 30 min"):
        _fetch_audio(tmp_path, monkeypatch, got_s=1800, said=said, track=track)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("got_s", "said", "track"),
    [(3600, HOUR, b""), (3450, HOUR, b""), (3600, HOUR + CUT, b"")],
    ids=["whole", "a little short", "only the end bytes"],
)
def test_a_whole_recording_is_kept(tmp_path, monkeypatch, capsys, got_s, said, track):
    assert _fetch_audio(tmp_path, monkeypatch, got_s=got_s, said=said, track=track).exists()
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("said", [b"  Duration: N/A, bitrate: N/A\n", GUESS + HOUR])
def test_a_recording_with_no_stated_length_is_kept_and_the_log_says_so(
    tmp_path, monkeypatch, capsys, said
):
    assert _fetch_audio(tmp_path, monkeypatch, got_s=1800, said=said).exists()
    assert "the source states no length" in capsys.readouterr().out


GAP = b"size=   12498KiB time=01:00:00.00 bitrate= 170.6kbits/s\n"


@pytest.mark.parametrize(
    ("said", "track"),
    [(HOUR, b"1800.5\n"), (HOUR + GAP, b"3600.0\n"), (HOUR, b"3600.0\n"), (HOUR, b"N/A\n")],
    ids=[
        "the sound track is shorter",
        "a gap",
        "the same twice",
        "no track length, the same twice",
    ],
)
def test_a_complete_recording_with_less_sound_than_picture_is_kept_and_reported(
    tmp_path, monkeypatch, capsys, said, track
):
    assert _fetch_audio(tmp_path, monkeypatch, got_s=1800, said=said, track=track).exists()
    said_line = capsys.readouterr().out
    assert "30 min of sound for a recording of 60 min" in said_line and "meeting-9" in said_line
    assert sorted(p.name for p in tmp_path.iterdir()) == ["meeting-9.short.txt", "meeting-9.wav"]


@pytest.mark.parametrize("folder", ["raw/audio", "audio"])
def test_what_was_short_is_there_for_the_report_until_the_recording_comes_whole(
    tmp_path, monkeypatch, folder
):
    work = tmp_path / folder
    _fetch_audio(work, monkeypatch, got_s=1800, said=HOUR)
    [line] = direct.short_recordings(tmp_path)
    assert line.startswith("30 min of sound for a recording of 60 min")
    (work / "meeting-9.wav").unlink()
    _fetch_audio(work, monkeypatch, got_s=3600, said=HOUR)
    assert direct.short_recordings(tmp_path) == []


def test_a_recording_with_no_stated_length_is_in_the_log_only(tmp_path, monkeypatch):
    _fetch_audio(tmp_path / "audio", monkeypatch, got_s=1800, said=b"")
    assert direct.short_recordings(tmp_path) == []


def test_a_short_download_that_the_second_try_completes_is_the_second_one(tmp_path, monkeypatch):
    wav = _fetch_audio(tmp_path, monkeypatch, got_s=1800, said=HOUR, again_s=3600)
    with wave.open(str(wav), "rb") as audio:
        assert audio.getnframes() == 36000
    assert [p.name for p in tmp_path.iterdir()] == ["meeting-9.wav"]


@pytest.mark.parametrize("again_s", [1200, 2400])
def test_a_short_download_of_another_length_each_time_is_refused(tmp_path, monkeypatch, again_s):
    with pytest.raises(direct.DirectError, match="is not whole"):
        _fetch_audio(tmp_path, monkeypatch, got_s=1800, said=HOUR, again_s=again_s)
    assert list(tmp_path.iterdir()) == []
