"""Newsletter selections use the same per-meeting name corrections as public pages."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime, timedelta
from html import unescape
from pathlib import Path

import pytest

from civiccast_brief.review.newsletter import NewsletterStore, catalog
from civiccast_brief.review.store import ReviewError
from civiccast_brief.site.build import build_site

FIXTURES = Path(__file__).parents[1] / "site" / "fixtures" / "episodes"
BASE = "https://local.example"
NOW = datetime(2026, 12, 3, tzinfo=UTC)


def corrected_source(tmp_path, standalone):
    source = tmp_path / "source"
    shutil.copytree(FIXTURES, source)
    path = source / "ep-2026-10-20-example-council.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["article"]["headline"] = "Council Member Shaw proposes annexation"
    data["article"]["dek"] = "Council Member Shaw explains the vote."
    data["name_fixes"] = [{"from": "Council Member Shaw", "to": "Council Member Neal Shah"}]
    if standalone:
        path.unlink()
        path = source / "stories" / "council.json"
        path.parent.mkdir()
    path.write_text(json.dumps(data), encoding="utf-8")
    # Another meeting's Shaw is a different person and must remain untouched.
    other = json.loads(json.dumps(data))
    other["id"] = "2026-10-22-another-meeting"
    other.pop("name_fixes")
    (source / "another-meeting.json").write_text(json.dumps(other), encoding="utf-8")
    return source, path, data["id"]


@pytest.mark.parametrize("standalone", [False, True], ids=["episode", "standalone-story"])
def test_catalog_matches_published_name_corrections_without_cross_meeting_leak(
    tmp_path, standalone
):
    source, _, identity = corrected_source(tmp_path, standalone)
    selected = {item["id"]: item for item in catalog(source, BASE)}
    out = tmp_path / "out"
    build_site(source, out, BASE, now=NOW)
    section = "stories" if standalone else "episodes"
    page = unescape((out / section / identity / "index.html").read_text(encoding="utf-8"))
    assert "Council Member Neal Shah proposes annexation" in page
    assert selected[identity]["title"] == "Council Member Neal Shah proposes annexation"
    assert selected[identity]["dek"] == "Council Member Neal Shah explains the vote."
    assert (
        selected["2026-10-22-another-meeting"]["title"] == "Council Member Shaw proposes annexation"
    )


@pytest.mark.parametrize("standalone", [False, True], ids=["episode", "standalone-story"])
def test_changed_visible_name_correction_invalidates_scheduled_snapshot(
    tmp_path, standalone, monkeypatch
):
    source, path, identity = corrected_source(tmp_path, standalone)
    store = NewsletterStore(tmp_path / "desk.db")
    issue = store.save_issue(
        city="example",
        masthead="Local Weekly",
        title="This week",
        intro="Welcome.",
        item_ids=[identity],
        source_dir=source,
        base_url=BASE,
    )
    store.schedule(issue["id"], (NOW + timedelta(hours=1)).isoformat(), now=NOW)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["name_fixes"][0]["to"] = "Council Member Neel Shah"
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setenv("NEWSLETTER_TEST_TO", "controlled@example.test")
    sent = []
    with pytest.raises(ReviewError, match="changed or withdrawn"):
        store.send_test(issue["id"], "controlled@example.test", transport=sent.append)
    assert sent == []
