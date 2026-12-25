"""The hub's plain and weekly-run folder layouts: discovery, paths, and scheduling."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from civiccast_brief.review import web as web_module
from civiccast_brief.review.cli import build_parser
from civiccast_brief.review.hub import make_hub_app
from civiccast_brief.review.run_due import run_due
from civiccast_brief.review.store import ReviewStore

EMAIL = "editor@example.com"
PASSWORD = "desk-test-password"
WEEKLY_ON = {
    "enabled": True,
    "schedule": {"day": "monday", "time": "06:00", "timezone": "America/Denver"},
    "days": 14,
    "diarize": False,
}


class RecordingStation:
    """Stands in for a Station, recording the paths and schedule flags it was built with."""

    def __init__(self, db, *args, **kwargs) -> None:
        self.db = Path(db)
        self.scheduled = bool(kwargs.get("scheduled", False))
        self.publish_steps = [list(step) for step in kwargs.get("publish", [])]
        self.publish_problem = lambda: ""
        self.started = 0
        self.stopped = 0
        self.reconfigured: list[dict] = []

    def request_publish(self) -> None:
        pass

    def status(self):
        return None

    def last_weekly_run(self):
        return None

    def has_run(self, trigger: str, status: str) -> bool:
        return False

    def start(self) -> None:
        self.started += 1

    def stop(self, timeout: float = 5.0) -> None:
        self.stopped += 1

    def run_now(self):
        return 1

    def set_publish(self, steps, problem=None) -> None:
        self.publish_steps = [list(step) for step in steps]

    def reconfigure(self, **kwargs) -> None:
        self.reconfigured.append(kwargs)
        if "scheduled" in kwargs:
            self.scheduled = bool(kwargs["scheduled"])


def write_identity(city_dir: Path, *, name: str, slug: str | None = None) -> None:
    city_dir.mkdir(parents=True, exist_ok=True)
    data = {"name": name, "state": "Colorado"}
    if slug is not None:
        data["slug"] = slug
    (city_dir / "city.json").write_text(json.dumps(data), encoding="utf-8")


def add_item(db: Path, meeting_id: str, title: str) -> None:
    with ReviewStore(db) as store:
        store.add_item(
            meeting_id=meeting_id,
            title=title,
            meeting_date="2026-11-04",
            body="City Council",
            speakers={"voice 01": "unknown"},
            recap="Recap.",
            script="[S1] Script.",
        )


def write_plain_city(
    cities: Path, slug: str, *, name: str, title: str, schedule_on: bool = False
) -> Path:
    folder = cities / slug
    city_dir = folder / "city"
    (folder / "runs" / "weekly").mkdir(parents=True, exist_ok=True)
    write_identity(city_dir, name=name)
    if schedule_on:
        (city_dir / "weekly.json").write_text(json.dumps(WEEKLY_ON), encoding="utf-8")
    add_item(folder / "desk.db", f"{slug}-meeting", title)
    return folder


def write_weekly_city(
    cities: Path,
    folder_name: str,
    city_name: str,
    *,
    name: str,
    title: str,
    slug: str | None = None,
    schedule_on: bool = True,
) -> Path:
    folder = cities / folder_name
    city_dir = folder / "cities" / city_name
    (folder / "runs" / "weekly").mkdir(parents=True, exist_ok=True)
    write_identity(city_dir, name=name, slug=slug)
    if schedule_on:
        (city_dir / "weekly.json").write_text(json.dumps(WEEKLY_ON), encoding="utf-8")
    add_item(folder / "desk.db", f"{folder_name}-meeting", title)
    return folder


def anon(app) -> TestClient:
    return TestClient(app, base_url="https://127.0.0.1")


def sign_up(client: TestClient, app) -> TestClient:
    reply = client.post(
        "/sign-up",
        data={
            "token": app.state.hub.token,
            "email": EMAIL,
            "password": PASSWORD,
            "confirm": PASSWORD,
        },
        follow_redirects=False,
    )
    assert reply.status_code == 303, reply.text
    return client


@pytest.fixture
def fake_station(monkeypatch):
    monkeypatch.setattr(web_module, "Station", RecordingStation)


def test_two_weekly_layout_children_serve_the_right_slug_db_and_work_folder(tmp_path, fake_station):
    cities = tmp_path / "cities"
    longmont = write_weekly_city(
        cities,
        "weekly-real",
        "longmont",
        name="Longmont",
        title="LONGMONT ONLY STORY",
        slug="longmont",
    )
    boulder = write_weekly_city(
        cities,
        "weekly-boulder",
        "boulder",
        name="Boulder",
        title="BOULDER ONLY STORY",
    )
    app = make_hub_app(tmp_path / "hub.db", cities)

    with anon(app) as client:
        sign_up(client, app)
        longmont_page = client.get("/c/longmont/")
        boulder_page = client.get("/c/boulder/")
        assert longmont_page.status_code == 200, longmont_page.text
        assert boulder_page.status_code == 200, boulder_page.text
        assert "LONGMONT ONLY STORY" in longmont_page.text
        assert "BOULDER ONLY STORY" not in longmont_page.text
        assert "BOULDER ONLY STORY" in boulder_page.text
        assert "LONGMONT ONLY STORY" not in boulder_page.text

        longmont_desk = app.state.hub.desks["longmont"]
        boulder_desk = app.state.hub.desks["boulder"]
        assert longmont_desk.store.path == longmont / "desk.db"
        assert longmont_desk.weekly_work == longmont / "runs" / "weekly"
        assert longmont_desk.city_dir == longmont / "cities" / "longmont"
        assert boulder_desk.store.path == boulder / "desk.db"
        assert boulder_desk.weekly_work == boulder / "runs" / "weekly"
        assert boulder_desk.city_dir == boulder / "cities" / "boulder"
        assert longmont_desk.station.scheduled is False
        assert boulder_desk.station.scheduled is False
        assert longmont_desk.station.started == 1
        assert boulder_desk.station.started == 1

    assert longmont_desk.station.stopped == 1
    assert boulder_desk.station.stopped == 1


def test_mixed_layout_serves_both_and_skips_other_children(tmp_path, fake_station):
    cities = tmp_path / "cities"
    alpha = write_plain_city(
        cities, "alpha", name="Alpha City", title="ALPHA PLAIN STORY", schedule_on=True
    )
    bravo = write_weekly_city(
        cities,
        "weekly-bravo",
        "bravo",
        name="Bravo Town",
        title="BRAVO WEEKLY STORY",
    )
    scratch = cities / "scratch"
    scratch.mkdir()
    (scratch / "notes.txt").write_text("not a city", encoding="utf-8")
    two_cities = cities / "weekly-two"
    (two_cities / "runs" / "weekly").mkdir(parents=True)
    (two_cities / "desk.db").write_bytes(b"")
    write_identity(two_cities / "cities" / "one", name="One")
    write_identity(two_cities / "cities" / "two", name="Two")

    app = make_hub_app(tmp_path / "hub.db", cities)

    with anon(app) as client:
        sign_up(client, app)
        alpha_page = client.get("/c/alpha/")
        bravo_page = client.get("/c/bravo/")
        assert alpha_page.status_code == 200, alpha_page.text
        assert bravo_page.status_code == 200, bravo_page.text
        assert "ALPHA PLAIN STORY" in alpha_page.text
        assert "BRAVO WEEKLY STORY" in bravo_page.text
        assert client.get("/c/weekly-bravo/").status_code == 404
        assert client.get("/c/scratch/").status_code == 404
        assert client.get("/c/weekly-two/").status_code == 404

        alpha_desk = app.state.hub.desks["alpha"]
        bravo_desk = app.state.hub.desks["bravo"]
        assert alpha_desk.store.path == alpha / "desk.db"
        assert alpha_desk.weekly_work == alpha / "runs" / "weekly"
        assert alpha_desk.city_dir == alpha / "city"
        assert bravo_desk.store.path == bravo / "desk.db"
        assert bravo_desk.weekly_work == bravo / "runs" / "weekly"
        assert bravo_desk.city_dir == bravo / "cities" / "bravo"
        assert alpha_desk.station.scheduled is True
        assert bravo_desk.station.scheduled is False


def test_duplicate_slugs_keep_the_newest_desk_and_log_a_warning(tmp_path, fake_station, caplog):
    cities = tmp_path / "cities"
    first = write_weekly_city(
        cities,
        "a-weekly",
        "longmont",
        name="First Longmont",
        title="FIRST DUPLICATE STORY",
    )
    second = write_weekly_city(
        cities,
        "z-weekly",
        "longmont",
        name="Second Longmont",
        title="SECOND DUPLICATE STORY",
    )
    # An old copy sorted first (a dry run) must not win over the live desk. The items decide,
    # even when the old copy's file time is newer (opening a desk touches its files).
    for folder, stamp in ((first, "2026-12-15T09:58:11"), (second, "2026-12-17T10:32:00")):
        with sqlite3.connect(folder / "desk.db") as conn:
            conn.execute("UPDATE items SET updated_at = ?", (stamp,))
    os.utime(first / "desk.db", (2_000_000_000, 2_000_000_000))
    os.utime(second / "desk.db", (1_000_000_000, 1_000_000_000))
    app = make_hub_app(tmp_path / "hub.db", cities)

    with caplog.at_level(logging.WARNING, logger="civiccast_brief.review.hub"), anon(app) as client:
        sign_up(client, app)
        page = client.get("/c/longmont/")
        assert page.status_code == 200, page.text
        assert "SECOND DUPLICATE STORY" in page.text
        assert "FIRST DUPLICATE STORY" not in page.text
        assert app.state.hub.desks["longmont"].store.path == second / "desk.db"

    assert "duplicate city slug 'longmont'" in caplog.text
    assert "a-weekly" in caplog.text
    assert "z-weekly" in caplog.text


def test_weekly_layout_keeps_editor_publish_working_and_its_schedule_off(tmp_path, fake_station):
    cities = tmp_path / "cities"
    weekly = write_weekly_city(
        cities,
        "weekly-real",
        "longmont",
        name="Longmont",
        title="REVIEW ME",
        slug="longmont",
    )
    app = make_hub_app(tmp_path / "hub.db", cities)

    with anon(app) as client:
        sign_up(client, app)
        desk = app.state.hub.desks["longmont"]
        item = desk.store.list_items("review")[0]
        reply = client.post(
            f"/c/longmont/items/{item.id}/publish",
            data={"token": desk.app.state.desk.token, "hash": item.content_hash},
            follow_redirects=False,
        )
        assert reply.status_code == 303, reply.text
        assert desk.store.get_item(item.id).status == "published"

        saved = client.post(
            "/c/longmont/runs/schedule",
            data={
                "token": desk.app.state.desk.token,
                "enabled": "1",
                "day": "monday",
                "time": "06:00",
                "timezone": "America/Denver",
                "days": "14",
            },
            follow_redirects=False,
        )
        assert saved.status_code == 303, saved.text
        assert desk.station.reconfigured[-1]["scheduled"] is False
        assert desk.station.scheduled is False
        assert (weekly / "cities" / "longmont" / "weekly.json").is_file()


def test_no_schedule_turns_off_the_old_layout_station_too(tmp_path, fake_station):
    cities = tmp_path / "cities"
    write_plain_city(cities, "alpha", name="Alpha City", title="ALPHA STORY", schedule_on=True)
    app = make_hub_app(tmp_path / "hub.db", cities, no_schedule=True)

    with anon(app) as client:
        sign_up(client, app)
        desk = app.state.hub.desks["alpha"]
        assert desk.allow_schedule is False
        assert desk.station.scheduled is False

    parsed = build_parser().parse_args(
        ["serve", "--db", "hub.db", "--cities", "cities", "--no-schedule"]
    )
    assert parsed.no_schedule is True


def test_weekly_layout_desk_never_starts_the_weekly_job(tmp_path, fake_station):
    cities = tmp_path / "cities"
    write_weekly_city(
        cities, "weekly-real", "longmont", name="Longmont", title="T", slug="longmont"
    )
    app = make_hub_app(tmp_path / "hub.db", cities)
    with anon(app) as client:
        sign_up(client, app)
        token = app.state.hub.desks["longmont"].app.state.desk.token
        for path in ("/c/longmont/runs/now", "/c/longmont/runs/test"):
            reply = client.post(path, data={"token": token}, follow_redirects=False)
            assert reply.status_code == 409, (path, reply.text)
            assert "own Windows task" in reply.text
    lines: list[str] = []
    assert run_due(cities, out=lines.append, station_for=pytest.fail) == 0
    assert lines == ["longmont: runs from its own Windows task"]


def test_weekly_layout_page_explains_its_windows_task_and_omits_desk_runs(tmp_path, fake_station):
    cities = tmp_path / "cities"
    write_weekly_city(
        cities,
        "weekly-boulder",
        "boulder",
        name="Boulder",
        title="BOULDER STORY",
        slug="boulder",
    )
    app = make_hub_app(tmp_path / "hub.db", cities)

    with anon(app) as client:
        sign_up(client, app)
        page = client.get("/c/boulder/runs")
        assert page.status_code == 200, page.text
        assert (
            "Boulder's weekly job runs from its own Windows task on this computer. "
            "The desk does not start it."
        ) in page.text
        assert "Run now" not in page.text
        assert 'action="/c/boulder/runs/now"' not in page.text
        assert "Test one meeting" not in page.text
        assert 'action="/c/boulder/runs/schedule"' not in page.text

        city_page = client.get("/c/boulder/").text
        assert "Waiting for you" in city_page
        assert "Set up Boulder" not in city_page
        assert "Turn on the weekly job" not in city_page


def test_the_setup_test_skips_weekly_run_cities(tmp_path, fake_station):
    cities = tmp_path / "cities"
    write_weekly_city(
        cities, "weekly-real", "longmont", name="Longmont", title="T", slug="longmont"
    )
    app = make_hub_app(tmp_path / "hub.db", cities)
    with anon(app) as client:
        sign_up(client, app)
        client.post("/setup/test", data={"token": app.state.hub.token}, follow_redirects=False)
        assert app.state.hub.test_jobs.status() == []


def test_no_schedule_still_lets_the_editor_run_a_plain_city(tmp_path, fake_station):
    cities = tmp_path / "cities"
    write_plain_city(cities, "alpha", name="Alpha City", title="A", schedule_on=True)
    app = make_hub_app(tmp_path / "hub.db", cities, no_schedule=True)
    with anon(app) as client:
        sign_up(client, app)
        token = app.state.hub.desks["alpha"].app.state.desk.token
        reply = client.post("/c/alpha/runs/now", data={"token": token}, follow_redirects=False)
        assert reply.status_code == 303, reply.text
