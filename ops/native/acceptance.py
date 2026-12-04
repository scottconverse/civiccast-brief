"""Headless installed-operator acceptance using real, bounded Longmont source data.

Run with the installed Python. No real recipients, deployment, hosted dispatch,
new LLM drafting or new transcription is implied by the local acceptance steps.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import socketserver
import subprocess
import sys
import threading
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesParser
from pathlib import Path


class CaptureSMTP(socketserver.StreamRequestHandler):
    """Minimal loopback SMTP capture; accepts bytes from the real smtplib sender."""

    def handle(self):
        self.connection.settimeout(20)
        self.wfile.write(b"220 localhost acceptance capture\r\n")
        while line := self.rfile.readline(65536):
            verb = line.split(b" ", 1)[0].strip().upper()
            if verb in (b"EHLO", b"HELO"):
                self.wfile.write(b"250 localhost\r\n")
            elif verb in (b"MAIL", b"RCPT", b"RSET", b"NOOP"):
                self.wfile.write(b"250 OK\r\n")
            elif verb == b"DATA":
                self.wfile.write(b"354 End with a dot\r\n")
                data = bytearray()
                while chunk := self.rfile.readline(65536):
                    if chunk == b".\r\n":
                        break
                    data.extend(chunk[1:] if chunk.startswith(b"..") else chunk)
                    if len(data) > 2_000_000:
                        raise ValueError("Capture message exceeds acceptance limit")
                else:
                    raise ConnectionError("SMTP connection closed before message completed")
                self.server.messages.append(bytes(data))
                self.wfile.write(b"250 Captured\r\n")
            elif verb == b"QUIT":
                self.wfile.write(b"221 Goodbye\r\n")
                return
            else:
                self.wfile.write(b"502 Unsupported command\r\n")


@contextmanager
def local_mail():
    """Use only this process's loopback sink and reserved, non-deliverable addresses."""
    server = socketserver.TCPServer(("127.0.0.1", 0), CaptureSMTP)
    server.messages = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    values = {
        "NEWSLETTER_SMTP_HOST": "127.0.0.1",
        "NEWSLETTER_SMTP_PORT": str(server.server_address[1]),
        "NEWSLETTER_TEST_TO": "operator@example.invalid",
        "NEWSLETTER_FROM": "publisher@example.invalid",
    }
    previous = {name: os.environ.get(name) for name in values}
    os.environ.update(values)
    thread.start()
    try:
        yield server.messages
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def run_logged(argv, log: Path, *, timeout=300):
    with log.open("w", encoding="utf-8") as handle:
        subprocess.run(argv, stdout=handle, stderr=subprocess.STDOUT, timeout=timeout, check=True)


def prepare_story(source: Path, out: Path, helper: Path):
    work = out / "editorial"
    work.mkdir()
    copied = work / "prepare_dec1_draft.py"
    shutil.copyfile(helper, copied)
    run_logged([sys.executable, str(copied), str(source)], work / "prepare.log")
    draft = work / "dec1-draft"
    manifest = json.loads((draft / "source-manifest.json").read_text(encoding="utf-8"))
    if manifest["article_check_passed"] is not True:
        raise ValueError("Source-backed article evidence check failed")
    article = json.loads((draft / "article.json").read_text(encoding="utf-8"))
    if not all(p.get("citations") for s in article["sections"] for p in s["paragraphs"]):
        raise ValueError("Article has an uncited paragraph")
    return article


def desk_roundtrip(article: dict, out: Path):
    from civiccast_brief.review.export import export_published
    from civiccast_brief.review.store import ReviewStore

    db = out / "desk.sqlite3"
    with ReviewStore(db) as store:
        item = store.add_item(
            meeting_id="native-acceptance-dec1-longmont",
            kind="article",
            title=article["headline"],
            body="City Council",
            meeting_date="2026-12-01",
            article=article,
            checks_passed=True,
            checks_note="Actual prepare_dec1_draft.py evidence check passed; isolated acceptance only.",
        )
        before = export_published(db, out / "desk-export")
        if before.exported:
            raise ValueError("Unpublished staged draft escaped the desk gate")
        store.publish(item.id, by="isolated acceptance operator", expected_hash=item.content_hash)
        after = export_published(db, out / "desk-export")
        if len(after.exported) != 1 or after.skipped:
            raise ValueError("Locally approved article failed normal desk export")
    return {"published_locally_only": True, "exported": len(after.exported)}


