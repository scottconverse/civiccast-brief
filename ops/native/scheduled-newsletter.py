"""Actual native clock -> candidate Worker -> HTTPS feed -> loopback mailbox.

This proves local scheduled candidate delivery only: no hosted Cloudflare cron or
external inbox is involved. Uses real SQLite/migrations and unmodified Worker
entry points, normal newsletter consent and the real wall clock throughout.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import platform
import plistlib
import re
import shutil
import sqlite3
import ssl
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path


def run(argv, log, **kwargs):
    result = subprocess.run(argv, stdout=log, stderr=log, check=False, **kwargs)
    if result.returncode:
        raise RuntimeError(f"Command failed ({result.returncode}): {argv[0]}")


def request(url, *, data=None, context=None):
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    with urllib.request.urlopen(url, data=body, context=context, timeout=100) as response:
        return response.read()


def main():
    from civiccast_brief.review.newsletter import NewsletterStore, catalog, render_issue

    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--city", default="denver")
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    repo = Path(__file__).resolve().parents[2]
    node = shutil.which("node")
    if not node:
        raise RuntimeError("Node 24 with node:sqlite is required")
    esbuild = repo / "worker/signup/node_modules/.bin/esbuild"
    bundle = args.out / "candidate-worker.mjs"
    name = "civiccast-newsletter-acceptance-" + uuid.uuid4().hex[:12]
    proc = None
    clock_installed = False
    system = platform.system()
    if system not in ("Linux", "Darwin"):
        raise RuntimeError("This acceptance requires a native systemd or launchd clock")
    summary = {
        "status": "failed",
        "capture": "Loopback HTTP mailbox, no external email",
        "clock": system,
        "hosted_cron_verified": False,
        "external_inbox_verified": False,
    }
    with tempfile.TemporaryDirectory(prefix="civiccast-newsletter-keys-") as scratch:
        scratch = Path(scratch)
        key, cert = scratch / "key.pem", scratch / "cert.pem"
        config_path = scratch / "harness.json"
        with (args.out / "scheduled-newsletter.log").open("w", encoding="utf-8") as log:
            try:
                run(
                    [
                        str(esbuild),
                        str(repo / "worker/signup/src/index.ts"),
                        "--bundle",
                        "--platform=node",
                        "--format=esm",
                        f"--outfile={bundle}",
                    ],
                    log,
                )
                run(
                    [
                        "openssl",
                        "req",
                        "-x509",
                        "-newkey",
                        "rsa:2048",
                        "-nodes",
                        "-days",
                        "1",
                        "-keyout",
                        str(key),
                        "-out",
                        str(cert),
                        "-subj",
                        "/CN=localhost",
                        "-addext",
                        "subjectAltName=DNS:localhost,IP:127.0.0.1",
                    ],
                    log,
                )
                key.chmod(0o600)
                archive = args.out / "archive"
                archive.mkdir()
                database = args.out / "worker.sqlite3"
                config = {
                    "out": str(args.out),
                    "database": str(database),
                    "bundle": str(bundle),
                    "archive": str(archive),
                    "city": args.city,
                    "base": "https://localhost",
                    "key": str(key),
                    "cert": str(cert),
                    "emailKey": base64.b64encode(os.urandom(32)).decode(),
                    "tokenKey": base64.b64encode(os.urandom(32)).decode(),
                    "migrations": [
                        str(repo / "worker/signup/migrations" / filename)
                        for filename in ("0001_subscriptions.sql", "0002_newsletter.sql")
                    ],
                }
                # Discover exact migration names rather than assuming naming conventions.
                config["migrations"] = [
                    str(p) for p in sorted((repo / "worker/signup/migrations").glob("*.sql"))
                ]
                config_path.write_text(json.dumps(config), encoding="utf-8")
                config_path.chmod(0o600)
                env = {**os.environ, "NODE_EXTRA_CA_CERTS": str(cert)}
                harness = repo / "ops/native/newsletter-harness.mjs"
                proc = subprocess.Popen(
                    [node, str(harness), "serve", str(config_path)], stdout=log, stderr=log, env=env
                )
                for _ in range(100):
                    if proc.poll() is not None:
                        raise RuntimeError(
                            "Native harness failed; inspect scheduled-newsletter.log"
                        )
                    if (args.out / "ready.json").exists():
                        break
                    time.sleep(0.1)
                else:
                    raise RuntimeError("Native harness did not become ready")
                ready = json.loads((args.out / "ready.json").read_text())
                base = ready["base"]
                tls = ssl.create_default_context(cafile=str(cert))
                request(
                    base + "/subscribe",
                    data={
                        "city": args.city,
                        "purpose": "newsletter",
                        "email": "controlled-native@example.test",
                        "website": "",
                    },
                    context=tls,
                )
                state_url = ready["sink"].replace("/mail", "/state")
                state = json.loads(request(state_url))
                assert len(state["received"]) == 1, "Confirmation was not independently received"
                confirm = re.search(
                    r"https://[^\s]+/confirm\?t=[^\s]+", state["received"][0]["mail"]["text"]
                )
                assert confirm, "Actual confirmation email has no signed confirmation link"
                token = urllib.parse.parse_qs(urllib.parse.urlsplit(confirm.group()).query)["t"][0]
                request(base + "/confirm", data={"t": token}, context=tls)
                with sqlite3.connect(database) as db:
                    subscriptions = db.execute(
                        "SELECT purpose,status,confirmed_at FROM subscriptions"
                    ).fetchall()
                assert len(subscriptions) == 1 and subscriptions[0][:2] == (
                    "newsletter",
                    "confirmed",
                )
                store = NewsletterStore(args.out / "operator-newsletter.sqlite3")
                items = [i for i in catalog(args.source, base) if i["city"] == args.city]
                assert items, "Fresh full-meeting source has no published cited item"
                now = datetime.now(UTC)
                due = now + timedelta(seconds=8)
                issues = []
                sponsor = {
                    "name": "Isolated acceptance sponsor",
                    "text": "Labeled local capture only",
                    "url": "https://example.test/sponsor",
                    "approved": True,
                    "starts_at": (now - timedelta(days=1)).isoformat(),
                    "ends_at": (now + timedelta(days=1)).isoformat(),
                }
                for enabled in (True, False):
                    issue = store.save_issue(
                        city=args.city,
                        masthead="Local community weekly",
                        title="Community decisions: native scheduled edition",
                        intro="The editor selected this newly produced, cited local meeting story.",
                        item_ids=[i["id"] for i in items],
                        source_dir=args.source,
                        base_url=base,
                        funding_enabled=enabled,
                        sponsor=sponsor,
                    )
                    store.schedule(issue["id"], due.isoformat())
                    issue = store.get(issue["id"])
                    issues.append(issue)
                    (args.out / f"preview-{enabled}.html").write_text(
                        render_issue(issue)["html"], encoding="utf-8"
                    )
                store.export_archive(archive, city=args.city)
                # Exact same-origin HTTPS guard and certificate verification stay active.
                feed = json.loads(request(base + "/newsletter/issues.json", context=tls))
                assert len(feed["issues"]) == 2
                argv = [node, str(harness), "dispatch", str(config_path)]
                if system == "Linux":
                    run(
                        [
                            "systemd-run",
                            "--user",
                            f"--unit={name}",
                            "--on-active=12s",
                            "--on-unit-active=10s",
                            "--timer-property=AccuracySec=1s",
                            f"--setenv=NODE_EXTRA_CA_CERTS={cert}",
                            *argv,
                        ],
                        log,
                    )
                    clock_installed = True
                    result = subprocess.run(
                        ["systemctl", "--user", "cat", name + ".timer", name + ".service"],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    (args.out / "clock-unit.txt").write_text(
                        result.stdout + result.stderr, encoding="utf-8"
                    )
                else:
                    plist = scratch / (name + ".plist")
                    plist.write_bytes(
                        plistlib.dumps(
                            {
                                "Label": name,
                                "ProgramArguments": argv,
                                "StartInterval": 12,
                                "EnvironmentVariables": {"NODE_EXTRA_CA_CERTS": str(cert)},
                                "StandardOutPath": str(args.out / "clock-child.log"),
                                "StandardErrorPath": str(args.out / "clock-child.log"),
                            }
                        )
                    )
                    shutil.copyfile(plist, args.out / "clock-unit.plist")
                    run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(plist)], log)
                    clock_installed = True
                # One event-driven wait. Actual OS clock launches the separate child twice.
                state = json.loads(request(ready["sink"].replace("/mail", "/wait")))
                deliveries = [
                    r
                    for r in state["received"]
                    if not r["mail"]["subject"].startswith("Confirm your")
                ]
                assert len(deliveries) == 2, (
                    "Expected exactly two actual newsletter mailbox receipts"
                )
                assert len(state["events"]) >= 2
                assert all(datetime.fromisoformat(e["started"]) >= due for e in state["events"])
                ledger = state["events"][-1]["ledger"]
                assert len(ledger) == 2 and all(
                    r["status"] == "sent" and r["attempts"] == 1 for r in ledger
                )
                for entry in feed["issues"]:
                    received = next(
                        r
                        for r in deliveries
                        if r["messageId"]
                        == next(
                            row["message_id"] for row in ledger if row["issue_id"] == entry["id"]
                        )
                    )
                    unsubscribe = received["mail"]["headers"]["List-Unsubscribe"][1:-1]
                    assert received["mail"]["html"] == entry["html"].replace(
                        "{{unsubscribe_url}}", unsubscribe.replace("&", "&amp;")
                    )
                    issue = next(i for i in issues if i["id"] == entry["id"])
                    assert ("Paid sponsorship" in received["mail"]["html"]) == issue[
                        "funding_enabled"
                    ]
                    if not issue["funding_enabled"]:
                        assert sponsor["name"] not in received["mail"]["html"]
                summary.update(
                    status="passed",
                    due_at=due.isoformat(),
                    confirmed_at=subscriptions[0][2],
                    events=state["events"],
                    mailbox_receipts=[
                        {
                            "at": r["at"],
                            "message_id": r["messageId"],
                            "html_sha256": hashlib.sha256(r["mail"]["html"].encode()).hexdigest(),
                        }
                        for r in deliveries
                    ],
                    duplicate_sends=0,
                    real_sqlite=True,
                    candidate_worker=True,
                    https_verification=True,
                )
            finally:
                if clock_installed:
                    cleanup = (
                        ["systemctl", "--user", "stop", name + ".timer", name + ".service"]
                        if system == "Linux"
                        else ["launchctl", "bootout", f"gui/{os.getuid()}/{name}"]
                    )
                    result = subprocess.run(cleanup, stdout=log, stderr=log, check=False)
                    summary["clock_cleanup_returncode"] = result.returncode
                    if result.returncode:
                        summary["status"] = "failed_cleanup"
                    verify = (
                        [
                            "systemctl",
                            "--user",
                            "show",
                            name + ".timer",
                            name + ".service",
                            "--property=ActiveState",
                            "--value",
                        ]
                        if system == "Linux"
                        else ["launchctl", "print", f"gui/{os.getuid()}/{name}"]
                    )
                    checked = subprocess.run(verify, capture_output=True, text=True, check=False)
                    removed = (
                        not any(
                            s in ("active", "activating", "deactivating")
                            for s in checked.stdout.splitlines()
                        )
                        if system == "Linux"
                        else checked.returncode != 0
                    )
                    summary["clock_terminal_verified"] = removed
                    (args.out / "clock-cleanup.txt").write_text(
                        checked.stdout + checked.stderr, encoding="utf-8"
                    )
                    if not removed:
                        summary["status"] = "failed_cleanup"
                if proc is not None:
                    proc.terminate()
                    proc.wait(timeout=20)
                    summary["servers_stopped"] = True
                (args.out / "scheduled-summary.json").write_text(
                    json.dumps(summary, indent=2) + "\n", encoding="utf-8"
                )
    print(json.dumps(summary, indent=2))
    return 0 if summary["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
