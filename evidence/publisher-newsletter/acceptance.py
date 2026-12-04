"""Reproducible, isolated two-operator acceptance; never contacts a mail provider.

Run from repository root with this candidate on PYTHONPATH. Source is read-only;
all state and artifacts are placed in --out. No full test suite is invoked.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import socketserver
import subprocess
import threading
from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesParser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen

from fastapi.testclient import TestClient

from civiccast_brief.review.newsletter import NewsletterStore, catalog
from civiccast_brief.review.store import ReviewStore
from civiccast_brief.review.web import make_desk_app
from civiccast_brief.site.build import build_site


class MailSink(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self):
        self.messages = []
        super().__init__(("127.0.0.1", 0), SMTP)


class SMTP(socketserver.StreamRequestHandler):
    def handle(self):
        self.wfile.write(b"220 localhost acceptance sink\r\n")
        while line := self.rfile.readline():
            verb = line.decode("ascii", errors="replace").strip().split(" ", 1)[0].upper()
            if verb in ("EHLO", "HELO", "MAIL", "RCPT", "RSET", "NOOP"):
                self.wfile.write(b"250 OK\r\n")
            elif verb == "DATA":
                self.wfile.write(b"354 End with dot\r\n")
                data = []
                while (line := self.rfile.readline()) not in (b".\r\n", b"", b".\n"):
                    data.append(line[1:] if line.startswith(b"..") else line)
                self.server.messages.append(b"".join(data))
                self.wfile.write(b"250 captured locally\r\n")
            elif verb == "QUIT":
                self.wfile.write(b"221 bye\r\n")
                break
            else:
                self.wfile.write(b"502 unsupported\r\n")


class QuietHTTP(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def serve(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return thread


def checked(response, expected=200):
    assert response.status_code == expected, (response.status_code, response.text[:1000])
    return response


def body_sections(html):
    return re.findall(r"<article>.*?</article>", html, re.DOTALL)


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_operator(root, source, sink, enabled, now):
    name = "publisher" if enabled else "library"
    work = root / name
    copied = work / "site" / "episodes"
    shutil.copytree(source, copied)
    out = work / "site" / "out"
    out.mkdir(parents=True)
    http = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHTTP, directory=str(out)))
    thread = serve(http)
    base = f"http://127.0.0.1:{http.server_port}"
    (work / "site.json").write_text(
        json.dumps({"target": "folder", "base_url": base}), encoding="utf-8"
    )
    # Only the signup destination is rebound to a non-deliverable test address.
    city_file = copied / "city.json"
    city = json.loads(city_file.read_text(encoding="utf-8"))
    city["signup_url"] = "https://signup.example.invalid/subscribe"
    city_file.write_text(json.dumps(city), encoding="utf-8")
    recipient = f"{name}@controlled.example.test"
    os.environ["NEWSLETTER_TEST_TO"] = recipient
    os.environ["NEWSLETTER_FROM"] = f"{name}@publisher.example.test"
    # Establish the already-published local site before adding publisher editions.
    build_site(copied, out, base, now=now)
    choices = catalog(copied, base)
    ids = ["2026-12-01-longmont-city-council", "2026-11-17-longmont-city-council"]
    assert all(any(item["id"] == identity for item in choices) for identity in ids)
    starts, ends = ((now + timedelta(days=n)).isoformat() for n in (-1, 2))
    due = now + timedelta(minutes=5)
    try:
        with ReviewStore(work / "desk.db") as store:
            app = make_desk_app(
                store, city_dir=copied, current="longmont", newsletter_source_dir=copied
            )
            with TestClient(app, base_url="https://127.0.0.1") as client:
                sign_in = checked(client.get("/sign-in"))
                token = re.search(r'name="token" value="([^"]+)"', sign_in.text).group(1)
                checked(
                    client.post(
                        "/sign-up",
                        data={
                            "token": token,
                            "email": f"{name}@operator.example.test",
                            "password": "acceptance-local-password",
                            "confirm": "acceptance-local-password",
                        },
                        follow_redirects=False,
                    ),
                    303,
                )
                assert checked(client.get("/newsletter")).status_code == 200
                funding = {"token": token}
                if enabled:
                    funding.update(
                        enabled="on",
                        name="Weekly edition sponsor",
                        description="One clearly labeled weekly edition and optional homepage placement",
                        price="$75 per edition",
                        contact="booking@publisher.example.test",
                        sponsor="Acceptance Local Books",
                        text="Independent books for Longmont neighbors",
                        url="https://books.example.test",
                        approved="on",
                        site="on",
                        starts_at=starts,
                        ends_at=ends,
                        invoice_url="https://publisher.example.test/invoice/local-acceptance",
                    )
                checked(client.post("/newsletter/funding", data=funding))
                data = {
                    "token": token,
                    "masthead": "Longmont Neighbor Weekly",
                    "title": "Longmont weekly: decisions and what comes next",
                    "intro": "Hello, neighbors. Here are two council decisions to follow, with the official evidence beside each story.",
                }
                # Reverse POST enumeration deliberately; explicit order controls the lead.
                for index, identity in reversed(list(enumerate(ids, 1))):
                    data["choose_" + identity] = "on"
                    data["order_" + identity] = str(index)
                data.update(
                    sponsor_name="Acceptance Local Books",
                    sponsor_text="Independent books for Longmont neighbors",
                    sponsor_url="https://books.example.test",
                    sponsor_approved="on",
                    sponsor_starts_at=starts,
                    sponsor_ends_at=ends,
                )
                checked(client.post("/newsletter/save", data=data))
                editions = NewsletterStore(store.path)
                issue = editions.list_issues()[0]
                assert [i["id"] for i in issue["items"]] == ids
                preview = checked(client.get(f"/newsletter/issues/{issue['id']}/preview")).text
                (work / "preview.html").write_text(preview, encoding="utf-8")
                count = len(sink.messages)
                checked(
                    client.post(
                        f"/newsletter/issues/{issue['id']}/test",
                        data={"token": token, "email": recipient},
                    )
                )
                assert len(sink.messages) == count + 1
                raw = sink.messages[-1]
                (work / "received.eml").write_bytes(raw)
                mail = BytesParser(policy=policy.default).parsebytes(raw)
                reader = mail.get_body(preferencelist=("html",)).get_content()
                (work / "reader.html").write_text(reader, encoding="utf-8")
                assert mail["To"] == recipient and mail["Subject"] == issue["title"]
                assert body_sections(reader) == body_sections(preview)
                assert issue["intro"] in reader and issue["masthead"] in reader
                assert ("Paid sponsorship" in reader) == enabled
                if not enabled:
                    assert "proof of placement" not in reader.lower()
                    assert "commercial" not in reader.lower()
                assert ("Acceptance Local Books" in reader) == enabled
                assert all(
                    evidence["url"] in html.unescape(reader)
                    for item in issue["items"]
                    for evidence in item["evidence"]
                )
                checked(
                    client.post(
                        f"/newsletter/issues/{issue['id']}/schedule",
                        data={"token": token, "due_at": due.isoformat()},
                    )
                )
                checked(
                    client.post(f"/newsletter/issues/{issue['id']}/export", data={"token": token})
                )
                # Normal site build integration is required here, not a newsletter-only helper.
                report = build_site(copied, out, base, publisher_db=store.path, now=due)
                assert not report.excluded, report.excluded
                archive_url = f"{base}/newsletter/{issue['id']}/"
                with urlopen(archive_url) as response:
                    archive = response.read().decode("utf-8")
                    assert response.status == 200
                (work / "public-edition.html").write_text(archive, encoding="utf-8")
                assert body_sections(archive) == body_sections(reader)
                assert ("Paid sponsorship" in archive) == enabled
                assert archive_url in reader
                with urlopen(base + "/newsletter/issues.json") as response:
                    feed = json.load(response)
                entry = next(x for x in feed["issues"] if x["id"] == issue["id"])
                assert entry["publish_at"] == due.isoformat()
                assert body_sections(entry["html"]) == body_sections(reader)
                assert "{{unsubscribe_url}}" in entry["html"]
                with urlopen(base + "/newsletter/") as response:
                    index = response.read().decode("utf-8")
                assert 'name="purpose" value="newsletter"' in index
                assert "Confirm your email" in index
                for item in issue["items"]:
                    with urlopen(item["url"]) as response:
                        assert response.status == 200
                if enabled:
                    with urlopen(base + "/sponsorship/") as response:
                        rates = response.read().decode("utf-8")
                    assert "$75 per edition" in rates and "booking@publisher.example.test" in rates
                    assert "no platform cut" in rates
                    (work / "rate-card.html").write_text(rates, encoding="utf-8")
                    with urlopen(base + "/sponsorship/placements.html") as response:
                        placement = response.read().decode("utf-8")
                    assert "Acceptance Local Books" in placement and ends in placement
                    (work / "placement.html").write_text(placement, encoding="utf-8")
                else:
                    assert not (out / "sponsorship" / "index.html").exists()
                    assert "Acceptance Local Books" not in (out / "index.html").read_text(
                        encoding="utf-8"
                    )
                return {
                    "operator": name,
                    "account": f"{name}@operator.example.test",
                    "db": str(store.path),
                    "smtp_recipient": recipient,
                    "issue_id": issue["id"],
                    "ordered_items": ids,
                    "evidence_links": sum(len(i["evidence"]) for i in issue["items"]),
                    "funding_enabled": enabled,
                    "archive_url": archive_url,
                    "scheduled_at": due.isoformat(),
                    "test_mail_sha256": file_hash(work / "received.eml"),
                    "preview_sha256": file_hash(work / "preview.html"),
                    "item_payloads": issue["items"],
                    "intro": issue["intro"],
                    "http_port": http.server_port,
                    "public_pages": len(report.pages),
                    "checks": "authenticated assembly, SMTP MIME, exact editorial sections, controlled recipient, intro/masthead/evidence, explicit lead order, schedule/feed, normal build, archive HTTP, separate consent, funding parity",
                }
    finally:
        http.shutdown()
        http.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--source",
        type=Path,
        default=Path(r"C:\dev\civiccast-brief-scratch\weekly-real\live\episodes"),
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    assert not args.out.exists(), "Use a fresh isolated output folder."
    args.out.mkdir(parents=True)
    now = datetime.now(UTC)
    repo = Path(__file__).resolve().parents[2]
    candidate_head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=repo, text=True
    ).strip()
    module_paths = [
        "review/newsletter.py",
        "review/newsletter_routes.py",
        "review/sponsorship.py",
        "review/web.py",
        "site/build.py",
        "site/publisher.py",
    ]
    source_hashes = {
        name: file_hash(repo / "src" / "civiccast_brief" / name) for name in module_paths
    }
    snapshot = {str(p.relative_to(args.source)): file_hash(p) for p in args.source.rglob("*.json")}
    usage = shutil.disk_usage(args.out)
    assert usage.free > 500_000_000, "Insufficient free space for isolated acceptance."
    sink = MailSink()
    thread = serve(sink)
    os.environ.update(
        NEWSLETTER_SMTP_HOST="127.0.0.1", NEWSLETTER_SMTP_PORT=str(sink.server_address[1])
    )
    ownership = {
        "pid": os.getpid(),
        "started_at": now.isoformat(),
        "smtp_port": sink.server_address[1],
        "ownership": "all SMTP/HTTP listeners owned by acceptance script process; loopback only",
        "expected_terminal": "two captured MIME messages and JSON report; listeners closed",
        "cancellation": "terminate this identified script process; listeners close with process",
        "disk_free_bytes": usage.free,
    }
    (args.out / "ownership.json").write_text(json.dumps(ownership, indent=2), encoding="utf-8")
    try:
        results = [
            run_operator(args.out, args.source, sink, enabled, now) for enabled in (True, False)
        ]
        # Compare same real stories/evidence after removing local URL port binding only.
        normalize = lambda items: re.sub(
            r"http://127\.0\.0\.1:\d+", "LOCAL_SITE", json.dumps(items, sort_keys=True)
        )
        assert normalize(results[0]["item_payloads"]) == normalize(results[1]["item_payloads"])
        assert results[0]["intro"] == results[1]["intro"]
        assert results[0]["db"] != results[1]["db"]
        assert len(sink.messages) == 2
        after = {str(p.relative_to(args.source)): file_hash(p) for p in args.source.rglob("*.json")}
        assert snapshot == after, "Source publication JSON changed."
        assert source_hashes == {
            name: file_hash(repo / "src" / "civiccast_brief" / name) for name in module_paths
        }, "Candidate modules changed during acceptance."
        for result in results:
            result.pop("item_payloads")
        report = {
            "result": "PASS",
            "candidate_head": candidate_head,
            "candidate_source_sha256": source_hashes,
            "started_at": now.isoformat(),
            "finished_at": datetime.now(UTC).isoformat(),
            "source": str(args.source),
            "source_json_sha256": snapshot,
            "ownership": ownership,
            "operators": results,
            "limits": [
                "Authenticated UI requests exercised through in-process ASGI TestClient; no visible browser usability study.",
                "Real SMTP test-to-self delivered only to an owned loopback sink; no external provider or real inbox.",
                "Scheduled confirmed-subscriber transport and consent separately covered by worker tests; this script verifies UI scheduling and normal publisher feed handoff.",
                "Static site build clock advanced five minutes for due edition archive verification.",
                "Official evidence URLs retained and compared; external recording/document availability not fetched.",
                "No production publish, sponsor contact, payment, deployment or real subscriber email.",
            ],
        }
        (args.out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(
            json.dumps(
                {
                    "result": "PASS",
                    "operators": 2,
                    "captured_smtp_messages": len(sink.messages),
                    "report": str(args.out / "report.json"),
                }
            )
        )
    finally:
        sink.shutdown()
        sink.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()
        (args.out / "terminal.json").write_text(
            json.dumps(
                {
                    "pid": os.getpid(),
                    "listeners_closed": True,
                    "finished_at": datetime.now(UTC).isoformat(),
                }
            ),
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