def spoken_episode(article: dict, out: Path):
    # Short real excerpt rather than filling the acceptance with invented speech.
    selected = article["sections"][:3]
    lines = ["[CHAPTER Longmont City Council, December 1]", "[S1] " + article["headline"] + "."]
    for n, section in enumerate(selected):
        if section["heading"]:
            lines.append("[CHAPTER " + section["heading"] + "]")
        for paragraph in section["paragraphs"]:
            lines.append(f"[S{n % 2 + 1}] " + paragraph["text"])
    script = out / "real-meeting-script.txt"
    script.write_text("\n".join(lines) + "\n", encoding="utf-8")
    run_logged(
        [
            sys.executable,
            "-m",
            "civiccast_brief.audio",
            str(script),
            "--engine",
            "system",
            "--out",
            str(out / "audio"),
        ],
        out / "audio.log",
        timeout=600,
    )
    for name in ("episode.mp3", "chapters.json", "transcript.vtt"):
        if not (out / "audio" / name).is_file() or not (out / "audio" / name).stat().st_size:
            raise ValueError("Audio CLI did not create " + name)
    return {
        "engine": "system",
        "source": "Validated real meeting article excerpt",
        "full_meeting": False,
    }


def newsletters(source: Path, out: Path):
    from civiccast_brief.review.newsletter import NewsletterStore, catalog, render_issue

    copied = out / "published-source"
    shutil.copytree(source, copied)
    base = "https://longmont.example.invalid"
    items = [item for item in catalog(copied, base) if item["city"] == "longmont"]
    if not items:
        raise ValueError("Supplied published source has no eligible Longmont items")
    now = datetime.now(UTC)
    store = NewsletterStore(out / "newsletter.sqlite3")
    sponsor = {
        "name": "Acceptance example sponsor",
        "text": "A labeled test placement, no commercial booking.",
        "url": "https://example.invalid/sponsor",
        "approved": True,
        "starts_at": (now - timedelta(days=1)).isoformat(),
        "ends_at": (now + timedelta(days=2)).isoformat(),
    }
    receipts = []
    with local_mail() as captured:
        for enabled in (True, False):
            suffix = "sponsor" if enabled else "library"
            issue = store.save_issue(
                city="longmont",
                masthead="Longmont community weekly",
                title="Longmont: this week's public decisions",
                intro="This isolated operator acceptance edition links readers to published local reporting and its evidence.",
                item_ids=[item["id"] for item in items[:3]],
                source_dir=copied,
                base_url=base,
                funding_enabled=enabled,
                sponsor=sponsor,
            )
            store.send_test(issue["id"], "operator@example.invalid")
            if len(captured) != len(receipts) + 1:
                raise ValueError("SMTP server did not independently receive the expected message")
            received = captured[-1]
            (out / f"received-{suffix}.eml").write_bytes(received)
            parsed = BytesParser(policy=policy.default).parsebytes(received)
            html = parsed.get_body(preferencelist=("html",)).get_content()
            text = parsed.get_body(preferencelist=("plain",)).get_content()
            if ("Paid sponsorship" in html) is not enabled:
                raise ValueError("Received sponsor behavior differs from funding setting")
            if not enabled and sponsor["name"] in html:
                raise ValueError("Funding-disabled edition contains the sponsor")
            if any(item["url"] not in text for item in issue["items"]):
                raise ValueError("Received message is missing selected story links")
            if "Unsubscribe from this weekly newsletter" not in text:
                raise ValueError("Received message is missing test unsubscribe text")
            (out / f"preview-{suffix}.html").write_text(
                render_issue(issue)["html"], encoding="utf-8"
            )
            due = (now + timedelta(hours=1)).isoformat()
            store.schedule(issue["id"], due)
            receipts.append(
                {
                    "issue_id": issue["id"],
                    "funding_enabled": enabled,
                    "scheduled_at": due,
                    "mime_sha256": hashlib.sha256(received).hexdigest(),
                }
            )
    entries = store.export_archive(out / "newsletter-export", city="longmont")
    feed = json.loads(
        (out / "newsletter-export/newsletter/issues.json").read_text(encoding="utf-8")
    )
    if len(entries) != 2 or len(feed["issues"]) != 2:
        raise ValueError("Scheduled editions missing from actual delivery feed export")
    return {
        "receipts": receipts,
        "capture": "Actual SMTP loopback receipt; no external inbox delivery",
        "scheduling": "Future schedule saved and feed exported; no hosted scheduled invocation",
    }


def credentials_roundtrip():
    from civiccast_brief.record.credentials import (
        delete_credential,
        read_credential,
        write_credential,
    )

    target = "CivicCastBrief/native-acceptance-" + uuid.uuid4().hex
    try:
        write_credential(target, "throwaway-one")
        if read_credential(target) != "throwaway-one":
            raise ValueError("Credential read did not match throwaway secret")
        write_credential(target, "throwaway-two")
        if read_credential(target) != "throwaway-two":
            raise ValueError("Credential update did not match throwaway secret")
    finally:
        delete_credential(target)
    if read_credential(target) is not None:
        raise ValueError("Credential deletion did not remove throwaway item")
    return {"store": platform.system(), "write_read_update_delete": "passed"}


