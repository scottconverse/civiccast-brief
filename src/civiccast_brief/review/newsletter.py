"""Editor-curated newsletter snapshots; no subscriber addresses live in the desk.

The signup worker owns confirmed newsletter consent, unsubscribe and delivery. The
public JSON feed is an explicit handoff, never an instruction to mail episode readers.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import smtplib
import sqlite3
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from html import escape
from pathlib import Path
from urllib.parse import urlparse

from civiccast_brief.review.store import ReviewError
from civiccast_brief.site.build import with_own_name_fixes
from civiccast_brief.site.model import load_site_input
from civiccast_brief.site.urls import Urls, timestamp_link

UNSUBSCRIBE_PLACEHOLDER = "{{unsubscribe_url}}"
# Keep the delivery handoff within worker/signup/src/newsletter.ts's parser limits.
DELIVERY_DAYS = 7
DELIVERY_MAX_ISSUES = 100
DELIVERY_MAX_CHARS = 2_000_000


def _now() -> datetime:
    return datetime.now(UTC)


def _date(value: str) -> datetime:
    try:
        result = datetime.fromisoformat(value)
        if result.tzinfo is None:
            raise ValueError("timezone missing")
        return result.astimezone(UTC)
    except (ValueError, AttributeError) as exc:
        raise ReviewError("Use a date and time including a timezone.") from exc


def _url(value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise ReviewError("Links must be absolute http or https addresses.")
    return value


def catalog(source_dir: str | Path, base_url: str) -> list[dict]:
    """Read the publisher's trusted approved site input, not editor-supplied story text."""
    site = with_own_name_fixes(load_site_input(Path(source_dir)))
    urls = Urls.from_base(base_url)
    result = []
    for item in sorted([*site.episodes, *site.stories], key=lambda x: x.published, reverse=True):
        if item.sample:
            continue
        evidence = []
        video = item.video_url or item.media_url
        if video:
            evidence.append({"label": "Official recording", "url": _url(urls.resolve(video))})
        article = item.article
        if article:
            for section in article.sections:
                for paragraph in section.paragraphs:
                    for cite in paragraph.cites:
                        link = timestamp_link(video, cite.seconds)
                        if link:
                            evidence.append(
                                {
                                    "label": f"Recording at {int(cite.seconds)}s",
                                    "url": _url(urls.resolve(link)),
                                }
                            )
                    for page in paragraph.pages:
                        evidence.append(
                            {
                                "label": f"{page.kind.title()} page {page.page}",
                                "url": _url(urls.resolve(page.url)) + f"#page={page.page}",
                            }
                        )
        evidence = list({e["url"]: e for e in evidence}.values())
        if not evidence:
            continue
        section = "episodes" if item in site.episodes else "stories"
        result.append(
            {
                "id": item.id,
                "city": item.city,
                "title": item.display_headline,
                "dek": item.display_dek,
                "url": urls.absolute(f"/{section}/{item.id}/"),
                "evidence": evidence,
                "published_at": item.published.isoformat(),
            }
        )
    return result


