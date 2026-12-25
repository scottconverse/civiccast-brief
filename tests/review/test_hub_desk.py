"""The hub editor desk: Today, queues, story flow, fonts and the single-city fallback."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import deque
from datetime import UTC, datetime, timedelta
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import pytest
from desk_signin import signed_in
from fastapi.testclient import TestClient

from civiccast_brief.review import listing, weekly_task
from civiccast_brief.review import web as web_module
from civiccast_brief.review.hub import make_hub_app
from civiccast_brief.review.store import ReviewStore
from civiccast_brief.review.web import make_desk_app

EMAIL = "editor@example.com"
PASSWORD = "desk-test-password"


class FakeStation:
    """Stands in for a city's Station; the hub tests never run a real job."""

    def __init__(self, *args, **kwargs) -> None:
        self.started = 0
        self.stopped = 0
        self.publish_steps = []
        self.publish_problem = lambda: ""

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


def anon(app) -> TestClient:
    return TestClient(app, base_url="https://127.0.0.1")


def sign_up(client: TestClient, app) -> None:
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


def make_city(cities: Path, slug: str, name: str) -> Path:
    folder = cities / slug
    (folder / "city").mkdir(parents=True, exist_ok=True)
    (folder / "runs" / "weekly").mkdir(parents=True, exist_ok=True)
    (folder / "city" / "city.json").write_text(
        json.dumps({"name": name, "state": "Colorado"}), encoding="utf-8"
    )
    return folder


def set_updated_at(db: Path, item_id: int, value: str) -> None:
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE items SET updated_at = ? WHERE id = ?", (value, item_id))


def add_item(
    db: Path,
    title: str,
    *,
    meeting_id: str,
    status: str = "review",
    checks_passed: bool | None = None,
    checks_note: str = "",
    updated_at: str | None = None,
    published_at: str | None = None,
    note: str = "",
    body: str = "City Council",
    article: dict | None = None,
) -> int:
    with ReviewStore(db) as store:
        item = store.add_item(
            meeting_id=meeting_id,
            title=title,
            meeting_date="2026-12-01",
            body=body,
            speakers={} if article is not None else {"voice 01": "unknown"},
            recap="" if article is not None else "Recap.",
            script="" if article is not None else "[S1] Script.",
            kind="article" if article is not None else "episode",
            article=article,
            checks_passed=checks_passed,
            checks_note=checks_note,
        )
        if status == "held":
            assert store.hold(item.id, note)
        elif status == "published":
            assert store.publish(item.id)
        elif status == "killed":
            assert store.kill(item.id, note)
        elif status != "review":
            raise AssertionError(f"unknown status {status}")
    if updated_at is not None:
        set_updated_at(db, item.id, updated_at)
    if published_at is not None:
        with sqlite3.connect(db) as conn:
            conn.execute("UPDATE items SET published_at = ? WHERE id = ?", (published_at, item.id))
    return item.id


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        for name, value in attrs:
            if name == "href" and value:
                self.hrefs.append(value)


def _article() -> dict:
    return {
        "headline": "Council approves budget",
        "dek": "The vote was 6-1.",
        "sections": [
            {
                "heading": "The vote",
                "paragraphs": [{"text": "The budget passed 6-1.", "cites": ["claim-1"]}],
            }
        ],
        "votes": [{"motion": "Adopt the budget", "result": "passed"}],
        "quotes": [{"speaker": "Mayor", "text": "Yes."}],
        "topics": ["budget"],
    }


def hub_app(tmp_path: Path, monkeypatch, cities: Path):
    monkeypatch.setattr(web_module, "Station", FakeStation)
    # Never ask this computer's Task Scheduler; the Linux test machine has none.
    not_installed = weekly_task.TaskStatus(installed=False)
    monkeypatch.setattr(weekly_task, "status", lambda _runner: not_installed)
    return make_hub_app(tmp_path / "hub.db", cities)


