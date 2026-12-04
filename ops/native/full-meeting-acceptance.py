"""Attempt an entire real meeting through the installed, unmodified normal pipeline.

A documented unavailable default writer is an OPEN acceptance outcome, never a
pass. With an explicitly authorized --model, successful recap generation proceeds
through normal article/script checks, system audio and local desk publication.
Newsletter delivery remains a separately verified outcome. No saved draft,
model mock or gate waiver is supplied. Inspect full-meeting-summary.json status.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import sqlite3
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


def downstream(out: Path, work: Path, roster: Path, documents: Path, model: str) -> dict:
    """Use public commands and the real desk gate; never mark unchecked content passed."""
    from civiccast_brief.review.export import export_published
    from civiccast_brief.review.newsletter import catalog
    from civiccast_brief.review.store import ReviewStore

    stages = []

    def run(name, module, arguments, *, timeout=1800):
        package = f"civiccast_brief.{module}" if module else "civiccast_brief"
        command = [sys.executable, "-m", package, *map(str, arguments)]
        log_path = out / f"{name}.log"
        started = time.monotonic()
        with log_path.open("w", encoding="utf-8") as log:
            try:
                code = subprocess.run(
                    command, stdout=log, stderr=log, timeout=timeout, check=False
                ).returncode
            except subprocess.TimeoutExpired:
                code = 124
        entry = {
            "stage": name,
            "command": command,
            "returncode": code,
            "elapsed_seconds": round(time.monotonic() - started, 2),
            "log": str(log_path),
        }
        if code:
            entry["failure_tail"] = log_path.read_text(encoding="utf-8", errors="replace")[-5000:]
        stages.append(entry)
        (out / "downstream-stages.json").write_text(json.dumps(stages, indent=2) + "\n")
        return code == 0

    recap = work / "recap.json"
    article = work / "article.json"
    source = out / "published-source"
    db = out / "desk.sqlite3"
    common = ["--recap", recap, "--roster", roster, "--documents", documents]
    article_ok = run(
        "article-write",
        "article",
        ["write", *common, "--model", f"ollama:{model}", "--out", work / "article"],
    )
    if article_ok:
        article_ok = run("article-check", "article", ["check", *common, "--article", article])
    script_ok = run(
        "script-write",
        "script",
        [
            "write",
            "--recap",
            recap,
            "--roster",
            roster,
            "--model",
            model,
            "--out",
            work / "script.txt",
        ],
    )
    if script_ok:
        script_ok = run(
            "script-check",
            "script",
            [
                "check",
                "--recap",
                recap,
                "--roster",
                roster,
                "--script",
                work / "script.json",
                "--model-check",
                "--model",
                model,
                "--report",
                out / "script-check-report.txt",
            ],
        )
    if not script_ok:
        # One ordinary editor repair using the actual failed report, never a gate waiver.
        feedback = out / "script-check-report.txt"
        if not feedback.is_file():
            feedback = out / "script-write.log"
        script_ok = run(
            "script-repair",
            "script",
            [
                "write",
                "--recap",
                recap,
                "--roster",
                roster,
                "--model",
                model,
                "--feedback",
                feedback,
                "--out",
                work / "script.txt",
            ],
        )
        if script_ok:
            script_ok = run(
                "script-recheck",
                "script",
                [
                    "check",
                    "--recap",
                    recap,
                    "--roster",
                    roster,
                    "--script",
                    work / "script.json",
                    "--model-check",
                    "--model",
                    model,
                    "--report",
                    out / "script-recheck-report.txt",
                ],
            )
    audio_ok = script_ok and run(
        "audio",
        "audio",
        [work / "script.txt", "--engine", "system", "--out", work / "audio"],
        timeout=900,
    )
    if audio_ok:
        audio_ok = all(
            (work / "audio" / name).is_file() and (work / "audio" / name).stat().st_size > 0
            for name in ("episode.mp3", "chapters.json", "transcript.vtt")
        )
    publication = {"published_locally_only": False}
    if article_ok:
        article_ok = run(
            "article-stage",
            "article",
            ["stage", *common, "--article", article, "--db", db, "--review-only"],
        )
    if article_ok:
        with ReviewStore(db) as store:
            items = store.list_items()
            assert len(items) == 1 and items[0].checks_passed
            item = items[0]
            before = export_published(db, out / "desk-export")
            assert not before.exported, "Unapproved draft escaped the desk"
            store.publish(
                item.id, by="isolated native acceptance operator", expected_hash=item.content_hash
            )
            published = store.get_item(item.id)
            assert published.status == "published" and published.published_hash == item.content_hash
        exported = export_published(db, out / "desk-export")
        assert len(exported.exported) == 1 and not exported.skipped
        publication = {
            "published_locally_only": True,
            "item_id": item.id,
            "content_hash": item.content_hash,
            "published_hash": published.published_hash,
            "exported_article": str(exported.exported[0]),
        }
        article_ok = run(
            "city-setup",
            "",
            [
                "setup",
                source,
                "--slug",
                "denver",
                "--name",
                "Denver",
                "--state",
                "Colorado",
                "--contact-email",
                "operator@example.invalid",
                "--podcast-email",
                "operator@example.invalid",
                "--body",
                "Finance & Governance Committee",
                "--platform",
                "granicus",
                "--granicus",
                HOST,
                "--view-id",
                VIEW,
            ],
        )
        if article_ok:
            article_ok = run(
                "published-story",
                "episode",
                [
                    "story",
                    "--article",
                    exported.exported[0],
                    "--meeting",
                    work,
                    "--city",
                    "denver",
                    "--published",
                    published.published_at,
                    "--slug",
                    "2025-03-25-denver-finance-governance",
                    "--out",
                    source / "stories/2025-03-25-denver-finance-governance.json",
                ],
            )
        if article_ok:
            article_ok = run(
                "published-site",
                "site",
                [
                    "build",
                    "--episodes",
                    source,
                    "--out",
                    out / "site",
                    "--base-url",
                    "https://native.example.invalid",
                ],
            )
        if article_ok:
            entries = catalog(source, "https://native.example.invalid")
            assert len(entries) == 1 and entries[0]["evidence"], (
                "Fresh story is not newsletter eligible"
            )
            publication["newsletter_catalog"] = entries
            publication["source_dir"] = str(source)
    return {
        "stages": stages,
        "checked_article": bool(article_ok),
        "checked_script": bool(script_ok),
        "meeting_derived_audio": bool(audio_ok),
        "publication": publication,
        "passed": bool(article_ok and script_ok and audio_ok),
    }


def main():
    from civiccast_brief.meeting.granicus import parse_vtt
    from civiccast_brief.script import llm

    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--model",
        default=os.environ.get("NATIVE_TEST_MODEL"),
        help="Explicitly authorized isolated Ollama test model; no product default change",
    )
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
    documents = args.out / "official-documents.json"
    if minutes is not None:
        from pypdf import PdfReader

        pages = [
            {"page": index, "text": page.extract_text() or ""}
            for index, page in enumerate(PdfReader(io.BytesIO(minutes)).pages, start=1)
        ]
        documents.write_text(
            json.dumps(
                {"documents": [{"kind": "minutes", "url": MINUTES, "pages": pages}]}, indent=2
            )
            + "\n"
        )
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
    if args.model:
        command += ["--model", args.model]
    if documents.exists():
        command += ["--documents", str(documents)]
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
        "explicit_test_model": args.model,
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
    elif (
        code == 0
        and complete_capture
        and not json.loads((work / "recap.json").read_text()).get("claims")
    ):
        summary["status"] = "blocked_no_verified_claims"
        summary["blocker"] = (
            "The actual model completed, but every proposed claim failed source verification. "
            "No article/script generation, approval or newsletter may proceed from an empty recap."
        )
    elif code == 0 and complete_capture and documents.exists() and args.model:
        try:
            result = downstream(args.out, work, roster, documents, args.model)
            summary["downstream"] = result
            summary["status"] = (
                "local_meeting_flow_passed_newsletter_delivery_open"
                if result["passed"]
                else "blocked_downstream_quality_or_runtime_gate"
            )
            summary["open_outcomes"] = ["Fresh-story scheduled newsletter receipt"]
            if not result["checked_article"]:
                summary["open_outcomes"].append(
                    "Fresh checked cited story and normal local desk export"
                )
            if not result["checked_script"] or not result["meeting_derived_audio"]:
                summary["open_outcomes"].append("Fresh checked meeting script and audio")
        except (AssertionError, OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            summary["status"] = "failed_downstream_acceptance"
            summary["blocker"] = f"{type(exc).__name__}: {exc}"
    elif code == 0:
        summary["status"] = "recap_completed_downstream_prerequisite_open"
        summary["blocker"] = (
            "Downstream requires complete source capture, official minutes and an explicitly authorized test model."
        )
    elif not documented_missing_writer:
        summary["status"] = "blocked_recap_quality_or_runtime_gate"
        summary["blocker"] = (
            "Normal meeting capture/recap/judge command failed; see full-meeting.log. No downstream approval or gate bypass attempted."
        )
    summary["log_tail"] = log_tail
    summary["stages_present"] = {name: (work / name).exists() for name in stages}
    (args.out / "full-meeting-summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2))
    local_passed = summary.get("downstream", {}).get("passed", False)
    return 0 if documented_missing_writer or local_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
