"""Offline speech from macOS say or Ubuntu espeak-ng, using the shared audio pipeline."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

from civiccast_brief.audio.errors import EngineError
from civiccast_brief.audio.ffmpeg import probe_duration, run_ffmpeg


class SystemVoice:
    name = "system"

    def render(self, lines, out_wav):
        from civiccast_brief.audio.engines import _result, spans_from_durations

        if sys.platform not in ("darwin", "linux"):
            raise EngineError("System voices require macOS or Ubuntu.")
        if not lines:
            raise EngineError("There are no spoken lines.")
        out_wav = Path(out_wav)
        out_wav.parent.mkdir(parents=True, exist_ok=True)
        durations = []
        with tempfile.TemporaryDirectory(prefix="brief-voice-") as scratch:
            folder = Path(scratch)
            clips = []
            for n, line in enumerate(lines):
                clip = folder / f"line-{n}.wav"
                if sys.platform == "darwin":
                    argv = [
                        "/usr/bin/say",
                        "--file-format=WAVE",
                        "--data-format=LEI16@24000",
                        "-o",
                        str(clip),
                    ]
                else:
                    argv = [
                        "espeak-ng",
                        "--stdin",
                        "-v",
                        "en-us" if line.speaker == "S1" else "en-us+f3",
                        "-w",
                        str(clip),
                    ]
                try:
                    result = subprocess.run(
                        argv,
                        input=line.text,
                        text=True,
                        capture_output=True,
                        timeout=120,
                        check=False,
                    )
                except (OSError, subprocess.TimeoutExpired) as exc:
                    raise EngineError(
                        "The system voice could not run; check the installed speech tools."
                    ) from exc
                if result.returncode or not clip.is_file():
                    raise EngineError(
                        "The system voice did not produce speech; check installed voices."
                    )
                # Normalize both tools to one format before joining their line WAVs.
                normalized = folder / f"normalized-{n}.wav"
                run_ffmpeg(
                    [
                        "-i",
                        str(clip),
                        "-ar",
                        "24000",
                        "-ac",
                        "1",
                        "-c:a",
                        "pcm_s16le",
                        str(normalized),
                    ],
                    what="system voice",
                )
                durations.append(probe_duration(normalized))
                clips.append(normalized)
            manifest = folder / "clips.txt"
            manifest.write_text(
                "".join(f"file '{p.as_posix()}'\n" for p in clips), encoding="utf-8"
            )
            run_ffmpeg(
                [
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(manifest),
                    "-c:a",
                    "pcm_s16le",
                    str(out_wav),
                ],
                what="joining system speech",
            )
        return _result(
            out_wav,
            self.name,
            "measured",
            lines,
            spans_from_durations(durations, 0),
            probe_duration(out_wav),
        )
