"""Fresh native STT of an authentic short official meeting recording.

Run with the installed package interpreter, providing an empty evidence directory.
Captures the normal speech subprocess output in a log and emits summary JSON.
Existing transcripts are never used as transcription input or copied as results.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
import sys
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    case = Path(__file__).parent / "case"
    source = json.loads((case / "longmont-opening-source.json").read_text(encoding="utf-8"))
    clip = case / source["clip_filename"]
    digest = hashlib.sha256(clip.read_bytes()).hexdigest()
    assert digest == source["clip_sha256"], "Source clip hash mismatch"
    assert clip.stat().st_size == source["clip_size_bytes"]
    output = args.out / "transcript"
    assert not output.exists(), "Use a fresh output directory to prove a new transcription"
    command = [
        sys.executable,
        "-m",
        "civiccast_brief.speech",
        "transcribe",
        str(clip),
        "--output-dir",
        str(output),
        "--language",
        "en",
        "--model",
        "whistle",
    ]
    log_path = args.out / "transcribe.log"
    start = time.monotonic()
    with log_path.open("w", encoding="utf-8") as log:
        result = subprocess.run(command, stdout=log, stderr=log, timeout=900, check=False)
    summary = {
        "platform": platform.platform(),
        "architecture": platform.machine(),
        "interpreter": sys.executable,
        "source_url": source["source_url"],
        "clip_sha256": digest,
        "clip_seconds": source["clip_duration_seconds"],
        "elapsed_seconds": round(time.monotonic() - start, 2),
        "returncode": result.returncode,
        "fresh_transcription": False,
    }
    if result.returncode:
        summary["failure"] = log_path.read_text(encoding="utf-8")[-3000:]
    else:
        transcript_path = output / f"{clip.stem}.json"
        transcript = json.loads(transcript_path.read_text(encoding="utf-8"))
        segments = transcript["segments"]
        text = " ".join(segment.get("text", "") for segment in segments).strip()
        assert len(text.split()) >= 5, "Native transcription contained too little speech"
        assert source["transcript_anchor"] in text.lower(), "Meeting speech anchor missing"
        assert "whistle" in str(transcript["engine"]).lower(), "Wrong speech engine"
        assert all(0 <= float(s["start"]) <= float(s["end"]) <= 21 for s in segments)
        summary.update(
            {
                "fresh_transcription": True,
                "text": text,
                "segment_count": len(segments),
                "engine": transcript["engine"],
                "metadata": transcript.get("metadata", {}),
                "transcript_sha256": hashlib.sha256(transcript_path.read_bytes()).hexdigest(),
                "scope": source["scope"],
            }
        )
    (args.out / "transcription-summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2))
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
