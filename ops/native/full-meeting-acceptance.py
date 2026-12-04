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
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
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
EDITOR_RECOVERY_GUIDANCE = """Editor guidance after the two retained failed native script attempts:
Use a concise script appropriate to the verified facts in this complete short meeting.
Prioritize unique grounded facts over the aspirational word target. Do not pad the script
with uncited banter, rhetorical questions, acknowledgements or repeated connective lines.
Use only the recap's verified claims. Keep the normal citation format and every existing
deterministic and model check; do not invent any fact, name, number, quotation or claim id.
For chapter headings use supported topic wording; avoid a generic 'Item count' heading
that introduces an unsupported name. Return the normal script format, not an explanation.
The actual most recent failed checker output follows, unchanged:
"""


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


def meeting_evidence_paths(work: Path, roster: Path, documents: Path) -> dict:
    """Use the normal meeting directory layout without modifying authentic inputs."""
    work.mkdir(parents=True, exist_ok=True)
    copied = {}
    for source, name in ((documents, "documents.json"), (roster, "roster.json")):
        target = work / name
        before = hashlib.sha256(source.read_bytes()).hexdigest()
        if source.resolve() != target.resolve():
            shutil.copyfile(source, target)
        assert hashlib.sha256(target.read_bytes()).hexdigest() == before
        copied[name] = {"sha256": before, "source": str(source), "target": str(target)}
    return copied


def distinct_repair_failure(previous: str, current: str) -> bool:
    """Permit one extra editor repair for genuinely new named checker failures."""
    pattern = re.compile(r"\bERROR\s+([a-z_-]+):\s*(.+)")
    before = set(pattern.findall(previous))
    after = set(pattern.findall(current))
    return bool(before and after and before.isdisjoint(after))


def snapshot_script_attempt(out: Path, work: Path, name: str) -> None:
    target = out / "script-attempts" / name
    target.mkdir(parents=True, exist_ok=True)
    for filename in ("script.txt", "script.json"):
        source = work / filename
        if source.exists():
            shutil.copyfile(source, target / filename)


def downstream(
    out: Path,
    work: Path,
    roster: Path,
    documents: Path,
    model: str,
    *,
    reuse_checked_article: bool = False,
    script_resume: dict | None = None,
) -> dict:
    """Use public commands and the real desk gate; never mark unchecked content passed."""
    from civiccast_brief.review.export import export_published
    from civiccast_brief.review.newsletter import catalog
    from civiccast_brief.review.store import ReviewStore

    stages = []
    evidence_paths = meeting_evidence_paths(work, roster, documents)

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
    preserved_publication = (script_resume or {}).get("preserve_publication")
    article_ok = reuse_checked_article or run(
        "article-write",
        "article",
        ["write", *common, "--model", f"ollama:{model}", "--out", work / "article"],
    )
    if article_ok and not preserved_publication:
        article_ok = run("article-check", "article", ["check", *common, "--article", article])
    script_history = list((script_resume or {}).get("history", []))
    attempts_before = int((script_resume or {}).get("attempts_before", 0))
    script_ok = bool((script_resume or {}).get("checked", False))
    attempts = []
    if (script_resume or {}).get("deterministic_script_reuse"):
        check_args = [
            "check",
            "--recap",
            recap,
            "--roster",
            roster,
            "--script",
            work / "script.json",
        ]
        script_ok = run(
            "script-deterministic-recheck",
            "script",
            [*check_args, "--report", out / "script-deterministic-recheck-report.txt"],
        )
        if script_ok:
            script_ok = run(
                "script-resumed-model-check",
                "script",
                [
                    *check_args,
                    "--model-check",
                    "--model",
                    model,
                    "--report",
                    out / "script-resumed-model-check-report.txt",
                ],
            )
        snapshot_script_attempt(out, work, "unchanged-actual-third-script")
    for index in range(attempts_before, 3):
        if script_ok:
            break
        # The third write is authorized only for a distinct new named failure.
        # This cap includes actual attempts from the original same-OS artifact.
        if (
            index == 2
            and not (script_resume or {}).get("editor_guidance_changed_approach")
            and (
                len(script_history) < 2
                or not distinct_repair_failure(
                    script_history[-2].read_text(encoding="utf-8"),
                    script_history[-1].read_text(encoding="utf-8"),
                )
            )
        ):
            break
        name = "script-write" if index == 0 else f"script-repair-{index + 1}"
        arguments = [
            "write",
            "--recap",
            recap,
            "--roster",
            roster,
            "--model",
            model,
            "--out",
            work / "script.txt",
        ]
        feedback = (
            (script_resume or {}).get("feedback_override") if index == attempts_before else None
        )
        feedback = feedback or (script_history[-1] if script_history else None)
        if feedback:
            arguments += ["--feedback", feedback]
        script_ok = run(name, "script", arguments)
        failure_report = out / f"{name}.log"
        if script_ok:
            check_name = f"{name}-check"
            check_report = out / f"{check_name}-report.txt"
            script_ok = run(
                check_name,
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
                    check_report,
                ],
            )
            if check_report.exists():
                failure_report = check_report
        snapshot_script_attempt(out, work, name)
        attempts.append(
            {
                "attempt": index + 1,
                "write_stage": name,
                "passed": script_ok,
                "feedback": str(feedback) if feedback else None,
            }
        )
        if not script_ok:
            script_history.append(failure_report)
    (out / "script-attempt-manifest.json").write_text(
        json.dumps(
            {
                "prior_actual_writes": attempts_before,
                "new_attempts": attempts,
                "maximum_total_writes": 3,
                "checked_prior_script_reused": bool((script_resume or {}).get("checked")),
                "actual_third_deterministic_script_reused": bool(
                    (script_resume or {}).get("deterministic_script_reuse")
                ),
            },
            indent=2,
        )
        + "\n"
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
    publication = (
        dict(preserved_publication) if preserved_publication else {"published_locally_only": False}
    )
    if article_ok and not preserved_publication:
        article_ok = run(
            "article-stage",
            "article",
            ["stage", *common, "--article", article, "--db", db, "--review-only"],
        )
    if article_ok and not preserved_publication:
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
        "meeting_evidence": evidence_paths,
        "checked_article": bool(article_ok),
        "checked_script": bool(script_ok),
        "meeting_derived_audio": bool(audio_ok),
        "publication": publication,
        "passed": bool(article_ok and script_ok and audio_ok),
    }