def render_issue(issue: dict, unsubscribe_url: str = "", *, now: datetime | None = None) -> dict:
    """One responsive editorial body for desk preview, archive and actual mail."""
    now = now or _now()
    e = escape
    parts = [
        f"<header><p>{e(issue['masthead'])}</p><h1>{e(issue['title'])}</h1></header>",
        '<div class="intro">' + e(issue["intro"]).replace("\n", "<br>") + "</div>",
    ]
    text = [issue["masthead"], issue["title"], issue["intro"]]
    for index, item in enumerate(issue["items"]):
        parts.append(
            f'<article><p>{"Lead story" if index == 0 else "Also this week"}</p><h2><a href="{e(item["url"], quote=True)}">{e(item["title"])}</a></h2><p>{e(item["dek"])}</p><p>Evidence: '
            + " Â· ".join(
                f'<a href="{e(c["url"], quote=True)}">{e(c["label"])}</a>' for c in item["evidence"]
            )
            + "</p></article>"
        )
        text.extend(
            [
                item["title"],
                item["dek"],
                item["url"],
                "Evidence: " + " | ".join(f"{c['label']}: {c['url']}" for c in item["evidence"]),
            ]
        )
    sponsor = issue.get("sponsor") if issue.get("funding_enabled") else None
    if sponsor and sponsor.get("approved"):
        # Placement is frozen for an edition's scheduled publication date.
        at = _date(issue["publish_at"]) if issue.get("publish_at") else now
        active = (not sponsor.get("starts_at") or _date(sponsor["starts_at"]) <= at) and (
            not sponsor.get("ends_at") or at < _date(sponsor["ends_at"])
        )
        if active:
            label = "Paid sponsorship"
            parts.append(
                f'<aside aria-label="Paid sponsorship"><p><strong>{label}</strong></p><h2>{e(sponsor["name"])}</h2><p>{e(sponsor.get("text", ""))}</p><a href="{e(sponsor["url"], quote=True)}">Visit sponsor</a></aside>'
            )
            text.extend([label, sponsor["name"], sponsor.get("text", ""), sponsor["url"]])
    archive_url = issue.get("archive_url", "")
    if archive_url:
        archive_label = "Public edition and proof of placement" if sponsor else "Public edition"
        parts.append(f'<p><a href="{e(archive_url, quote=True)}">{archive_label}</a></p>')
        text.append("Public edition: " + archive_url)
    if unsubscribe_url:
        parts.append(
            f'<p><a href="{e(unsubscribe_url, quote=True)}">Unsubscribe from this weekly newsletter</a></p>'
        )
        text.append("Unsubscribe from this weekly newsletter: " + unsubscribe_url)
    style = "body{margin:0;background:#f6f5f0;color:#182328;font:17px/1.6 Arial,sans-serif}main{max-width:640px;margin:auto;padding:24px;background:white}h1{font-size:30px;line-height:1.2}h2{font-size:23px;line-height:1.3}article,aside{border-top:1px solid #ccc;margin-top:24px;padding-top:16px}a{color:#075c70;overflow-wrap:anywhere}aside{background:#f6f5f0;padding:16px}.intro{white-space:normal}@media(max-width:480px){main{padding:16px}h1{font-size:26px}}"
    html = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'
        + e(issue["title"])
        + "</title><style>"
        + style
        + "</style></head><body><main>"
        + "".join(parts)
        + "</main></body></html>"
    )
    return {"subject": issue["title"], "html": html, "text": "\n\n".join(text)}