def test_today_lists_waiting_items_from_two_cities_newest_first_with_counts(tmp_path, monkeypatch):
    cities = tmp_path / "cities"
    make_city(cities, "alpha", "Alpha City")
    make_city(cities, "bravo", "Bravo Town")
    alpha_new = add_item(
        cities / "alpha" / "desk.db",
        "Alpha One",
        meeting_id="alpha-1",
        checks_passed=False,
        checks_note=("CHECK RESULT: FAIL\nheadline name: name 'X' is not in the cited claims"),
        updated_at="2026-12-20T12:00:00-07:00",
    )
    bravo_mid = add_item(
        cities / "bravo" / "desk.db",
        "Bravo Two",
        meeting_id="bravo-2",
        updated_at="2026-12-20T11:00:00-07:00",
    )
    alpha_old = add_item(
        cities / "alpha" / "desk.db",
        "Alpha Three",
        meeting_id="alpha-3",
        updated_at="2026-12-20T10:00:00-07:00",
    )
    add_item(
        cities / "alpha" / "desk.db",
        "Alpha Held",
        meeting_id="alpha-held",
        status="held",
        updated_at="2026-12-20T09:30:00-07:00",
    )
    add_item(
        cities / "alpha" / "desk.db",
        "Alpha Published",
        meeting_id="alpha-published",
        status="published",
        updated_at="2026-12-20T09:00:00-07:00",
    )

    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        page = client.get("/")
        assert page.status_code == 200, page.text
        assert "all 2 cities" in page.text
        assert "3 stories need you." in page.text
        rows = page.text.split('<li class="story-row')
        assert len(rows) == 4
        assert page.text.find("Alpha One") < page.text.find("Bravo Two")
        assert page.text.find("Bravo Two") < page.text.find("Alpha Three")
        assert '<li class="story-row is-next"' in page.text
        assert rows[1].startswith(' is-next" id=')
        assert rows[2].startswith('"')
        assert ">Next</span>" in rows[1]
        assert "Next" not in rows[2]
        assert "Stopped because:" in rows[1]
        assert (
            "Stopped because:</strong> The headline says 'X', but the story's facts do not "
            "mention that name."
        ) in unescape(rows[1])
        for banned in ("cited claims", "dek", "document brief", "flagged", "The check flagged"):
            assert banned not in unescape(rows[1])
        assert "CHECK RESULT" not in page.text
        assert f'href="/?read=alpha%3A{alpha_new}#row-alpha-{alpha_new}"' in rows[1]
        assert f'href="/?read=bravo%3A{bravo_mid}#row-bravo-{bravo_mid}"' in rows[2]
        assert f'href="/?read=alpha%3A{alpha_old}#row-alpha-{alpha_old}"' in rows[3]
        for row in rows[1:]:
            assert ">Read</a>" in row
            assert "Publish" in row
            assert "Hold" in row
            assert "Kill" in row
        assert re.findall(r'<span class="side-count">(\d+)</span>', page.text) == [
            "3",
            "1",
            "0",
            "1",
            "2",
        ]


def test_a_city_whose_desk_was_not_opened_is_counted_without_loading_it(tmp_path, monkeypatch):
    cities = tmp_path / "cities"
    make_city(cities, "alpha", "Alpha City")
    add_item(
        cities / "alpha" / "desk.db",
        "Alpha Waiting",
        meeting_id="alpha-1",
        updated_at="2026-12-20T12:00:00-07:00",
    )
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        hub = app.state.hub
        before_desks = set(hub.desks)
        before_starts = {slug: desk.station.started for slug, desk in hub.desks.items()}

        # This city appears after startup, so its desk has never been opened.
        make_city(cities, "charlie", "Charlie City")
        add_item(
            cities / "charlie" / "desk.db",
            "Charlie Waiting",
            meeting_id="charlie-1",
            updated_at="2026-12-20T13:00:00-07:00",
        )

        def must_not_load(slug: str):
            raise AssertionError(f"GET opened city desk {slug}")

        monkeypatch.setattr(hub, "load", must_not_load)
        monkeypatch.setattr(hub, "_load_layout", must_not_load)
        page = client.get("/")
        assert page.status_code == 200, page.text
        assert "all 2 cities" in page.text
        assert "2 stories need you." in page.text
        assert "Charlie Waiting" in page.text
        assert "charlie" not in hub.desks
        assert set(hub.desks) == before_desks
        assert {slug: desk.station.started for slug, desk in hub.desks.items()} == before_starts


def shown_hash(app, slug: str, item_id: int) -> str:
    """What the page's hidden field holds: the hash of the text it shows."""
    return app.state.hub.ensure(slug).store.get_item(item_id).content_hash


@pytest.mark.parametrize(
    ("action", "code", "label"),
    [("publish", "published", "Published"), ("hold", "held", "Held"), ("kill", "killed", "Killed")],
)
def test_next_waiting_story_opens_after_each_decision_and_the_last_returns_today(
    tmp_path, monkeypatch, action, code, label
):
    cities = tmp_path / "cities"
    make_city(cities, "alpha", "Alpha City")
    make_city(cities, "bravo", "Bravo Town")
    first_id = add_item(
        cities / "alpha" / "desk.db",
        "Alpha One",
        meeting_id="alpha-1",
        updated_at="2026-12-20T12:00:00-07:00",
    )
    second_id = add_item(
        cities / "bravo" / "desk.db",
        "Bravo Two",
        meeting_id="bravo-1",
        updated_at="2026-12-20T11:00:00-07:00",
    )
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        token = app.state.hub.token
        story = client.get(f"/c/alpha/items/{first_id}")
        assert story.status_code == 200
        assert "Story 1 of 2" in story.text
        assert "Alpha City" in story.text

        response = client.post(
            f"/c/alpha/items/{first_id}/{action}",
            data={"token": token, "next": "next", "hash": shown_hash(app, "alpha", first_id)},
            follow_redirects=False,
        )
        assert response.status_code == 303, response.text
        location = response.headers["location"]
        assert location == (
            f"/c/bravo/items/{second_id}?notice={code}&from_city=alpha&from_item={first_id}"
        )
        next_page = client.get(location)
        assert next_page.status_code == 200, next_page.text
        assert f"{label}: Alpha One." in next_page.text
        assert f'href="/c/alpha/items/{first_id}"' in next_page.text
        assert "Story 1 of 1" in next_page.text
        assert "Bravo Town" in next_page.text

        last = client.post(
            f"/c/bravo/items/{second_id}/{action}",
            data={"token": token, "next": "next", "hash": shown_hash(app, "bravo", second_id)},
            follow_redirects=False,
        )
        assert last.status_code == 303, last.text
        last_location = last.headers["location"]
        assert last_location == (f"/?notice={code}&from_city=bravo&from_item={second_id}")
        today = client.get(last_location)
        assert today.status_code == 200
        assert "Nothing needs you." in today.text
        assert f"{label}: Bravo Two." in today.text
        assert f'href="/c/bravo/items/{second_id}"' in today.text


