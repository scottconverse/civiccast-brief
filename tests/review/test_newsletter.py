from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from civiccast_brief.review.newsletter import NewsletterStore, catalog, render_issue
from civiccast_brief.review.store import ReviewError

FIXTURES = Path(__file__).parents[1] / "site" / "fixtures" / "episodes"
NOW = datetime(2026, 12, 3, tzinfo=UTC)


@pytest.fixture
def setup(tmp_path):
    source = tmp_path / "source"
    shutil.copytree(FIXTURES, source)
    store = NewsletterStore(tmp_path / "desk.db")
    return store, source


def issue(setup, **overrides):
    store, source = setup
    fields = {
        "city": "example",
        "masthead": "Local Weekly",
        "title": "This week",
        "intro": "Hello neighbors <script>",
        "source_dir": source,
        "base_url": "https://local.example",
        "item_ids": [catalog(source, "https://local.example")[0]["id"]],
    }
    fields.update(overrides)
    return store.save_issue(**fields)


def test_only_published_local_with_evidence_and_explicit_order(setup):
    store, source = setup
    selected = catalog(source, "https://local.example")
    assert len(selected) == 1  # sample and unapproved cannot be selected
    assert selected[0]["evidence"]
    with pytest.raises(ReviewError, match="published local"):
        issue(setup, item_ids=["2026-09-15-example-unapproved"])
    with pytest.raises(ReviewError, match="published local"):
        issue(setup, city="another-town")
    with pytest.raises(ReviewError, match="unique"):
        issue(setup, item_ids=[selected[0]["id"]] * 2)
    saved = issue(setup)
    assert store.get(saved["id"])["items"] == selected
    body = render_issue(saved)
    assert "&lt;script&gt;" in body["html"]
    assert selected[0]["evidence"][0]["url"] in body["html"]
    assert "width=device-width" in body["html"]


def test_funding_disabled_preserves_editorial_content(setup):
    plain = issue(setup)
    sponsor = {
        "name": "Local Shop",
        "text": "Thanks for reading",
        "url": "https://shop.example",
        "approved": True,
        "starts_at": (NOW - timedelta(days=1)).isoformat(),
        "ends_at": (NOW + timedelta(days=30)).isoformat(),
    }
    funded = issue(setup, funding_enabled=True, sponsor=sponsor)
    assert plain["items"] == funded["items"]
    assert plain["intro"] == funded["intro"]
    assert "Paid sponsorship" in render_issue(funded, now=NOW)["html"]
    disabled = issue(setup, funding_enabled=False, sponsor=sponsor)
    assert "Local Shop" not in render_issue(disabled)["html"]
    assert "proof of placement" not in render_issue(disabled)["html"]
    with pytest.raises(ReviewError, match="approval"):
        issue(setup, funding_enabled=True, sponsor={**sponsor, "approved": False})
    with pytest.raises(ReviewError, match="http"):
        issue(setup, funding_enabled=True, sponsor={**sponsor, "url": "javascript:alert(1)"})


def test_newsletter_sponsorship_requires_start_and_expiry(setup):
    sponsor = {"name": "Local Shop", "url": "https://shop.example", "approved": True}
    with pytest.raises(ReviewError, match="start and expiry"):
        issue(setup, funding_enabled=True, sponsor=sponsor)


def test_sponsor_must_cover_scheduled_delivery_time(setup):
    store, _ = setup
    saved = issue(
        setup,
        funding_enabled=True,
        sponsor={
            "name": "Local Shop",
            "url": "https://shop.example",
            "approved": True,
            "starts_at": (NOW - timedelta(days=1)).isoformat(),
            "ends_at": (NOW + timedelta(days=1)).isoformat(),
        },
    )
    with pytest.raises(ReviewError, match="cover the delivery"):
        store.schedule(saved["id"], (NOW + timedelta(days=2)).isoformat(), now=NOW)