def writer_prerequisites(*, which=shutil.which, get_tags=None):
    """Metadata-only native provider discovery; never authenticates or sends a prompt."""
    import httpx

    from civiccast_brief.script.llm import DEFAULT_MODEL

    claude_present = bool(which("claude"))
    ollama_present = bool(which("ollama"))
    try:
        if get_tags is None:
            # Fixed loopback URL, no redirects or environment proxy credentials.
            response = httpx.get(
                "http://127.0.0.1:11434/api/tags",
                timeout=3,
                trust_env=False,
                follow_redirects=False,
            )
            response.raise_for_status()
            tags = response.json()
        else:
            tags = get_tags()
        models = tags.get("models", [])
        names = {item.get("name") for item in models if isinstance(item, dict)}
        ollama_reachable = True
        required_model_present = DEFAULT_MODEL in names
        failure_type = None
    except (OSError, ValueError, AttributeError, TypeError, httpx.HTTPError) as exc:
        ollama_reachable = False
        required_model_present = False
        failure_type = type(exc).__name__
    missing = []
    if not claude_present:
        missing.append("Claude CLI is not installed or not discoverable on the native PATH.")
    if not ollama_reachable:
        missing.append("No usable Ollama /api/tags response at 127.0.0.1:11434.")
    elif not required_model_present:
        missing.append(
            "The configured writer model is absent from local Ollama tags: " + DEFAULT_MODEL
        )
    return {
        "claude_cli_present": claude_present,
        "ollama_cli_present": ollama_present,
        "ollama_loopback_reachable": ollama_reachable,
        "required_writer_model": DEFAULT_MODEL,
        "required_writer_model_present": required_model_present,
        "loopback_error_type": failure_type,
        "missing_prerequisites": missing,
        "authentication": "Not checked; no credentials inspected and no provider generation request made.",
        "fresh_llm_generation": "Not performed; CLI/model presence is not proof of authenticated generation.",
        "full_native_pipeline_verified": False,
        "remaining_full_pipeline_acceptance": [
            "Fresh native writer generation with evidence validation, using an authorized configured provider.",
            "Fresh full-meeting transcription or its separately documented real media acceptance.",
            "External controlled inbox receipt and an actual hosted scheduled invocation for this candidate.",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    here = Path(__file__).resolve().parent
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--source", type=Path, default=here / "meeting-source")
    parser.add_argument("--published-source", type=Path, default=here / "published-source")
    parser.add_argument("--credentials", action="store_true")
    args = parser.parse_args(argv)
    out = args.out.resolve()
    if out.exists() and any(out.iterdir()):
        parser.error("--out must be new or empty so previous evidence cannot be reused")
    out.mkdir(parents=True, exist_ok=True)
    summary = {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python": sys.executable,
        "started_at": datetime.now(UTC).isoformat(),
        "acceptance_scope": "Installed native component case with real source data; not a fresh end-to-end reporting pipeline.",
        "full_pipeline_verified": False,
        "steps": {},
        "limits": [
            "Source-first editor-curated real transcript evidence; no new LLM draft.",
            "Audio is a spoken excerpt, not full-meeting transcription.",
            "Local test mail receipt and feed preparation do not prove external inbox receipt or hosted cron dispatch.",
            "No new meeting transcription performed by this helper.",
        ],
    }

    def step(name, action):
        try:
            result = action()
            summary["steps"][name] = {"status": "passed", "result": result}
            return result
        except Exception as exc:  # noqa: BLE001 - record each acceptance failure and continue independent checks
            # Native failures remain explicit and produce a failing terminal result.
            summary["steps"][name] = {
                "status": "failed",
                "error_type": type(exc).__name__,
                "error": str(exc),
            }
            return None
        finally:
            (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    step("native_writer_prerequisites", writer_prerequisites)
    helper = here / "prepare_dec1_draft.py"
    if not helper.exists():
        helper = here.parents[1] / "evidence/weekly-improvements/prepare_dec1_draft.py"
    article = step("cited_real_story", lambda: prepare_story(args.source.resolve(), out, helper))
    if article is not None:
        # Keep the summary concise; the complete cited JSON is retained in editorial/dec1-draft.
        summary["steps"]["cited_real_story"]["result"] = {
            "headline": article["headline"],
            "evidence_check": "passed",
        }
        step("desk_stage_approve_export", lambda: desk_roundtrip(article, out))
        step("spoken_episode", lambda: spoken_episode(article, out))
    step(
        "newsletter_local_mail_and_schedule",
        lambda: newsletters(args.published_source.resolve(), out),
    )
    if args.credentials:
        step("secure_credentials", credentials_roundtrip)
    else:
        summary["steps"]["secure_credentials"] = {"status": "not_requested"}
    summary["finished_at"] = datetime.now(UTC).isoformat()
    summary["passed"] = all(s["status"] != "failed" for s in summary["steps"].values())
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