def test_a_today_row_decision_returns_to_today_with_the_notice(tmp_path, monkeypatch):
    cities = tmp_path / "cities"
    make_city(cities, "alpha", "Alpha City")
    make_city(cities, "bravo", "Bravo Town")
    held_id = add_item(
        cities / "alpha" / "desk.db",
        "Alpha One",
        meeting_id="alpha-1",
        updated_at="2026-12-20T12:00:00-07:00",
    )
    add_item(
        cities / "bravo" / "desk.db",
        "Bravo Two",
        meeting_id="bravo-1",
        updated_at="2026-12-20T11:00:00-07:00",
    )
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        response = client.post(
            f"/c/alpha/items/{held_id}/hold",
            data={"token": app.state.hub.token, "next": "today"},
            follow_redirects=False,
        )
        assert response.status_code == 303
        location = response.headers["location"]
        assert location == f"/?notice=held&from_city=alpha&from_item={held_id}"
        page = client.get(location)
        waiting_list = page.text.split('<ol class="story-list"')[1].split("</ol>")[0]
        assert "Bravo Two" in waiting_list
        assert "Alpha One" not in waiting_list
        assert "Held: Alpha One." in page.text
        assert f'href="/c/alpha/items/{held_id}"' in page.text


def test_a_held_item_stays_on_its_page_after_an_action(tmp_path, monkeypatch):
    cities = tmp_path / "cities"
    make_city(cities, "alpha", "Alpha City")
    make_city(cities, "bravo", "Bravo Town")
    held_id = add_item(
        cities / "alpha" / "desk.db",
        "Alpha Held",
        meeting_id="alpha-held",
        status="held",
        updated_at="2026-12-20T10:00:00-07:00",
    )
    add_item(
        cities / "bravo" / "desk.db",
        "Bravo Waiting",
        meeting_id="bravo-1",
        updated_at="2026-12-20T12:00:00-07:00",
    )
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        response = client.post(
            f"/c/alpha/items/{held_id}/publish",
            data={
                "token": app.state.hub.token,
                "next": "next",
                "hash": app.state.hub.desks["alpha"].store.get_item(held_id).content_hash,
            },
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert response.headers["location"] == (f"/c/alpha/items/{held_id}?notice=published")
        page = client.get(response.headers["location"])
        assert page.status_code == 200
        assert "Published at" in page.text
        assert "Bravo Waiting" not in page.text


def test_next_rejects_unknown_values_before_a_decision(tmp_path, monkeypatch):
    cities = tmp_path / "cities"
    make_city(cities, "alpha", "Alpha City")
    item_id = add_item(
        cities / "alpha" / "desk.db",
        "Alpha One",
        meeting_id="alpha-1",
    )
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        for action in ("publish", "hold", "kill"):
            response = client.post(
                f"/c/alpha/items/{item_id}/{action}",
                data={"token": app.state.hub.token, "next": "https://evil.example/next"},
                follow_redirects=False,
            )
            assert response.status_code == 400
            assert "not allowed" in response.text
            assert app.state.hub.desks["alpha"].store.get_item(item_id).status == "review"


def _add_many(
    db: Path,
    prefix: str,
    count: int,
    *,
    status: str,
    start: datetime,
) -> None:
    with ReviewStore(db) as store:
        for number in range(count):
            item = store.add_item(
                meeting_id=f"{prefix}-{number}",
                title=f"{prefix} {number}",
                meeting_date="2026-12-01",
                body="City Council",
                speakers={"voice 01": "unknown"},
                recap="Recap.",
                script="[S1] Script.",
            )
            if status == "held":
                store.hold(item.id)
            else:
                store.publish(item.id)
    with sqlite3.connect(db) as conn:
        for number in range(count):
            stamp = (start + timedelta(minutes=number)).isoformat()
            conn.execute(
                "UPDATE items SET updated_at = ? WHERE meeting_id = ?",
                (stamp, f"{prefix}-{number}"),
            )


def test_held_and_published_totals_filter_and_paging_show_every_item(tmp_path, monkeypatch):
    cities = tmp_path / "cities"
    make_city(cities, "alpha", "Alpha City")
    make_city(cities, "bravo", "Bravo Town")
    alpha_db = cities / "alpha" / "desk.db"
    bravo_db = cities / "bravo" / "desk.db"
    held_start = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    _add_many(alpha_db, "alpha held", 60, status="held", start=held_start)
    _add_many(bravo_db, "bravo held", 10, status="held", start=held_start + timedelta(days=2))
    pub_start = datetime(2026, 12, 1, 11, 0, tzinfo=UTC)
    _add_many(alpha_db, "alpha pub", 55, status="published", start=pub_start)
    _add_many(bravo_db, "bravo pub", 6, status="published", start=pub_start + timedelta(days=2))

    # The page holds 200; 50 keeps this walk through Show more small.
    monkeypatch.setattr(listing, "PAGE_SIZE", 50)
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        held = client.get("/held")
        assert held.status_code == 200
        assert "70 held across all cities." in held.text
        assert "Showing 50 of 70." in held.text
        assert held.text.count('<li class="story-row') == 50
        assert "bravo held 9" in held.text
        assert "alpha held 0" not in held.text
        assert 'href="/held?show=70"' in held.text
        assert re.findall(r'<span class="side-count">(\d+)</span>', held.text) == [
            "0",
            "70",
            "0",
            "61",
            "2",
        ]
        more = client.get("/held?show=70")
        assert "Showing 70 of 70." in more.text
        assert more.text.count('<li class="story-row') == 70
        assert "alpha held 0" in more.text
        assert ">Show more</a>" not in more.text

        alpha = client.get("/held?city=alpha")
        assert "60 held in Alpha City." in alpha.text
        assert "Showing 50 of 60." in alpha.text
        assert 'href="/held?show=60&amp;city=alpha"' in alpha.text
        assert "bravo held" not in alpha.text
        alpha_more = client.get("/held?show=60&city=alpha")
        assert "Showing 60 of 60." in alpha_more.text
        assert "bravo held" not in alpha_more.text

        published = client.get("/published")
        assert "61 published across all cities." in published.text
        assert "Showing 50 of 61." in published.text
        assert 'href="/published?show=61"' in published.text
        published_more = client.get("/published?show=61")
        assert "Showing 61 of 61." in published_more.text
        assert published_more.text.count('<li class="story-row') == 61


def test_a_corrupt_city_does_not_take_today_down(tmp_path, monkeypatch):
    cities = tmp_path / "cities"
    make_city(cities, "alpha", "Alpha City")
    add_item(
        cities / "alpha" / "desk.db",
        "Alpha Waiting",
        meeting_id="alpha-1",
        updated_at="2026-12-20T12:00:00-07:00",
    )
    make_city(cities, "broken", "Broken City")
    (cities / "broken" / "desk.db").write_bytes(b"this is not a sqlite database")
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        page = client.get("/")
        assert page.status_code == 200
        assert "Alpha Waiting" in page.text
        assert "Broken City" in page.text
        assert "Could not read Broken City." in page.text
        held = client.get("/held")
        assert held.status_code == 200
        assert "Could not read Broken City." in held.text


def test_a_locked_city_does_not_take_today_down(tmp_path, monkeypatch):
    cities = tmp_path / "cities"
    make_city(cities, "alpha", "Alpha City")
    add_item(
        cities / "alpha" / "desk.db",
        "Alpha Waiting",
        meeting_id="alpha-1",
        updated_at="2026-12-20T12:00:00-07:00",
    )
    make_city(cities, "locked", "Locked City")
    locked_db = cities / "locked" / "desk.db"
    add_item(
        locked_db,
        "Locked Waiting",
        meeting_id="locked-1",
        updated_at="2026-12-20T13:00:00-07:00",
    )
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        # Close the hub's own idle connection, then take a real exclusive SQLite lock.
        # A plain BEGIN EXCLUSIVE on a WAL database still lets readers see the last commit.
        app.state.hub.desks["locked"].store.close()
        lock = sqlite3.connect(locked_db, timeout=0.05, isolation_level=None)
        try:
            lock.execute("PRAGMA locking_mode=EXCLUSIVE")
            lock.execute("BEGIN EXCLUSIVE")
            lock.execute("UPDATE items SET note = note WHERE id = 1")
            page = client.get("/")
            assert page.status_code == 200
            assert "Alpha Waiting" in page.text
            assert "Locked City" in page.text
            assert "Could not read Locked City." in page.text
        finally:
            lock.rollback()
            lock.close()


def test_fonts_are_local_public_and_new_hub_pages_need_sign_in(tmp_path, monkeypatch):
    cities = tmp_path / "cities"
    make_city(cities, "alpha", "Alpha City")
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        for path in ("/", "/held", "/published", "/cities", "/settings"):
            reply = client.get(path, follow_redirects=False)
            assert reply.status_code == 303, (path, reply.status_code)
            assert reply.headers["location"] == "/sign-in"

        font = client.get(
            "/static/fonts/bricolage-grotesque-500-normal-latin.woff2",
            follow_redirects=False,
        )
        assert font.status_code == 200
        assert font.headers["content-type"].split(";")[0] == "font/woff2"
        assert "font-src 'self'" in font.headers["content-security-policy"]
        assert "default-src 'none'" in font.headers["content-security-policy"]
        assert client.get("/static/fonts/not-a-real-font.woff2").status_code == 404
        signin = client.get("/sign-in")
        assert 'url("/static/fonts/' in signin.text
        assert "http://" not in signin.text
        assert "https://" not in signin.text


def test_cities_settings_and_city_secondary_links(tmp_path, monkeypatch):
    cities = tmp_path / "cities"
    make_city(cities, "alpha", "Alpha City")
    make_city(cities, "bravo", "Bravo Town")
    add_item(
        cities / "alpha" / "desk.db",
        "Alpha Held",
        meeting_id="cities-held",
        status="held",
        note="wait for the minutes",
    )
    add_item(
        cities / "alpha" / "desk.db",
        "Alpha Published",
        meeting_id="cities-published",
        status="published",
    )
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        cities_page = client.get("/cities")
        assert cities_page.status_code == 200
        assert 'href="/c/alpha/"' in cities_page.text
        assert 'href="/c/bravo/"' in cities_page.text
        assert '<details class="add-city">' in cities_page.text
        assert "Add a city" in cities_page.text
        assert '<h3><a href="/c/alpha/">Alpha City</a></h3>' in cities_page.text
        assert (
            '<span class="count-chip"><strong>0</strong> waiting for review</span>'
            in cities_page.text
        )
        assert (
            '<a class="count-chip has-held" href="/held?city=alpha"><strong>1</strong> held</a>'
            in cities_page.text
        )
        assert (
            '<a class="count-chip" href="/published?city=alpha"><strong>1</strong> published</a>'
            in cities_page.text
        )
        assert ".city-counts a { position: relative; z-index: 1; }" in cities_page.text
        assert (
            '.city-row h3 a::after { content: ""; position: absolute; inset: 0; }'
            in cities_page.text
        )
        filtered_held = client.get("/held?city=alpha")
        assert filtered_held.status_code == 200
        assert "Alpha Held" in filtered_held.text and "Alpha Published" not in filtered_held.text
        filtered_published = client.get("/published?city=alpha")
        assert filtered_published.status_code == 200
        assert (
            "Alpha Published" in filtered_published.text
            and "Alpha Held" not in filtered_published.text
        )

        settings = client.get("/settings")
        assert settings.status_code == 200
        assert "<h1>Settings</h1>" in settings.text
        assert 'href="/setup"' in settings.text
        assert 'href="/setup/computer"' in settings.text
        for link in (
            "settings",
            "voices",
            "city",
            "newsletter",
            "sources",
            "roster",
            "setup/computer",
        ):
            assert f'href="/c/alpha/{link}"' in settings.text
        assert settings.text.count('<nav class="settings-links"') == 2
        assert '<nav class="plain-list"' not in settings.text
        assert ".settings-links { display: flex; flex-wrap: wrap;" in settings.text

        city_settings = client.get("/c/alpha/settings")
        assert city_settings.status_code == 200
        assert "<h2>Models</h2>" in city_settings.text
        assert "<h1>Settings</h1>" not in city_settings.text

        city_page = client.get("/c/alpha/")
        assert city_page.status_code == 200
        for link in (
            "",
            "runs",
            "newsletter",
            "sources",
            "roster",
            "city",
            "settings",
            "voices",
            "setup/computer",
        ):
            href = "/c/alpha/" if link == "" else f"/c/alpha/{link}"
            assert f'href="{href}"' in city_page.text
        assert 'href="/cities" aria-current="page"' in city_page.text


def test_single_city_desk_keeps_the_look_without_dead_hub_links(tmp_path):
    db = tmp_path / "desk.db"
    city = tmp_path / "city"
    city.mkdir()
    store = ReviewStore(db)
    try:
        item = store.add_item(
            meeting_id="single-1",
            title="Single City Story",
            meeting_date="2026-12-01",
            body="City Council",
            speakers={"voice 01": "unknown"},
            recap="Recap.",
            script="[S1] Script.",
            checks_passed=False,
            checks_note="CHECK RESULT: FAIL\nlead news_lead: the biggest news is missing",
        )
        client = signed_in(make_desk_app(store, city_dir=city))
        page = client.get("/")
        assert page.status_code == 200
        assert "Single City Story" in page.text
        assert "Waiting for you" in page.text
        for dead in ('href="/held"', 'href="/published"', 'href="/cities"', 'href="/c/'):
            assert dead not in page.text
        story = client.get(f"/items/{item.id}")
        assert story.status_code == 200
        assert "Why it stopped" in story.text
        assert "The headline or first paragraph" in story.text
        assert "The headline, dek or first paragraph" not in story.text
        assert "The check flagged:" not in story.text
        assert "cited claims" not in story.text
        assert "document brief" not in story.text
        assert "CHECK RESULT" not in story.text.split('<details class="check-details">')[0]
        for dead in ('href="/held"', 'href="/published"', 'href="/cities"', 'href="/c/'):
            assert dead not in story.text
        models = client.get("/settings")
        assert models.status_code == 200
        assert "<h2>Models</h2>" in models.text
    finally:
        store.close()


def test_edit_mode_replaces_story_with_save_cancel_and_keeps_typed_values_on_error(
    tmp_path, monkeypatch
):
    cities = tmp_path / "cities"
    make_city(cities, "alpha", "Alpha City")
    make_city(cities, "bravo", "Bravo Town")
    alpha_db = cities / "alpha" / "desk.db"
    article_id = add_item(
        alpha_db,
        "Council approves budget",
        meeting_id="edit-article",
        article=_article(),
        checks_passed=False,
        checks_note="CHECK RESULT: FAIL\nheadline name: name 'April' is not in the cited claims",
    )
    episode_id = add_item(
        alpha_db,
        "Episode to edit",
        meeting_id="edit-episode",
    )
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        story = client.get(f"/c/alpha/items/{article_id}")
        assert story.status_code == 200
        assert "Council approves budget" in story.text
        assert '<article class="reader-sheet"' in story.text
        assert 'id="edit-text"' not in story.text
        assert f'action="/c/alpha/items/{article_id}/save"' not in story.text
        assert "Edit text" not in story.text
        assert f'href="/c/alpha/items/{article_id}?edit=1#edit-text">Edit</a>' in story.text

        edit = client.get(f"/c/alpha/items/{article_id}?edit=1#edit-text")
        assert edit.status_code == 200
        # Publish while editing would publish the saved text and lose what was typed.
        assert f'action="/c/alpha/items/{article_id}/publish"' in story.text
        assert f'action="/c/alpha/items/{article_id}/publish"' not in edit.text
        assert '<article class="reader-sheet"' not in edit.text
        assert 'id="edit-text"' in edit.text
        assert '<h1 id="edit-title">Edit text</h1>' in edit.text
        main = edit.text.split('<div class="story-main">', 1)[1]
        first_save = main.find(">Save</button>")
        first_cancel = main.find(">Cancel</a>")
        first_field = main.find('name="headline"')
        assert 0 <= first_save < first_field
        assert 0 <= first_cancel < first_field
        assert f'action="/c/alpha/items/{article_id}/save"' in main
        for field in (
            'name="token"',
            'name="headline"',
            'name="dek"',
            'name="s0_heading"',
            'name="s0_p0"',
            "Cites: claim-1",
            "Votes, quotes and topics",
        ):
            assert field in main
        assert f'name="token" value="{app.state.hub.token}"' in main
        assert f'href="/c/alpha/items/{article_id}">Cancel</a>' in main

        ep = client.get(f"/c/alpha/items/{episode_id}?edit=1#edit-text")
        assert ep.status_code == 200
        for field in (
            'name="token"',
            'name="speaker:voice 01"',
            'id="recap-view"',
            'name="script"',
        ):
            assert field in ep.text

        error = client.post(
            f"/c/alpha/items/{article_id}/save",
            data={
                "token": app.state.hub.token,
                "hash": app.state.hub.desks["alpha"].store.get_item(article_id).content_hash,
                "status": app.state.hub.desks["alpha"].store.get_item(article_id).status,
                "headline": "",
                "dek": "Typed dek still here",
                "s0_heading": "Typed heading",
                "s0_p0": "Typed paragraph still here",
            },
        )
        assert error.status_code == 400
        assert "Not done: the article needs a headline" in error.text
        assert 'id="edit-text"' in error.text
        assert '<article class="reader-sheet"' not in error.text
        assert 'value="Typed dek still here"' in error.text
        assert 'value="Typed heading"' in error.text
        assert "Typed paragraph still here</textarea>" in error.text
        saved = app.state.hub.desks["alpha"].store.get_item(article_id)
        assert saved is not None and saved.article is not None
        assert saved.article["headline"] == "Council approves budget"


def test_city_page_only_waits_on_review_items_and_labels_old_stories_and_did_not_run(
    tmp_path, monkeypatch
):
    cities = tmp_path / "cities"
    make_city(cities, "alpha", "Alpha City")
    make_city(cities, "bravo", "Bravo Town")
    alpha_db = cities / "alpha" / "desk.db"
    add_item(
        alpha_db,
        "Alpha Needs Review",
        meeting_id="alpha-review",
        checks_passed=False,
        checks_note="CHECK RESULT: FAIL\nheadline name: name 'X' is not in the cited claims",
    )
    add_item(
        alpha_db,
        "Alpha Manual Hold",
        meeting_id="alpha-manual",
        status="held",
        note="wait for the minutes",
    )
    add_item(
        alpha_db,
        "Alpha Old Story",
        meeting_id="alpha-old",
        status="held",
        note="trimmed 2026-12-01: older than one week",
    )
    add_item(
        alpha_db,
        "Alpha Did Not Run",
        meeting_id="alpha-did-not-run",
        status="held",
        checks_passed=False,
        checks_note="CHECK RESULT: FAIL\nheadline name: name 'April' is not in the cited claims",
        note=("system did not run: headline name: name 'April' is not in the cited claims"),
    )
    add_item(
        cities / "bravo" / "desk.db",
        "Bravo Held",
        meeting_id="bravo-held",
        status="held",
        note="wait for the minutes",
    )
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        alpha_page = client.get("/c/alpha/")
        assert alpha_page.status_code == 200
        waiting = alpha_page.text.split('id="waiting-title"', 1)[1].split(
            '<section class="held-section"', 1
        )[0]
        assert "Waiting for you" in waiting
        assert "1 item needs a decision." in waiting
        assert "Alpha Needs Review" in waiting
        assert ">Read</a>" in waiting
        for not_waiting in ("Alpha Manual Hold", "Alpha Old Story", "Alpha Did Not Run"):
            assert not_waiting not in waiting

        held_section = alpha_page.text.split('<section class="held-section"', 1)[1].split(
            "</section>", 1
        )[0]
        assert held_section.count(">Read</a>") == 3
        assert ">Hold</button>" not in held_section
        held_cards = {
            card.split("</h2>", 1)[0]: unescape(card)
            for card in held_section.split('<li class="story-row')[1:]
        }
        manual_card = next(text for key, text in held_cards.items() if "Alpha Manual Hold" in key)
        old_card = next(text for key, text in held_cards.items() if "Alpha Old Story" in key)
        did_card = next(text for key, text in held_cards.items() if "Alpha Did Not Run" in key)
        assert ">Held</span>" in manual_card
        assert ">Old story</span>" in old_card and ">Held</span>" not in old_card
        assert "Put away on Dec 1 because it was more than a week old. Nothing to do." in old_card
        assert ">Did not run</span>" in did_card
        assert (
            "This story did not run: The headline says 'April', but the story's facts "
            "do not mention that name. Nothing to do."
        ) in did_card
        assert "taken off the site" not in did_card
        for banned in ("cited claims", "The check flagged:", "flagged"):
            assert banned not in did_card
        assert alpha_page.text.count("Old story") >= 2
        assert alpha_page.text.count("Did not run") >= 2

        bravo_page = client.get("/c/bravo/")
        assert bravo_page.status_code == 200
        bravo_waiting = bravo_page.text.split('id="waiting-title"', 1)[1].split(
            '<section class="held-section"', 1
        )[0]
        assert "Waiting for you" in bravo_waiting
        assert "Nothing needs you." in bravo_waiting
        assert ">Read</a>" not in bravo_waiting
        assert "Bravo Held" not in bravo_waiting


def test_held_page_groups_did_not_run_then_held_then_old_stories_with_true_menu_count(
    tmp_path, monkeypatch
):
    cities = tmp_path / "cities"
    make_city(cities, "alpha", "Alpha City")
    make_city(cities, "bravo", "Bravo Town")
    alpha_db = cities / "alpha" / "desk.db"
    add_item(
        alpha_db,
        "Alpha Manual Hold",
        meeting_id="held-manual",
        status="held",
        note="wait for the minutes",
    )
    add_item(
        alpha_db,
        "Alpha Old Story",
        meeting_id="held-old",
        status="held",
        note="trimmed 2026-12-01: older than one week",
    )
    add_item(
        alpha_db,
        "Alpha Did Not Run",
        meeting_id="held-did-not-run",
        status="held",
        checks_passed=False,
        checks_note="CHECK RESULT: FAIL\nheadline name: name 'April' is not in the cited claims",
        note=("system did not run: headline name: name 'April' is not in the cited claims"),
    )
    add_item(
        cities / "bravo" / "desk.db",
        "Bravo Manual Hold",
        meeting_id="held-bravo",
        status="held",
        note="wait for the minutes",
    )
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        page = client.get("/held")
        assert page.status_code == 200
        menu = page.text.split('<nav class="side-nav"', 1)[1].split("</nav>", 1)[0]
        assert 'href="/held" aria-current="page"' in menu
        assert re.search(r'href="/held"[^>]*>.*?side-count">4</span>', menu, re.DOTALL)
        text = unescape(page.text)
        assert "4 held across all cities." in text
        assert "Did not run (1)" in text
        assert "Held (2)" in text
        assert "Old stories (1)" in text
        assert (
            text.index("Did not run (1)") < text.index("Held (2)") < text.index("Old stories (1)")
        )
        rows = [unescape(row) for row in page.text.split('<li class="story-row')[1:]]
        did_row = next(row for row in rows if "Alpha Did Not Run" in row)
        manual_row = next(row for row in rows if "Alpha Manual Hold" in row)
        old_row = next(row for row in rows if "Alpha Old Story" in row)
        assert ">Did not run</span>" in did_row
        assert (
            "This story did not run: The headline says 'April', but the story's facts "
            "do not mention that name. Nothing to do."
        ) in did_row
        assert "taken off the site" not in did_row
        assert ">Held</span>" in manual_row
        assert ">Old story</span>" in old_row and ">Held</span>" not in old_row
        assert "Put away on Dec 1 because it was more than a week old. Nothing to do." in old_row
        for row in (did_row, manual_row, old_row):
            assert ">Read</a>" in row
            assert ">Publish</button>" in row
        assert (
            text.index("Alpha Did Not Run")
            < text.index("Alpha Manual Hold")
            < text.index("Alpha Old Story")
        )


def test_hub_item_pages_hide_city_chrome_and_mark_the_matching_desk_section(tmp_path, monkeypatch):
    cities = tmp_path / "cities"
    make_city(cities, "alpha", "Alpha City")
    make_city(cities, "bravo", "Bravo Town")
    alpha_db = cities / "alpha" / "desk.db"
    waiting_id = add_item(alpha_db, "Alpha Waiting", meeting_id="nav-waiting")
    held_id = add_item(alpha_db, "Alpha Held", meeting_id="nav-held", status="held", note="wait")
    published_id = add_item(
        alpha_db, "Alpha Published", meeting_id="nav-published", status="published"
    )
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        for item_id, expected_href in (
            (waiting_id, "/"),
            (held_id, "/held"),
            (published_id, "/published"),
        ):
            page = client.get(f"/c/alpha/items/{item_id}")
            assert page.status_code == 200
            assert 'class="city-switcher"' not in page.text
            assert 'class="city-nav"' not in page.text
            assert 'aria-label="Cities"' not in page.text
            assert 'aria-label="City pages"' not in page.text
            menu = page.text.split('<nav class="side-nav"', 1)[1].split("</nav>", 1)[0]
            assert f'href="{expected_href}" aria-current="page"' in menu
            assert menu.count('aria-current="page"') == 1

        city_page = client.get("/c/alpha/")
        assert city_page.status_code == 200
        assert 'class="city-switcher"' in city_page.text
        assert 'class="city-nav"' in city_page.text
        assert 'href="/cities" aria-current="page"' in city_page.text


def test_published_list_uses_short_local_time(tmp_path, monkeypatch):
    cities = tmp_path / "cities"
    make_city(cities, "alpha", "Alpha City")
    stamp = datetime(2026, 12, 18, 9, 50).astimezone().isoformat()
    add_item(
        cities / "alpha" / "desk.db",
        "Alpha Published",
        meeting_id="published-date",
        status="published",
        published_at=stamp,
    )
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        published = client.get("/published")
        assert published.status_code == 200
        assert "Published Dec 18, 9:50 AM" in published.text
        assert "Mountain Standard Time" not in published.text
        assert "2026-12-18 09:50" not in published.text

        city_page = client.get("/c/alpha/")
        assert city_page.status_code == 200
        assert "Published Dec 18, 9:50 AM" in city_page.text


def test_every_same_site_link_from_today_answers_on_a_two_city_desk(tmp_path, monkeypatch):
    cities = tmp_path / "cities"
    for slug, name in (("alpha", "Alpha City"), ("bravo", "Bravo Town")):
        make_city(cities, slug, name)
        db = cities / slug / "desk.db"
        for number in range(12):
            add_item(
                db,
                f"{name} Review {number}",
                meeting_id=f"{slug}-review-{number}",
            )
        add_item(
            db,
            f"{name} Held",
            meeting_id=f"{slug}-held",
            status="held",
            note="wait for the minutes",
        )
        add_item(
            db,
            f"{name} Published",
            meeting_id=f"{slug}-published",
            status="published",
        )
    app = hub_app(tmp_path, monkeypatch, cities)
    base = "https://127.0.0.1"
    with anon(app) as client:
        sign_up(client, app)
        queue = deque(["/"])
        seen = {"/"}
        item_paths: dict[str, set[str]] = {}
        capped = 0
        while queue:
            path = queue.popleft()
            response = client.get(path)
            assert response.status_code == 200, (path, response.status_code, response.text[:300])
            assert response.url.path != "/sign-in", path
            assert 'id="signin-title"' not in response.text, path
            parser = _Links()
            parser.feed(response.text)
            for href in parser.hrefs:
                parsed = urlsplit(urljoin(base + path, href))
                if parsed.scheme not in ("http", "https") or parsed.hostname != "127.0.0.1":
                    continue
                cleaned_path = parsed.path or "/"
                target = cleaned_path + (f"?{parsed.query}" if parsed.query else "")
                if target == path:
                    continue
                item_match = re.fullmatch(r"/c/([^/]+)/items/\d+", cleaned_path)
                if item_match:
                    allowed = item_paths.setdefault(item_match.group(1), set())
                    if cleaned_path not in allowed:
                        if len(allowed) >= 10:
                            capped += 1
                            continue
                        allowed.add(cleaned_path)
                if target not in seen:
                    seen.add(target)
                    queue.append(target)

        assert capped >= 4
        assert {slug: len(paths) for slug, paths in item_paths.items()} == {
            "alpha": 10,
            "bravo": 10,
        }
        for required in (
            "/held",
            "/published",
            "/cities",
            "/settings",
            "/held?city=alpha",
            "/published?city=alpha",
            "/c/alpha/",
            "/c/bravo/",
        ):
            assert required in seen, required
        assert any("?edit=1" in path for path in seen)


@pytest.mark.parametrize("action", ["hold", "kill"])
def test_an_old_today_page_does_not_take_a_published_story_down(tmp_path, monkeypatch, action):
    cities = tmp_path / "cities"
    make_city(cities, "alpha", "Alpha City")
    db = cities / "alpha" / "desk.db"
    item_id = add_item(
        db,
        "Alpha Live",
        meeting_id="alpha-1",
        status="published",
        updated_at="2026-12-20T12:00:00-07:00",
    )
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        response = client.post(
            f"/c/alpha/items/{item_id}/{action}",
            data={"token": app.state.hub.token, "next": "today"},
        )
        assert "This story was already decided. Nothing changed." in response.text
    with ReviewStore(db) as store:
        assert store.get_item(item_id).status == "published"


def test_today_does_not_say_all_clear_when_a_city_cannot_be_read(tmp_path, monkeypatch):
    cities = tmp_path / "cities"
    make_city(cities, "alpha", "Alpha City")
    make_city(cities, "broken", "Broken City")
    (cities / "broken" / "desk.db").write_bytes(b"this is not a sqlite database")
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        page = client.get("/")
        assert "Could not check every city." in page.text
        assert "Nothing needs you." not in page.text