def test_schedule_freezes_content_and_due_archive(setup, tmp_path):
    store, _source = setup
    saved = issue(setup)
    with pytest.raises(ReviewError, match="timezone"):
        store.schedule(saved["id"], "2026-12-04T10:00:00", now=NOW)
    due = NOW + timedelta(hours=1)
    scheduled = store.schedule(saved["id"], due.isoformat(), now=NOW)
    assert scheduled["status"] == "scheduled"
    with pytest.raises(ReviewError, match="frozen"):
        issue(setup, issue_id=saved["id"])
    future = store.export_archive(tmp_path / "public", "example", now=NOW)
    assert future[0]["id"] == saved["id"]
    assert (tmp_path / "public" / "newsletter" / saved["id"] / "index.html").is_file()
    index = (tmp_path / "public" / "newsletter" / "index.html").read_text(encoding="utf-8")
    assert f'data-publish-at="{due.isoformat()}" hidden' in index
    entries = store.export_archive(tmp_path / "public", "example", now=due)
    assert entries[0]["id"] == saved["id"]
    archive = tmp_path / "public" / "newsletter" / saved["id"] / "index.html"
    assert archive.is_file()
    assert "{{unsubscribe_url}}" not in archive.read_text(encoding="utf-8")
    assert "{{unsubscribe_url}}" in entries[0]["html"]
    assert store.export_archive(tmp_path / "public", "example", now=due) == entries


def test_withdrawn_story_blocks_schedule_and_send(setup, monkeypatch):
    store, source = setup
    saved = issue(setup)
    path = source / "ep-2026-10-20-example-council.json"
    data = json.loads(path.read_text())
    data["approved"] = False
    path.write_text(json.dumps(data))
    with pytest.raises(ReviewError, match="withdrawn"):
        store.schedule(saved["id"], (NOW + timedelta(days=1)).isoformat(), now=NOW)
    monkeypatch.setenv("NEWSLETTER_TEST_TO", "controlled@example.test")
    with pytest.raises(ReviewError, match="withdrawn"):
        store.send_test(saved["id"], "controlled@example.test", transport=lambda mail: None)


def test_controlled_test_mail_has_same_editorial_body(setup, monkeypatch):
    store, _ = setup
    saved = issue(setup)
    monkeypatch.setenv("NEWSLETTER_TEST_TO", "controlled@example.test")
    sent = []
    with pytest.raises(ReviewError, match="controlled inbox"):
        store.send_test(saved["id"], "someone@example.test", transport=sent.append)
    mail = store.send_test(saved["id"], "controlled@example.test", transport=sent.append)
    assert sent == [mail]
    assert mail["To"] == "controlled@example.test"
    assert mail["X-CivicCast-Test"] == "newsletter"
    expected = render_issue(saved, "https://example.invalid/test-only-unsubscribe")
    assert mail.get_body(preferencelist=("html",)).get_content().strip() == expected["html"]
    assert (
        saved["items"][0]["evidence"][0]["url"]
        in mail.get_body(preferencelist=("plain",)).get_content()
    )
    with store._connect() as conn:
        assert conn.execute("SELECT count(*) FROM newsletter_tests").fetchone()[0] == 1


def test_stale_edition_excluded_without_blocking_story_withdrawal(setup, tmp_path):
    store, source = setup
    saved = issue(setup)
    due = NOW + timedelta(hours=1)
    store.schedule(saved["id"], due.isoformat(), now=NOW)
    store.export_archive(tmp_path / "public", "example", now=due)
    path = source / "ep-2026-10-20-example-council.json"
    data = json.loads(path.read_text())
    data["approved"] = False
    path.write_text(json.dumps(data))
    assert store.export_archive(tmp_path / "public", "example", now=due) == []
    assert "withdrawn" in store.get(saved["id"])["attention"]
    assert store.export_excluded == [(saved["id"], store.get(saved["id"])["attention"])]
    assert not (tmp_path / "public" / "newsletter" / saved["id"] / "index.html").exists()
    feed = json.loads((tmp_path / "public" / "newsletter" / "issues.json").read_text())
    assert feed["issues"] == []


