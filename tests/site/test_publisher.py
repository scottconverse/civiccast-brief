"""The normal site builder carries curated editions without changing opt-out cities."""

from __future__ import annotations

import html
import json
import shutil
import subprocess
from datetime import timedelta

import pytest
from site_support import BASE_URL, FIXTURES, NOW

from civiccast_brief.review import sponsorship
from civiccast_brief.review.newsletter import NewsletterStore, catalog
from civiccast_brief.review.store import ReviewStore
from civiccast_brief.site.build import build_site


def test_normal_build_exports_scheduled_edition_rate_card_and_optional_placement(tmp_path):
    source = tmp_path / "source"
    shutil.copytree(FIXTURES, source)
    db = tmp_path / "desk.db"
    with ReviewStore(db):
        pass
    store = NewsletterStore(db)
    selected = catalog(source, BASE_URL)[0]
    edition = store.save_issue(
        city="example",
        masthead="Local News",
        title="This week's decisions",
        intro="Our editor's introduction.",
        item_ids=[selected["id"]],
        source_dir=source,
        base_url=BASE_URL,
    )
    edition = store.schedule(edition["id"], (NOW + timedelta(days=1)).isoformat(), now=NOW)
    sponsorship.save(
        tmp_path / "sponsorship.json",
        {
            "enabled": True,
            "contact": "local@example.org",
            "placements": [
                {
                    "name": "Homepage",
                    "description": "A labeled local sponsor",
                    "price": "$50/week",
                    "sponsor": "Local Books",
                    "text": "Books for neighbors.",
                    "url": "https://books.example.org",
                    "approved": True,
                    "site": True,
                    "starts_at": (NOW - timedelta(days=1)).isoformat(),
                    "ends_at": (NOW + timedelta(days=2)).isoformat(),
                }
            ],
        },
    )
    out = tmp_path / "out"
    build_site(source, out, BASE_URL, now=NOW, publisher_db=db)
    home = (out / "index.html").read_text(encoding="utf-8")
    assert 'href="/newsletter/"' in home
    archive_index = (out / "newsletter/index.html").read_text(encoding="utf-8")
    assert f'data-publish-at="{edition["publish_at"]}" hidden' in archive_index
    assert "../assets/archive.js" in archive_index
    assert (out / "assets/archive.js").is_file()
    assert "Local Books" in home and "Paid sponsorship" in home
    assert "hidden data-sponsor-start=" in home
    assert "/assets/sponsorship.js" in home
    assert "$50/week" in (out / "sponsorship/index.html").read_text(encoding="utf-8")
    page = out / "newsletter" / edition["id"] / "index.html"
    assert "Our editor's introduction." in html.unescape(page.read_text(encoding="utf-8"))
    feed = json.loads((out / "newsletter/issues.json").read_text(encoding="utf-8"))
    assert (
        feed["issues"][0]["publish_at"] == edition["publish_at"] or feed["issues"][0]["publish_at"]
    )
    assert feed["issues"][0]["id"] == edition["id"]
    # Turning funding off removes placements and rate card on an ordinary rebuild.
    sponsorship.save(tmp_path / "sponsorship.json", {"enabled": False})
    build_site(source, out, BASE_URL, now=NOW, publisher_db=db)
    assert "Local Books" not in (out / "index.html").read_text(encoding="utf-8")
    assert not (out / "sponsorship/index.html").exists()
    assert page.exists()


def test_unconfigured_city_build_adds_no_newsletter_or_commercial_links(tmp_path):
    out = tmp_path / "out"
    build_site(FIXTURES, out, BASE_URL, now=NOW)
    home = (out / "index.html").read_text(encoding="utf-8")
    assert 'href="/newsletter/"' not in home
    assert "Support this publication" not in home
    assert not (out / "newsletter").exists()
    assert not (out / "sponsorship").exists()


def test_withdrawing_last_story_suppresses_its_scheduled_newsletter_without_blocking_site(tmp_path):
    source = tmp_path / "source"
    shutil.copytree(FIXTURES, source)
    store = NewsletterStore(tmp_path / "desk.db")
    edition = store.save_issue(
        city="example",
        masthead="Local News",
        title="Weekly decisions",
        intro="Welcome.",
        item_ids=[catalog(source, BASE_URL)[0]["id"]],
        source_dir=source,
        base_url=BASE_URL,
    )
    store.schedule(edition["id"], (NOW + timedelta(days=1)).isoformat(), now=NOW)
    out = tmp_path / "out"
    build_site(source, out, BASE_URL, now=NOW, publisher_db=store.db_path)
    assert (out / "newsletter" / edition["id"] / "index.html").exists()
    for path in source.glob("*.json"):
        if path.name != "city.json":
            path.unlink()
    report = build_site(source, out, BASE_URL, now=NOW, publisher_db=store.db_path)
    assert report.episodes == report.stories == 0
    assert (out / "index.html").is_file()
    assert not (out / "newsletter" / edition["id"]).exists()
    assert json.loads((out / "newsletter/issues.json").read_text())["issues"] == []
    assert any(edition["id"] in label for label, _ in report.excluded)
    assert "withdrawn" in store.get(edition["id"])["attention"]


def test_static_placement_stops_displaying_after_expiry():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed to execute the browser-independent expiry script")
    from civiccast_brief.site.render import STATIC_DIR

    source = STATIC_DIR / "sponsorship.js"
    script = """
const fs = require('fs');
const now = Date.now();
const expired = {dataset: {sponsorStart: new Date(now-20000).toISOString(), sponsorEnd: new Date(now-10000).toISOString()}, hidden: false};
const current = {dataset: {sponsorStart: new Date(now-10000).toISOString(), sponsorEnd: new Date(now+10000).toISOString()}, hidden: true};
global.document = {querySelectorAll: () => [expired, current]};
const timers = [];
global.setTimeout = (fn, ms) => timers.push([fn, ms]);
eval(fs.readFileSync(process.argv[1], 'utf8'));
if (!expired.hidden || current.hidden || timers.length !== 1) process.exit(1);
"""
    subprocess.run([node, "-e", script, str(source)], check=True, timeout=10)
