"""A tiny city fixture read end to end, with no writes to city data."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from civiccast_brief.review.store import ITEMS_TABLE, OTHER_TABLES
from civiccast_brief.status import cities as cities_mod
from civiccast_brief.status.cities import (
    aggregate_output,
    city_site_url,
    collect_cities,
    open_sqlite_readonly,
)


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _insert_item(
    conn: sqlite3.Connection,
    *,
    kind: str,
    meeting_id: str,
    title: str,
    meeting_date: str,
    status: str,
    updated_at: str,
    published_at: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO items"
        " (kind, meeting_id, title, meeting_date, status, published_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (kind, meeting_id, title, meeting_date, status, published_at, updated_at),
    )


def _build_city(root: Path) -> dict[str, Path]:
    folder = root / "weekly-real"
    city_config = folder / "cities" / "longmont" / "city.json"
    _write_json(city_config, {"slug": "longmont", "name": "Longmont"})

    state_path = folder / "runs" / "weekly" / "weekly-state.json"
    _write_json(
        state_path,
        {
            "format": 1,
            "meetings": {
                "youtube:a": {
                    "title": "City Council",
                    "week": "2026-12-14",
                    "day": "2026-12-15",
                    "status": "done",
                    "folder": str(folder / "runs" / "weekly" / "meeting-a"),
                    "done": ["article", "episode"],
                    "article": "article.json",
                    "script_txt": "script.txt",
                    "script_json": "script.json",
                    "brief": "",
                    "roster": [],
                    "documents": [],
                },
                "youtube:b": {
                    "title": "City Council",
                    "week": "2026-12-14",
                    "day": "2026-12-17",
                    "status": "done",
                    "folder": str(folder / "runs" / "weekly" / "meeting-b"),
                    "done": ["article", "episode"],
                    "article": "article.json",
                    "script_txt": "script.txt",
                    "script_json": "script.json",
                    "brief": "",
                    "roster": [],
                    "documents": [],
                },
                "youtube:c": {
                    "title": "Planning Board",
                    "week": "2026-12-07",
                    "day": "2026-12-08",
                    "status": "done",
                    "folder": str(folder / "runs" / "weekly" / "meeting-c"),
                    "done": ["article", "episode"],
                },
            },
            "roundups": {
                "2026-12-14": {
                    "status": "done",
                    "meetings": ["youtube:a", "youtube:b"],
                    "done": ["recap", "script", "title", "article", "episode"],
                    "error": "",
                }
            },
            "roundups_on": True,
            "built": {"youtube:a": "ep-a"},
            "built_from": {"youtube:a": "hash-a"},
            "stories_from": {"youtube:a": "hash-a"},
        },
    )

    db_path = folder / "desk.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(ITEMS_TABLE.format(name="items") + OTHER_TABLES)
        _insert_item(
            conn,
            kind="episode",
            meeting_id="youtube:a",
            title="Longmont City Council",
            meeting_date="2026-12-15",
            status="published",
            updated_at="2026-12-15T20:00:00-07:00",
            published_at="2026-12-15T20:00:00-07:00",
        )
        _insert_item(
            conn,
            kind="episode",
            meeting_id="youtube:old",
            title="Longmont City Council (October)",
            meeting_date="2026-10-01",
            status="published",
            updated_at="2026-10-01T20:00:00-06:00",
            published_at="2026-10-01T20:00:00-06:00",
        )
        _insert_item(
            conn,
            kind="article",
            meeting_id="roundup 2026-12-14",
            title="Longmont weekly roundup",
            meeting_date="2026-12-18",
            status="held",
            updated_at="2026-12-18T10:00:00-07:00",
        )
        _insert_item(
            conn,
            kind="article",
            meeting_id="youtube:a",
            title="Council story waiting for an editor",
            meeting_date="2026-12-15",
            status="review",
            updated_at="2026-12-16T10:00:00-07:00",
        )
        _insert_item(
            conn,
            kind="episode",
            meeting_id="youtube:killed",
            title="Killed episode",
            meeting_date="2026-12-01",
            status="killed",
            updated_at="2026-12-01T10:00:00-07:00",
        )
        conn.commit()
    finally:
        conn.close()

    episodes = folder / "live" / "episodes"
    _write_json(
        episodes / "ep-a.json",
        {
            "approved": True,
            "meeting_date": "2026-12-15",
            "published": "2026-12-15T20:00:00-07:00",
            "audio": {"duration_s": 1800.0},
        },
    )
    _write_json(
        episodes / "ep-b.json",
        {
            "approved": True,
            "meeting_date": "2026-12-10",
            "published": "2026-12-10T20:00:00-07:00",
            "audio": {"duration_s": 900.0},
        },
    )
    _write_json(
        episodes / "unapproved.json",
        {
            "approved": False,
            "meeting_date": "2026-12-09",
            "audio": {"duration_s": 9999.0},
        },
    )
    _write_json(episodes / "city.json", {"slug": "longmont"})
    _write_json(episodes / "roster.json", {"members": []})

    logs = folder / "live" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "2026-12-16_0705.log").write_text(
        (
            "2026-12-16T07:05:40 weekly run started\n"
            "2026-12-16T07:05:41 roundup: failed: roundup article stage failed\n"
            "2026-12-16T07:05:42 CHECK RESULT: FAIL\n"
            "2026-12-16T07:05:43 [receipt] task=roundup body='City Council' "
            "provider=ollama model=deepseek-v4.1-flash:1214-cloud secs=39.8 "
            "in=33899 out=16281\n"
            "2026-12-16T07:05:44 weekly run exit code 1\n"
            "2026-12-16T07:06:03 deploy exit code 0\n"
            "2026-12-16T07:06:04 Deployment complete! Take a peek over at "
            "https://abc.civiccast-brief-longmont.pages.dev\n"
        ),
        encoding="utf-8",
    )
    (logs / "publish-2026-12-17_0900.log").write_text(
        (
            "2026-12-17T09:00:01 publish run started\n"
            "2026-12-17T09:01:02 publish exit code 0\n"
            "2026-12-17T09:01:03 deploy exit code 0\n"
            "2026-12-17T09:01:04 Deployment complete! Take a peek over at "
            "https://new.civiccast-brief-longmont.pages.dev\n"
        ),
        encoding="utf-8",
    )
    return {
        "root": root,
        "folder": folder,
        "db": db_path,
        "state": state_path,
        "logs": logs,
    }


def _snapshot(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_city_site_url_reads_city_config_and_falls_back_to_the_live_host(
    tmp_path: Path,
) -> None:
    configured = tmp_path / "configured"
    _write_json(
        configured / "city.json",
        {"slug": "erie", "name": "Erie", "site_url": "https://erie.example"},
    )
    assert city_site_url(configured, "erie") == ("https://erie.example", "Erie")

    fallback = tmp_path / "fallback"
    _write_json(fallback / "city.json", {"slug": "erie", "name": "Erie"})
    assert city_site_url(fallback, "erie") == (
        "https://erie.civiccastbrief.org",
        "Erie",
    )


def test_fixture_city_reads_correctly_and_is_never_written(tmp_path: Path) -> None:
    fixture = _build_city(tmp_path / "scratch")
    root = fixture["root"]
    before = _snapshot(root)
    now = datetime(2026, 12, 21, 12, 0).astimezone()

    collection = collect_cities(root, now=now, cities=("longmont",))

    assert collection.available is True
    city = collection.cities[0]
    assert (city.slug, city.name) == ("longmont", "Longmont")
    assert city.folder_exists is True and city.available is True
    assert city.site_url == "https://longmont.civiccastbrief.org"
    assert city.latest_week == "2026-12-14"
    assert (city.meetings_found, city.meetings_built, city.meetings_processed) == (2, 2, 3)
    assert city.items == {"published": 2, "held": 1, "review": 1, "killed": 1}
    assert city.roundup["status"] == "done"
    assert city.roundup["week"] == "2026-12-14"
    assert city.roundup["meetings"] == 2
    assert city.roundup_item is not None
    assert city.roundup_item["status"] == "held"
    assert city.review_older_than_3d == {
        "count": 1,
        "oldest_title": "Council story waiting for an editor",
        "oldest_since": "2026-12-16T10:00:00-07:00",
    }
    assert city.last_episode_date == "2026-12-15"
    assert city.audio_seconds == 2700.0
    assert city.public_dict()["audio_minutes"] == 45.0
    assert city.desk_available is True
    assert len(city.published_episodes) == 2

    assert city.last_run is not None
    assert city.last_run["status"] == "failed"
    assert city.last_run["exit_code"] == 1
    assert city.last_run["roundup_status"] == "failed"
    assert city.last_run["check_result"] == "FAIL"
    assert city.last_deploy is not None
    assert city.last_deploy["ok"] is True
    assert city.last_deploy["url"] == "https://new.civiccast-brief-longmont.pages.dev"
    assert len(collection.model_calls) == 1
    call = collection.model_calls[0]
    assert (call.provider, call.model, call.tokens_in, call.tokens_out) == (
        "ollama",
        "deepseek-v4.1-flash:1214-cloud",
        33899,
        16281,
    )
    assert [event["kind"] for event in collection.events] == [
        "run",
        "deploy",
        "run",
        "deploy",
    ]

    output = aggregate_output([city], now=now)
    assert len(output["weeks"]) == 8
    assert output["episodes_published"] == 1  # the October episode is outside eight weeks
    assert [week["episodes"] for week in output["weeks"]].count(1) == 1
    assert output["cities"][0]["episodes"] == 2  # per-city all-time total
    assert output["meetings_processed"] == 3
    assert output["audio_minutes"] == 45.0

    after = _snapshot(root)
    assert after == before
    assert not (fixture["db"].with_name("desk.db-wal")).exists()
    assert not (fixture["db"].with_name("desk.db-shm")).exists()
    assert not (fixture["db"].with_name("desk.db-journal")).exists()


def test_city_sqlite_opens_mode_ro_uri_and_refuses_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = _build_city(tmp_path / "scratch")
    db_path = fixture["db"]
    real_connect = sqlite3.connect
    calls: list[dict[str, Any]] = []

    def tracking_connect(database: str, *args: Any, **kwargs: Any) -> sqlite3.Connection:
        calls.append({"database": database, "uri": kwargs.get("uri")})
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr(cities_mod.sqlite3, "connect", tracking_connect)
    conn = open_sqlite_readonly(db_path)
    try:
        assert conn.execute("PRAGMA query_only").fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError):
            conn.execute(
                "INSERT INTO items"
                " (kind, meeting_id, title, meeting_date, status, updated_at)"
                " VALUES ('episode', 'new', 'New', '2026-12-21', 'review', "
                "'2026-12-21T12:00:00-07:00')"
            )
    finally:
        conn.close()

    assert len(calls) == 1
    assert calls[0]["database"].startswith("file:")
    assert "?mode=ro" in calls[0]["database"]
    assert calls[0]["uri"] is True
    assert not (db_path.with_name("desk.db-wal")).exists()
    assert not (db_path.with_name("desk.db-shm")).exists()
    assert not (db_path.with_name("desk.db-journal")).exists()


def test_closed_wal_database_does_not_gain_sidecars_and_live_wal_is_readable(
    tmp_path: Path,
) -> None:
    closed = tmp_path / "closed.db"
    writer = sqlite3.connect(closed)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, title TEXT)")
    writer.execute("INSERT INTO items (title) VALUES ('closed')")
    writer.commit()
    writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    writer.close()
    assert not (tmp_path / "closed.db-wal").exists()
    assert not (tmp_path / "closed.db-shm").exists()

    reader = open_sqlite_readonly(closed)
    try:
        assert reader.execute("SELECT title FROM items").fetchone()[0] == "closed"
    finally:
        reader.close()
    assert not (tmp_path / "closed.db-wal").exists()
    assert not (tmp_path / "closed.db-shm").exists()

    live = tmp_path / "live.db"
    writer = sqlite3.connect(live)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, title TEXT)")
    writer.execute("INSERT INTO items (title) VALUES ('live')")
    writer.commit()
    assert (tmp_path / "live.db-wal").exists()
    assert (tmp_path / "live.db-shm").exists()
    before = {path.name for path in tmp_path.iterdir()}

    reader = open_sqlite_readonly(live)
    try:
        assert reader.execute("SELECT title FROM items").fetchone()[0] == "live"
        assert {path.name for path in tmp_path.iterdir()} == before
    finally:
        reader.close()
        writer.close()


def test_date_text_reads_the_desks_written_out_dates() -> None:
    """The desk stores "November 19, 2026"; cutting it at 10 characters gave "November 1"."""
    from civiccast_brief.status.cities import _date_text

    assert _date_text("November 19, 2026") == "2026-11-19"
    assert _date_text("December 7, 2026 and December 14, 2026") == "2026-12-14"
    assert _date_text("2026-12-17T09:36:02-07:00") == "2026-12-17"
    assert _date_text("") == ""