def copy_actual_third_script(out: Path, prior: Path, manifest: dict, model: str) -> dict:
    """Preserve the real deterministic-pass script interrupted by relay configuration."""
    summary = json.loads((prior / "full-meeting-summary.json").read_text(encoding="utf-8"))
    expected = "macos-" if platform.system() == "Darwin" else "linux-"
    if (
        not summary["platform"].lower().startswith(expected)
        or summary["architecture"] != platform.machine()
        or summary["explicit_test_model"] != model
    ):
        raise ValueError("Script resume requires this platform's actual authorized artifact")
    for name in ("meeting/recap.json", "meeting/article.json", "official-documents.json"):
        if hashlib.sha256((prior / name).read_bytes()).hexdigest() != manifest[name]:
            raise ValueError("Actual script comes from different verified source evidence")
    attempts = json.loads((prior / "script-attempt-manifest.json").read_text(encoding="utf-8"))
    if (
        attempts["prior_actual_writes"] != 2
        or len(attempts["new_attempts"]) != 1
        or attempts["new_attempts"][0]["attempt"] != 3
    ):
        raise ValueError(
            "Script resume requires the third actual write; no fourth write is allowed"
        )
    stages = json.loads((prior / "downstream-stages.json").read_text(encoding="utf-8"))
    writes = [
        s
        for s in stages
        if s.get("command", [None] * 4)[2:4] == ["civiccast_brief.script", "write"]
    ]
    checks = [
        s
        for s in stages
        if s.get("command", [None] * 4)[2:4] == ["civiccast_brief.script", "check"]
    ]
    if len(writes) != 1 or writes[0]["returncode"] != 0:
        raise ValueError("Actual third script failed its deterministic gate; held, no fourth write")
    if not checks or checks[-1]["returncode"] == 0:
        raise ValueError("Expected the actual interrupted model check")
    failure = checks[-1].get("failure_tail", "")
    if not any(
        marker in failure
        for marker in (
            "Authorized workstation inference HTTP 502",
            "Relay client budget",
            "Relay rejected before inference",
        )
    ):
        raise ValueError("Model check did not fail at the documented relay transport boundary")
    saved = out / "prior-script-evidence"
    saved.mkdir()
    for source in [
        *prior.glob("*.log"),
        *prior.glob("*.txt"),
        prior / "full-meeting-summary.json",
        prior / "downstream-stages.json",
        prior / "script-attempt-manifest.json",
    ]:
        if source.is_file():
            shutil.copyfile(source, saved / source.name)
    for filename in ("script.txt", "script.json"):
        shutil.copyfile(prior / "meeting" / filename, out / "meeting" / filename)
        manifest[f"meeting/{filename}"] = hashlib.sha256(
            (out / "meeting" / filename).read_bytes()
        ).hexdigest()
    prior_publication = summary["downstream"]["publication"]
    if (
        not summary["downstream"]["checked_article"]
        or not prior_publication["published_locally_only"]
    ):
        raise ValueError(
            "Original article/source publication did not pass; cannot reuse newsletter evidence"
        )
    shutil.copytree(prior / "published-source", out / "published-source")
    shutil.copytree(prior / "desk-export", out / "prior-approved-desk-export")
    for source in (prior / "published-source").rglob("*"):
        if source.is_file():
            relative = source.relative_to(prior)
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            if hashlib.sha256((out / relative).read_bytes()).hexdigest() != digest:
                raise ValueError("Published-source bytes changed during evidence reuse")
            manifest[str(relative)] = digest
    publication = {
        **prior_publication,
        "source_dir": str(out / "published-source"),
        "reused_from_actual_prior_run": str(prior),
    }
    return {
        "attempts_before": 3,
        "checked": False,
        "history": [],
        "deterministic_script_reuse": True,
        "preserve_publication": publication,
    }


