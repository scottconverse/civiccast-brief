"""Archive history must not make the bounded worker delivery feed unusable."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from civiccast_brief.review.newsletter import NewsletterStore, catalog

NOW = datetime(2026, 12, 3, tzinfo=UTC)


def editions(tmp_path, dates, *, intro="Hello neighbors."):
    source = tmp_path / "source"
    shutil.copytree(Path(__file__).parents[1] / "site/fixtures/episodes", source)
    store = NewsletterStore(tmp_path / "desk.db")
    base = store.save_issue(
        city="example",
        masthead="Local Weekly",
        title="Local decisions",
        intro=intro,
        item_ids=[catalog(source, "https://example.org")[0]["id"]],
        source_dir=source,
        base_url="https://example.org",
    )
    for number, date in enumerate(dates):
        item = {
            **base,
            "id": f"edition-{number:03}",
            "status": "scheduled",
            "publish_at": date.isoformat(),
            "archive_url": f"https://example.org/newsletter/edition-{number:03}/",
        }
        store._put(item)
    return store


def test_old_archive_editions_do_not_stop_delivery_of_the_101st_issue(tmp_path):
    dates = [NOW - timedelta(days=8 + n) for n in range(100)] + [NOW]
    store = editions(tmp_path, dates)
    store.export_archive(tmp_path / "public", "example", now=NOW)
    folder = tmp_path / "public/newsletter"
    feed = json.loads((folder / "issues.json").read_text())
    assert [i["id"] for i in feed["issues"]] == ["edition-100"]
    assert all((folder / f"edition-{n:03}/index.html").is_file() for n in range(101))
    index = (folder / "index.html").read_text()
    assert "edition-000" in index and "edition-100" in index


def test_future_queue_is_bounded_and_omissions_need_editor_attention(tmp_path):
    store = editions(tmp_path, [NOW + timedelta(days=7 * n) for n in range(101)])
    store.export_archive(tmp_path / "public", "example", now=NOW)
    feed = json.loads((tmp_path / "public/newsletter/issues.json").read_text())
    assert len(feed["issues"]) == 100
    assert feed["issues"][0]["id"] == "edition-000"
    assert feed["issues"][-1]["id"] == "edition-099"
    assert "delivery feed" in store.get("edition-100")["attention"].lower()
    assert len(store.export_excluded) == 1
    assert (tmp_path / "public/newsletter/edition-100/index.html").exists()
    store.export_archive(tmp_path / "public", "example", now=NOW + timedelta(days=8))
    assert "attention" not in store.get("edition-100")


def test_delivery_size_bound_keeps_complete_archive(tmp_path):
    store = editions(tmp_path, [NOW] * 30, intro="Neighborhood news. " * 2500)
    store.export_archive(tmp_path / "public", "example", now=NOW)
    folder = tmp_path / "public/newsletter"
    raw = (folder / "issues.json").read_text()
    feed = json.loads(raw)
    assert len(raw) <= 2_000_000
    assert 0 < len(feed["issues"]) < 30
    assert len(store.export_excluded) == 30 - len(feed["issues"])
    assert all((folder / f"edition-{n:03}/index.html").is_file() for n in range(30))


@pytest.mark.parametrize("intro", ["x" * 210_000, "📰" * 100_001])
def test_one_oversize_issue_does_not_block_other_deliveries(tmp_path, intro):
    store = editions(tmp_path, [NOW, NOW])
    item = store.get("edition-000")
    item["intro"] = intro
    store._put(item)
    store.export_archive(tmp_path / "public", "example", now=NOW)
    feed = json.loads((tmp_path / "public/newsletter/issues.json").read_text())
    assert [i["id"] for i in feed["issues"]] == ["edition-001"]
    assert "delivery" in store.get("edition-000")["attention"]
