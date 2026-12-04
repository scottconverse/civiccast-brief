"""Attempt an entire real meeting through the installed, unmodified normal pipeline.

A documented unavailable default writer is an OPEN acceptance outcome, never a
pass. Its wrapper exit zero permits independent install checks to finish. Other
failures exit one. No saved draft, model mock, remote credentials or fallback
provider is supplied. The caller must inspect full-meeting-summary.json status.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HOST = "denver.granicus.com"
CLIP = "16783"
VIEW = "141"
VTT = f"https://{HOST}/videos/{CLIP}/captions.vtt"
MINUTES = (
    "https://denver.legistar1.com/denver/meetings/2025/3/"
    "9434_M_Finance___Governance_Committee_25-03-25_Committee_Minutes.pdf"
)


def probe(url):
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            body = response.read()
        return {
            "available": True,
            "bytes": len(body),
            "sha256": hashlib.sha256(body).hexdigest(),
        }, body
    except (OSError, urllib.error.URLError) as exc:
        return {"available": False, "error": str(exc)}, None


def main():
    from civiccast_brief.meeting.granicus import parse_vtt
    from civiccast_brief.script import llm

    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    work = args.out / "meeting"
    assert not work.exists(), "Use fresh output: no prior transcripts or draft reuse"
    # These names/roles are transcribed from the official minutes' header. The
    # normal roster gate remains active and controls speaker naming as usual.
    names = [
        ("Amanda Sawyer", "Amanda", "Sawyer", "Chair"),
        ("Diana Romero Campbell", "Diana", "Romero Campbell", "Vice Chair"),
        ("Serena Gonzales-Gutierrez", "Serena", "Gonzales-Gutierrez", "Member"),
        ("Paul Kashmann", "Paul", "Kashmann", "Member"),
        ("Shontel M. Lewis", "Shontel", "Lewis", "Member"),
        ("Amanda P. Sandoval", "Amanda", "Sandoval", "Member"),
        ("Darrell Watson", "Darrell", "Watson", "Member"),
    ]
    roster = args.out / "official-minutes-roster.json"
    roster.write_text(
        json.dumps(
            {
                "city": "Denver",
                "state": "Colorado",
                "body": "Finance & Governance Committee",
                "sources": [MINUTES],
                "note": "Meeting-date membership from the official minutes header",
                "members": [dict(zip(("name", "first", "last", "role"), row)) for row in names],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    minutes_probe, minutes = probe(MINUTES)
    if minutes is not None:
        (args.out / "official-minutes.pdf").write_bytes(minutes)
    command = [
        sys.executable,
        "-m",
        "civiccast_brief.meeting",
        "run",
        CLIP,
        "--granicus",
        HOST,
        "--view-id",
        VIEW,
        "--meeting-date",
        "March 25, 2025",
        "--roster",
        str(roster),
        "--out",
        str(work),
    ]
    log_path = args.out / "full-meeting.log"
    start = time.monotonic()
    timed_out = False
    with log_path.open("w", encoding="utf-8") as log:
        try:
            result = subprocess.run(command, stdout=log, stderr=log, timeout=1200, check=False)
            code = result.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            code = 124
    log_tail = log_path.read_text(encoding="utf-8", errors="replace")[-5000:]
    raw = work / "raw" / f"{CLIP}.captions.vtt"
    cues = parse_vtt(raw.read_text(encoding="utf-8")) if raw.exists() else []
    complete_capture = len(cues) == 315 and abs(cues[-1]["end_ms"] / 1000 - 704.857) < 0.01
    transcript = work / "transcript.json"
    stages = {
        name: (work / name).exists()
        for name in (
            "transcript.json",
            "speakers.json",
            "recap.json",
            "verify-report.json",
            "article.json",
            "script.json",
            "audio/episode.mp3",
        )
    }
    summary = {
        "status": "failed",
        "full_end_to_end_passed": False,
        "platform": platform.platform(),
        "architecture": platform.machine(),
        "interpreter": sys.executable,
        "command": command,
        "pipeline_returncode": code,
        "elapsed_seconds": round(time.monotonic() - start, 2),
        "timed_out": timed_out,
        "source": {
            "meeting": "Denver Finance & Governance Committee, March 25, 2025",
            "recording_url": f"https://{HOST}/MediaPlayer.php?view_id={VIEW}&clip_id={CLIP}",
            "captions_url": VTT,
            "official_minutes_url": MINUTES,
            "official_minutes_probe": minutes_probe,
        },
        "capture": {
            "complete_expected_source": complete_capture,
            "cue_count": len(cues),
            "last_cue_seconds": cues[-1]["end_ms"] / 1000 if cues else None,
            "sha256": hashlib.sha256(raw.read_bytes()).hexdigest() if raw.exists() else None,
        },
        "stages_present": stages,
        "open_outcomes": [
            "Fresh checked cited story",
            "Fresh meeting-derived script and audio",
            "Full operator meeting-to-newsletter delivery",
        ],
    }
    # Independently diagnose source failure rather than blaming the writer.
    if not complete_capture:
        summary["independent_caption_probe"], _ = probe(VTT)
    # Prove both the default prerequisite's actual absence and the pipeline's
    # actual attempted model call. A generic pipeline failure is not a blocker waiver.
    provider_probe, _ = probe("http://127.0.0.1:11434/api/tags")
    summary["default_writer"] = {
        "model": llm.DEFAULT_MODEL,
        "effort": llm.DEFAULT_EFFORT,
        "endpoint": llm.DEFAULT_URL,
        "service_probe": provider_probe,
    }
    refused = any(
        phrase in log_tail.lower()
        for phrase in (
            "connection refused",
            "actively refused",
            "errno 61",
            "errno 111",
            "winerror 10061",
        )
    )
    documented_missing_writer = (
        code != 0
        and not timed_out
        and complete_capture
        and transcript.exists()
        and "model call failed" in log_tail.lower()
        and refused
        and not provider_probe["available"]
    )
    if documented_missing_writer:
        summary["status"] = "blocked_missing_default_writer"
        summary["blocker"] = (
            "The normal pipeline captured the full meeting and attempted its default DeepSeek "
            "writer at local Ollama. This clean native machine has no reachable Ollama service. "
            "No writer/judge credentials or alternative provider were supplied. Recap, article, "
            "script and audio generation remain unverified; this outcome is OPEN."
        )
    elif code == 0:
        summary["status"] = "recap_completed_downstream_open"
        summary["blocker"] = (
            "The meeting CLI completed its capture/speakers/verified recap scope. It does not "
            "write the article or audio. Continue the normal downstream operator flow before "
            "claiming full end-to-end acceptance."
        )
    summary["log_tail"] = log_tail
    (args.out / "full-meeting-summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2))
    return 0 if documented_missing_writer else 1


if __name__ == "__main__":
    raise SystemExit(main())