class NewsletterStore:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.export_excluded: list[tuple[str, str]] = []
        with self._connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS newsletter_issues (id TEXT PRIMARY KEY, city TEXT NOT NULL, status TEXT NOT NULL, publish_at TEXT, payload TEXT NOT NULL)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS newsletter_tests (issue_id TEXT NOT NULL, at TEXT NOT NULL, content_hash TEXT NOT NULL)"
            )

    def _connect(self):
        return sqlite3.connect(self.db_path, timeout=30)

    def get(self, issue_id: str) -> dict:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload FROM newsletter_issues WHERE id=?", (issue_id,)
            ).fetchone()
        if not row:
            raise ReviewError("Newsletter issue not found.")
        return json.loads(row[0])

    def list_issues(self, city: str | None = None) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT payload FROM newsletter_issues ORDER BY rowid DESC"
            ).fetchall()
        return [
            issue
            for row in rows
            if (issue := json.loads(row[0])) and (city is None or issue["city"] == city)
        ]

    def _put(self, issue: dict) -> dict:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO newsletter_issues VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status,publish_at=excluded.publish_at,payload=excluded.payload",
                (
                    issue["id"],
                    issue["city"],
                    issue["status"],
                    issue.get("publish_at"),
                    json.dumps(issue),
                ),
            )
        return issue

    def save_issue(
        self,
        *,
        city: str,
        masthead: str,
        title: str,
        intro: str,
        item_ids: list[str],
        source_dir: str | Path,
        base_url: str,
        funding_enabled: bool = False,
        sponsor: dict | None = None,
        issue_id: str | None = None,
    ) -> dict:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", city):
            raise ReviewError("Choose a local city.")
        if not masthead.strip() or not title.strip() or not intro.strip():
            raise ReviewError("Enter the local masthead, issue title and editor introduction.")
        if any("\r" in v or "\n" in v for v in (masthead, title)):
            raise ReviewError("Masthead and title must be single lines.")
        available = {i["id"]: i for i in catalog(source_dir, base_url) if i["city"] == city}
        if (
            not item_ids
            or len(set(item_ids)) != len(item_ids)
            or any(i not in available for i in item_ids)
        ):
            raise ReviewError("Select unique published local stories with evidence.")
        if issue_id and self.get(issue_id)["status"] != "draft":
            raise ReviewError("Scheduled editions are frozen. Create a new draft to make changes.")
        if funding_enabled and sponsor:
            sponsor = dict(sponsor)
            if not sponsor.get("name", "").strip() or not sponsor.get("approved"):
                raise ReviewError("A sponsor needs a name and explicit editor approval.")
            _url(sponsor.get("url", ""))
            if sponsor.get("invoice_url"):
                _url(sponsor["invoice_url"])
            if not sponsor.get("starts_at") or not sponsor.get("ends_at"):
                raise ReviewError("A newsletter sponsorship needs start and expiry dates.")
            for name in ("starts_at", "ends_at"):
                if sponsor.get(name):
                    _date(sponsor[name])
            if (
                sponsor.get("starts_at")
                and sponsor.get("ends_at")
                and _date(sponsor["ends_at"]) <= _date(sponsor["starts_at"])
            ):
                raise ReviewError("Sponsorship expiry must follow its start.")
        identity = issue_id or uuid.uuid4().hex
        return self._put(
            {
                "id": identity,
                "city": city,
                "masthead": masthead.strip(),
                "title": title.strip(),
                "intro": intro.strip(),
                "items": [available[i] for i in item_ids],
                "funding_enabled": bool(funding_enabled),
                "sponsor": sponsor if funding_enabled else None,
                "status": "draft",
                "publish_at": None,
                "source_dir": str(Path(source_dir).resolve()),
                "base_url": Urls.from_base(base_url).base,
                "archive_url": Urls.from_base(base_url).absolute(f"/newsletter/{identity}/"),
            }
        )

    def schedule(self, issue_id: str, due_at: str, *, now: datetime | None = None) -> dict:
        issue = self.get(issue_id)
        due = _date(due_at)
        if issue["status"] != "draft" or due < (now or _now()):
            raise ReviewError("Schedule a draft for a future date and time.")
        sponsor = issue.get("sponsor") if issue.get("funding_enabled") else None
        if sponsor and not (_date(sponsor["starts_at"]) <= due < _date(sponsor["ends_at"])):
            raise ReviewError("The approved sponsorship dates must cover the delivery time.")
        self._validate_items(issue)
        issue.update(status="scheduled", publish_at=due.isoformat())
        return self._put(issue)

    def _validate_items(self, issue: dict) -> None:
        current = {
            i["id"]: i
            for i in catalog(issue["source_dir"], issue["base_url"])
            if i["city"] == issue["city"]
        }
        if any(current.get(i["id"]) != i for i in issue["items"]):
            raise ReviewError("A selected story was changed or withdrawn. Create a fresh draft.")

    def send_test(
        self,
        issue_id: str,
        address: str,
        *,
        transport: Callable[[EmailMessage], None] | None = None,
    ) -> EmailMessage:
        issue = self.get(issue_id)
        self._validate_items(issue)
        allowed = os.environ.get("NEWSLETTER_TEST_TO", "").strip().lower()
        if (
            not allowed
            or address.strip().lower() != allowed
            or "@" not in allowed
            or any(c in address for c in "\r\n")
        ):
            raise ReviewError(
                "Test recipient must match the publisher's configured NEWSLETTER_TEST_TO controlled inbox."
            )
        body = render_issue(issue, "https://example.invalid/test-only-unsubscribe")
        mail = EmailMessage()
        mail["Subject"] = body["subject"]
        mail["From"] = os.environ.get("NEWSLETTER_FROM", "publisher@localhost")
        mail["To"] = allowed
        mail["X-CivicCast-Test"] = "newsletter"
        mail.set_content(body["text"])
        mail.add_alternative(body["html"], subtype="html")
        if transport:
            transport(mail)
        else:
            host = os.environ.get("NEWSLETTER_SMTP_HOST", "127.0.0.1")
            if host not in ("localhost", "127.0.0.1", "::1"):
                raise ReviewError("This isolated test sender requires a local mail sink.")
            with smtplib.SMTP(
                host, int(os.environ.get("NEWSLETTER_SMTP_PORT", "1025")), timeout=20
            ) as smtp:
                smtp.send_message(mail)
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO newsletter_tests VALUES (?,?,?)",
                (issue_id, _now().isoformat(), hashlib.sha256(body["html"].encode()).hexdigest()),
            )
        return mail

    def export_archive(
        self, out_dir: str | Path, city: str, *, now: datetime | None = None, signup_url: str = ""
    ) -> list[dict]:
        """Explicit local publish step; pages go public now, delivery waits until due.

        Stable pages for future editions prevent archive links from depending on a
        later static rebuild. Archive entries reveal themselves at their scheduled time without a rebuild.
        """
        now = now or _now()
        out = Path(out_dir) / "newsletter"
        out.mkdir(parents=True, exist_ok=True)
        entries = []
        self.export_excluded = []
        for issue in self.list_issues(city):
            if issue["status"] not in ("scheduled", "published"):
                continue
            try:
                self._validate_items(issue)
            except ReviewError as exc:
                # Exclude stale editions without blocking the normal publisher's
                # withdrawal of the underlying story. Keep editor attention local.
                issue["attention"] = str(exc)
                self.export_excluded.append((issue["id"], str(exc)))
                self._put(issue)
                stale = out / issue["id"] / "index.html"
                if stale.is_file():
                    stale.unlink()
                continue
            issue.pop("attention", None)
            if _date(issue["publish_at"]) <= now:
                issue["status"] = "published"
            self._put(issue)
            rendered = render_issue(issue, now=now)
            folder = out / issue["id"]
            folder.mkdir(exist_ok=True)
            (folder / "index.html").write_text(rendered["html"], encoding="utf-8")
            mail = render_issue(issue, UNSUBSCRIBE_PLACEHOLDER, now=now)
            entries.append(
                {
                    "id": issue["id"],
                    "city": city,
                    "masthead": issue["masthead"],
                    "subject": mail["subject"],
                    "html": mail["html"],
                    "text": mail["text"],
                    "publish_at": issue["publish_at"],
                    "url": issue["archive_url"],
                }
            )
        (out / "issues.json").write_text(
            self._delivery_feed(entries, city, now), encoding="utf-8", newline="\n"
        )
        assets = Path(out_dir) / "assets"
        assets.mkdir(parents=True, exist_ok=True)
        archive_script = Path(__file__).parents[1] / "site" / "static" / "archive.js"
        (assets / "archive.js").write_bytes(archive_script.read_bytes())
        rows = []
        fallback = []
        for entry in entries:
            date = escape(entry["publish_at"], quote=True)
            link = f'<a href="{escape(entry["url"], quote=True)}">{escape(entry["subject"])}</a>'
            hidden = " hidden" if _date(entry["publish_at"]) > now else ""
            rows.append(f'<p data-publish-at="{date}"{hidden}>{link} — {date}</p>')
            if hidden:
                fallback.append(
                    f"<p>Scheduled edition: {link} — available in the archive at {date}.</p>"
                )
        (out / "index.html").write_text(
            '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Weekly newsletter archive</title><script src="../assets/archive.js" defer></script><h1>Weekly newsletter archive</h1>'
            + "".join(rows)
            + ("<noscript>" + "".join(fallback) + "</noscript>" if fallback else "")
            + (newsletter_signup(city, signup_url) if signup_url else "")
            + "</html>",
            encoding="utf-8",
        )
        return entries

    def _delivery_feed(self, entries: list[dict], city: str, now: datetime) -> str:
        """Keep the complete archive, but hand only deliverable editions to the worker."""
        selected: list[dict] = []

        def encode(items: list[dict]) -> str:
            # ASCII JSON gives the same character count in Python and the worker.
            return json.dumps({"version": 1, "city": city, "issues": items}, indent=2)

        cutoff = now - timedelta(days=DELIVERY_DAYS)
        for entry in sorted(entries, key=lambda e: (_date(e["publish_at"]), e["id"])):
            if _date(entry["publish_at"]) < cutoff:
                continue
            reason = ""
            if any(
                len(entry[key].encode("utf-16-le")) // 2 > limit
                for key, limit in (("subject", 200), ("html", 200_000), ("text", 100_000))
            ):
                reason = "Edition exceeds email delivery limits. Create a shorter edition."
            elif (
                len(selected) >= DELIVERY_MAX_ISSUES
                or len(encode([*selected, entry])) > DELIVERY_MAX_CHARS
            ):
                reason = "Delivery feed capacity reached. Export again closer to delivery."
            if reason:
                issue = self.get(entry["id"])
                issue["attention"] = reason
                self._put(issue)
                self.export_excluded.append((entry["id"], reason))
            else:
                selected.append(entry)
        return encode(selected)


def newsletter_signup(city: str, signup_url: str) -> str:
    """Separate explicit newsletter consent; never opts existing alert readers in."""
    action = escape(_url(signup_url), quote=True)
    return (
        "<section><h2>Get the weekly newsletter</h2>"
        "<p>Subscribe to this editor-curated weekly newsletter. Confirm your email to join. "
        "This is separate from episode alerts. Unsubscribe in any newsletter.</p>"
        f'<form method="post" action="{action}">'
        f'<input type="hidden" name="city" value="{escape(city, quote=True)}">'
        '<input type="hidden" name="purpose" value="newsletter">'
        '<div hidden><label>Leave empty<input name="website" tabindex="-1" autocomplete="off"></label></div>'
        '<label>Your email <input name="email" type="email" maxlength="254" autocomplete="email" required></label>'
        '<button type="submit">Subscribe to weekly newsletter</button></form></section>'
    )