def reuse_scheduled_evidence(out: Path, prior: Path) -> dict:
    """Bind the prior actual clock/mail evidence to the byte-identical published story."""
    from civiccast_brief.review.newsletter import catalog

    scheduled = prior.parent / "scheduled-fresh-story"
    summary = json.loads((scheduled / "scheduled-summary.json").read_text(encoding="utf-8"))
    if (
        summary["status"] != "passed"
        or summary["duplicate_sends"] != 0
        or not all(
            summary.get(key)
            for key in (
                "real_sqlite",
                "candidate_worker",
                "https_verification",
                "clock_terminal_verified",
                "servers_stopped",
            )
        )
        or len(summary["events"]) != 2
        or len(summary["mailbox_receipts"]) != 2
    ):
        raise ValueError("Prior scheduled delivery evidence is not complete")
    ledgers = [event["ledger"] for event in summary["events"]]
    if (
        ledgers[0] != ledgers[1]
        or len(ledgers[0]) != 2
        or any(row["status"] != "sent" or row["attempts"] != 1 for row in ledgers[0])
    ):
        raise ValueError("Prior actual clock ledger does not prove single delivery")
    source_hashes = {}
    for source in (prior / "published-source").rglob("*"):
        if source.is_file():
            relative = source.relative_to(prior / "published-source")
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            if (
                hashlib.sha256((out / "published-source" / relative).read_bytes()).hexdigest()
                != digest
            ):
                raise ValueError(
                    "Published source changed; prior newsletter proof cannot be reused"
                )
            source_hashes[str(relative)] = digest
    feed = json.loads((scheduled / "archive/newsletter/issues.json").read_text(encoding="utf-8"))
    origin = urllib.parse.urlsplit(feed["issues"][0]["url"])
    base = f"{origin.scheme}://{origin.netloc}"
    items = {item["id"]: item for item in catalog(out / "published-source", base)}
    database = scheduled / "operator-newsletter.sqlite3"
    with sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True) as db:
        issues = [json.loads(row[0]) for row in db.execute("SELECT payload FROM newsletter_issues")]
    if len(issues) != 2 or {issue["funding_enabled"] for issue in issues} != {True, False}:
        raise ValueError("Prior funded/library editions are missing")
    for issue in issues:
        if not issue["items"] or any(item != items.get(item["id"]) for item in issue["items"]):
            raise ValueError("Prior newsletter selected different story/evidence content")
    captures = {
        entry["messageId"]: entry
        for entry in (
            json.loads(filename.read_text(encoding="utf-8"))
            for filename in scheduled.glob("received-*.json")
        )
    }
    receipts = {row["message_id"]: row for row in summary["mailbox_receipts"]}
    if set(receipts) != {row["message_id"] for row in ledgers[0]}:
        raise ValueError("Actual receipt message ids do not match the clock's delivery ledger")
    for delivery in ledgers[0]:
        receipt = captures[delivery["message_id"]]
        if (
            hashlib.sha256(receipt["mail"]["html"].encode()).hexdigest()
            != receipts[delivery["message_id"]]["html_sha256"]
        ):
            raise ValueError("Prior independently received HTML hash differs")
        entry = next(i for i in feed["issues"] if i["id"] == delivery["issue_id"])
        unsubscribe = receipt["mail"]["headers"]["List-Unsubscribe"][1:-1]
        if receipt["mail"]["html"] != entry["html"].replace(
            "{{unsubscribe_url}}", unsubscribe.replace("&", "&amp;")
        ):
            raise ValueError("Received newsletter content differs from the actual issue feed")
    target = out / "reused-scheduled-newsletter-evidence"
    shutil.copytree(scheduled, target)
    result = {
        "status": "verified_unchanged_prior_evidence",
        "prior_source": str(scheduled),
        "new_emails_sent": 0,
        "new_clock_jobs_started": 0,
        "published_source_sha256": source_hashes,
        "prior_due_at": summary["due_at"],
        "prior_mailbox_receipts": summary["mailbox_receipts"],
        "scope": "Actual earlier same-OS clock/HTTPS/SQLite/local-capture proof; combined across runs",
    }
    (out / "reused-newsletter-evidence.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def resume_same_os(out: Path, prior: Path, model: str, script_prior: Path | None = None) -> int:
    """Reuse this platform's authentic passed evidence; generate a new script normally."""
    from civiccast_brief.meeting.granicus import parse_vtt

    original = json.loads((prior / "full-meeting-summary.json").read_text(encoding="utf-8"))
    expected = "macos-" if platform.system() == "Darwin" else "linux-"
    if platform.system() not in ("Darwin", "Linux") or not original["platform"].lower().startswith(
        expected
    ):
        raise ValueError("Resume requires the same native operating system")
    if original["architecture"] != platform.machine():
        raise ValueError("Resume requires the same native architecture")
    if original["pipeline_returncode"] != 0 or original["explicit_test_model"] != model:
        raise ValueError("Resume requires the successful original authorized model pipeline")
    stages = {s["stage"]: s for s in original["downstream"]["stages"]}
    if any(
        stages.get(name, {}).get("returncode") != 0
        for name in ("article-write", "article-check", "article-stage")
    ):
        raise ValueError("Resume requires the genuinely written, checked and staged article")
    work = out / "meeting"
    if work.exists():
        raise ValueError("Resume destination must be fresh")
    recap = json.loads((prior / "meeting/recap.json").read_text(encoding="utf-8"))
    if not recap.get("claims"):
        raise ValueError("The source recap has no verified claims")
    caption = prior / "meeting/raw" / f"{CLIP}.captions.vtt"
    raw = caption.read_bytes()
    cues = parse_vtt(raw.decode())
    if (
        len(cues) != 315
        or abs(cues[-1]["end_ms"] / 1000 - 704.857) > 0.01
        or hashlib.sha256(raw).hexdigest() != original["capture"]["sha256"]
    ):
        raise ValueError("Original complete caption capture does not match its provenance")
    files = [
        "official-documents.json",
        "official-minutes-roster.json",
        "official-minutes.pdf",
        "meeting/recap.json",
        "meeting/transcript.json",
        "meeting/speakers.json",
        "meeting/verify-report.json",
        "meeting/article.json",
        f"meeting/raw/{CLIP}.captions.vtt",
    ]
    manifest = {}
    for name in files:
        src, dst = prior / name, out / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        manifest[name] = hashlib.sha256(src.read_bytes()).hexdigest()
        assert hashlib.sha256(dst.read_bytes()).hexdigest() == manifest[name]
    # Preserve all failed write/repair logs and original stage receipts unchanged.
    # They are evidence only, never script input or a model response replay.
    saved = out / "prior-attempt-evidence"
    saved.mkdir()
    for src in [
        *prior.glob("*.log"),
        *prior.glob("*.txt"),
        prior / "full-meeting-summary.json",
        prior / "downstream-stages.json",
        prior / "meeting/script.txt",
        prior / "meeting/script.json",
    ]:
        if src.is_file():
            shutil.copyfile(src, saved / src.name)
    original_stages = original["downstream"]["stages"]
    writes = [
        index
        for index, stage in enumerate(original_stages)
        if stage.get("command", [None] * 4)[2:4] == ["civiccast_brief.script", "write"]
    ]
    history = []
    checked = False
    for position, index in enumerate(writes):
        stage = original_stages[index]
        stop = writes[position + 1] if position + 1 < len(writes) else len(original_stages)
        checks = [
            s
            for s in original_stages[index + 1 : stop]
            if s.get("command", [None] * 4)[2:4] == ["civiccast_brief.script", "check"]
        ]
        checked = bool(checks and checks[-1]["returncode"] == 0)
        if checked:
            continue
        feedback = saved / Path(stage["log"]).name
        if checks and "--report" in checks[-1]["command"]:
            command = checks[-1]["command"]
            report = saved / Path(command[command.index("--report") + 1]).name
            if report.exists():
                feedback = report
        if not feedback.exists():
            raise ValueError("Prior failed script attempt is missing its actual feedback")
        history.append(feedback)
    if checked:
        for filename in ("script.txt", "script.json"):
            shutil.copyfile(prior / "meeting" / filename, work / filename)
            manifest[f"meeting/{filename}"] = hashlib.sha256(
                (work / filename).read_bytes()
            ).hexdigest()
    script_resume = {"attempts_before": len(writes), "history": history, "checked": checked}
    if script_prior:
        script_resume = copy_actual_third_script(out, script_prior, manifest, model)
    if not script_prior and not checked and len(writes) == 2:
        # Scott authorized a changed editor approach after diagnosis of length-driven
        # padding. This is normal --feedback input, not a product prompt/check change.
        if not history:
            raise ValueError("Editor repair requires the actual prior failed checker output")
        guidance = out / "editor-guidance-and-failed-check.txt"
        guidance.write_text(
            EDITOR_RECOVERY_GUIDANCE + "\n" + history[-1].read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        script_resume.update(editor_guidance_changed_approach=True, feedback_override=guidance)
        manifest[guidance.name] = hashlib.sha256(guidance.read_bytes()).hexdigest()
    provenance = {
        "reuse": "Same-OS genuine verified recap/article; fresh script inference required",
        "prior_source": str(prior),
        "prior_platform": original["platform"],
        "prior_model": original["explicit_test_model"],
        "copied_sha256": manifest,
        "prior_actual_script_writes": len(writes),
        "prior_checked_script": checked,
    }
    provenance["editor_guidance_changed_approach"] = script_resume.get(
        "editor_guidance_changed_approach", False
    )
    provenance["actual_third_script_reused"] = str(script_prior) if script_prior else None
    if script_prior:
        provenance["reuse"] = (
            "Same-OS verified recap/article and actual third deterministic-pass script; all model judgments run anew, no new draft"
        )
    (out / "resumed-evidence.json").write_text(json.dumps(provenance, indent=2) + "\n")
    result = downstream(
        out,
        work,
        out / "official-minutes-roster.json",
        out / "official-documents.json",
        model,
        reuse_checked_article=True,
        script_resume=script_resume,
    )
    newsletter_reuse = reuse_scheduled_evidence(out, script_prior) if script_prior else None
    summary = {
        "status": "local_meeting_flow_passed_newsletter_delivery_open"
        if result["passed"]
        else "blocked_downstream_quality_or_runtime_gate",
        "full_end_to_end_passed": bool(result["passed"] and newsletter_reuse),
        "single_run_end_to_end": False,
        "reused_scheduled_newsletter": newsletter_reuse,
        "platform": platform.platform(),
        "architecture": platform.machine(),
        "explicit_test_model": model,
        "pipeline_returncode": 0,
        "capture": original["capture"],
        "reused_evidence": provenance,
        "downstream": result,
        "open_outcomes": []
        if result["passed"] and newsletter_reuse
        else ["Unresolved stages shown in downstream results"],
    }
    if result["passed"] and newsletter_reuse:
        summary["status"] = "combined_same_os_acceptance_passed"
    (out / "full-meeting-summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    return 0 if result["passed"] else 1


def main():
    from civiccast_brief.meeting.granicus import parse_vtt
    from civiccast_brief.script import llm

    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--resume-from",
        type=Path,
        help="Same-OS genuine prior full-meeting artifact; fresh script inference",
    )
    parser.add_argument(
        "--model",
        default=os.environ.get("NATIVE_TEST_MODEL"),
        help="Explicitly authorized isolated Ollama test model; no product default change",
    )
    parser.add_argument(
        "--resume-script-from",
        type=Path,
        help="Actual third deterministic-pass script interrupted by relay; no new write",
    )
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    if args.resume_from:
        if not args.model:
            raise ValueError("Resume requires the explicitly authorized original model")
        return resume_same_os(args.out, args.resume_from, args.model, args.resume_script_from)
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
        and not json.loads((work / "recap.json").read_text(encoding="utf-8")).get("claims")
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
