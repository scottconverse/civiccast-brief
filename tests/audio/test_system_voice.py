"""System speech failures stay closed; spoken text is stdin, never shell syntax."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from civiccast_brief.audio import system_voice
from civiccast_brief.audio.errors import EngineError
from civiccast_brief.audio.lines import Line
from civiccast_brief.review import voices


@pytest.mark.parametrize(
    "platform,lines,message",
    [
        ("win32", [Line(1, "S1", "hello")], "require macOS or Ubuntu"),
        ("linux", [], "no spoken lines"),
    ],
)
def test_unsupported_or_empty_speech_creates_no_output(
    tmp_path, monkeypatch, platform, lines, message
):
    monkeypatch.setattr(system_voice.sys, "platform", platform)
    output = tmp_path / "episode.wav"
    with pytest.raises(EngineError, match=message):
        system_voice.SystemVoice().render(lines, output)
    assert not output.exists()


@pytest.mark.parametrize("failure", ["missing", "timeout", "nonzero", "no-output"])
def test_failed_speech_is_not_reported_as_rendered(tmp_path, monkeypatch, failure):
    monkeypatch.setattr(system_voice.sys, "platform", "linux")

    def run(argv, **kwargs):
        if failure == "missing":
            raise FileNotFoundError("espeak-ng")
        if failure == "timeout":
            raise subprocess.TimeoutExpired(argv, 120)
        if failure == "nonzero":
            Path(argv[-1]).write_bytes(b"incomplete")
        return SimpleNamespace(returncode=1 if failure == "nonzero" else 0)

    monkeypatch.setattr(system_voice.subprocess, "run", run)
    output = tmp_path / "episode.wav"
    with pytest.raises(EngineError):
        system_voice.SystemVoice().render([Line(1, "S1", "hello")], output)
    assert not output.exists()


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_speech_uses_stdin_and_measured_line_timing(tmp_path, monkeypatch, platform):
    monkeypatch.setattr(system_voice.sys, "platform", platform)
    spoken, ffmpeg = [], []
    lines = [Line(3, "S1", '--help; $(touch stolen) "quoted"'), Line(5, "S2", "A second host.")]

    def run(argv, **kwargs):
        spoken.append((argv, kwargs))
        flag = "-o" if platform == "darwin" else "-w"
        Path(argv[argv.index(flag) + 1]).write_bytes(b"speech")
        return SimpleNamespace(returncode=0)

    def normalize(argv, **kwargs):
        ffmpeg.append(argv)
        Path(argv[-1]).write_bytes(b"normalized speech")

    def duration(path):
        return {"normalized-0.wav": 1.25, "normalized-1.wav": 2.75}.get(Path(path).name, 4)

    monkeypatch.setattr(system_voice.subprocess, "run", run)
    monkeypatch.setattr(system_voice, "run_ffmpeg", normalize)
    monkeypatch.setattr(system_voice, "probe_duration", duration)
    output = tmp_path / "episode.wav"
    rendered = system_voice.SystemVoice().render(lines, output)
    assert rendered.wav == output and output.is_file()
    assert rendered.engine == "system" and rendered.timing == "measured"
    assert rendered.duration == 4
    assert [(x.number, x.speaker, x.start, x.end) for x in rendered.lines] == [
        (3, "S1", 0, 1.25),
        (5, "S2", 1.25, 4),
    ]
    assert [kwargs["input"] for _, kwargs in spoken] == [line.text for line in lines]
    for argv, kwargs in spoken:
        assert lines[0].text not in argv
        assert not kwargs.get("shell", False)
        assert kwargs["timeout"] == 120
    assert len(ffmpeg) == 3  # two normalized clips, then one joined episode


def test_system_engine_can_be_saved_without_engine_specific_voice_fields(tmp_path):
    settings = voices.from_form({"engine": "system", "fallback_engine": ""}, voices.Voices())
    voices.save(tmp_path, settings)
    assert voices.load(tmp_path).engine == "system"
    assert "offline system speech" in voices.saved_notice(settings)