def test_explicit_lead_order_is_preserved(setup):
    _store, source = setup
    path = source / "ep-2026-10-20-example-council.json"
    data = json.loads(path.read_text())
    data["id"] = "2026-10-22-example-council"
    data["article"]["headline"] = "A second local story"
    (source / "second.json").write_text(json.dumps(data))
    choices = catalog(source, "https://local.example")
    ids = [item["id"] for item in choices][::-1]
    saved = issue(setup, item_ids=ids)
    assert [item["id"] for item in saved["items"]] == ids
    rendered = render_issue(saved)["html"]
    assert rendered.index(saved["items"][0]["title"]) < rendered.index(saved["items"][1]["title"])


def test_archive_signup_has_separate_explicit_newsletter_consent(setup, tmp_path):
    store, _ = setup
    store.export_archive(
        tmp_path / "public", "example", signup_url="https://signup.example/subscribe"
    )
    html = (tmp_path / "public" / "newsletter" / "index.html").read_text(encoding="utf-8")
    assert 'name="purpose" value="newsletter"' in html
    assert 'name="city" value="example"' in html
    assert 'name="website"' in html
    assert "Confirm your email" in html
    assert "separate from episode alerts" in html


def test_sponsor_expiry_and_invoice_url_validation(setup):
    sponsor = {
        "name": "Local Shop",
        "text": "A local message",
        "url": "https://shop.example",
        "approved": True,
        "starts_at": "2026-12-01T00:00:00+00:00",
        "ends_at": "2026-12-02T00:00:00+00:00",
    }
    saved = issue(setup, funding_enabled=True, sponsor=sponsor)
    assert "Local Shop" not in render_issue(saved, now=NOW)["html"]
    assert "Local Shop" in render_issue(saved, now=NOW - timedelta(days=2))["html"]
    with pytest.raises(ReviewError, match="http"):
        issue(setup, funding_enabled=True, sponsor={**sponsor, "invoice_url": "javascript:bad"})


def test_future_archive_entry_can_appear_without_another_export(setup, tmp_path):
    store, _ = setup
    saved = issue(setup)
    due = NOW + timedelta(hours=1)
    store.schedule(saved["id"], due.isoformat(), now=NOW)
    store.export_archive(tmp_path / "public", "example", now=NOW)
    index = (tmp_path / "public" / "newsletter" / "index.html").read_text(encoding="utf-8")
    assert f'data-publish-at="{due.isoformat()}" hidden' in index
    assert saved["id"] in index
    assert '<script src="../assets/archive.js" defer></script>' in index
    assert (tmp_path / "public" / "assets" / "archive.js").is_file()


def test_archive_script_reveals_at_due_time_and_after_reload():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node needed for deterministic browser script execution")
    source = (
        Path(__file__).parents[2] / "src" / "civiccast_brief" / "site" / "static" / "archive.js"
    )
    script = r"""
const fs = require('fs');
let now = Date.parse('2026-12-03T00:00:00Z');
Date.now = () => now;
const due = now + 60000;
const row = {dataset: {publishAt: new Date(due).toISOString()}, hidden: true};
const invalid = {dataset: {publishAt: 'invalid'}, hidden: false};
global.document = {querySelectorAll: () => [row, invalid]};
let timers = [];
global.setTimeout = (fn, delay) => {timers.push([fn, delay]);};
const code = fs.readFileSync(process.argv[1], 'utf8');
eval(code);
if (!row.hidden || !invalid.hidden || timers.length !== 1 || timers[0][1] !== 60000) throw Error('future edition visible');
now = due;
timers.shift()[0]();
if (row.hidden || timers.length) throw Error('edition did not reveal at due time');
row.hidden = true;
eval(code);
if (row.hidden) throw Error('edition stayed hidden after a later reload');
"""
    subprocess.run([node, "-e", script, str(source)], check=True, timeout=10)


def test_the_evidence_links_have_a_clean_separator():
    links = [{"label": name, "url": f"https://example.org/{name}"} for name in ("one", "two")]
    item = {"title": "T", "dek": "D", "url": "https://example.org/", "evidence": links}
    html = render_issue({"masthead": "M", "title": "T", "intro": "I", "items": [item]})["html"]
    assert ">one</a> \N{MIDDLE DOT} <a" in html
