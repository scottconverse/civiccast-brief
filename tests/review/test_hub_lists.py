"""Every decision made on the list: the row buttons, bulk presses, reading in place."""

from __future__ import annotations

import re
import sqlite3
from html import unescape
from pathlib import Path

from test_hub_desk import _article, add_item, anon, hub_app, make_city, sign_up

from civiccast_brief.review.store import ReviewStore

BUTTON = re.compile(r'formaction="/stories/(\w+)"')


def two_cities(tmp_path: Path) -> tuple[Path, Path, Path]:
    cities = tmp_path / "cities"
    make_city(cities, "alpha", "Alpha City")
    make_city(cities, "bravo", "Bravo Town")
    return cities, cities / "alpha" / "desk.db", cities / "bravo" / "desk.db"


def status(db: Path, item_id: int) -> str:
    with ReviewStore(db) as store:
        item = store.get_item(item_id)
    assert item is not None
    return item.status


def row(page: str, slug: str, item_id: int) -> str:
    found = page.split(f'id="row-{slug}-{item_id}"', 1)[1]
    return found.split("</li>", 1)[0] if 'class="row-story"' not in found else found


def buttons(page: str, slug: str, item_id: int) -> list[str]:
    return BUTTON.findall(row(page, slug, item_id))


def with_hash(app, pick: str) -> str:
    """The pick as the page sends it: with the hash of the story's text."""
    slug, _, rest = pick.partition(":")
    if pick.count(":") != 2:
        return pick
    desk = app.state.hub.ensure(slug)
    item = desk.store.get_item(int(rest.split(":")[0])) if desk else None
    return f"{pick}:{item.content_hash[:16] if item else '0' * 16}"


def press(client, app, action: str, picks: list[str], view: str = "today", **where):
    picks = [with_hash(app, pick) for pick in picks]
    return client.post(
        f"/stories/{action}",
        data={"token": app.state.hub.token, "view": view, "pick": picks, **where},
        follow_redirects=False,
    )


def spy_publishes(app, *slugs: str) -> list[str]:
    told: list[str] = []
    for slug in slugs:
        desk = app.state.hub.ensure(slug)
        desk.app.state.desk.on_public_change = lambda slug=slug: told.append(slug)
    return told


def test_each_row_has_the_buttons_for_its_state(tmp_path, monkeypatch):
    cities, alpha, _ = two_cities(tmp_path)
    waiting = add_item(alpha, "Waiting one", meeting_id="w")
    held = add_item(alpha, "Held one", meeting_id="h", status="held")
    published = add_item(alpha, "Published one", meeting_id="p", status="published")
    killed = add_item(alpha, "Killed one", meeting_id="k", status="killed")
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        expected = [
            ("/", waiting, ["publish", "hold", "kill"], ["publish", "hold", "kill"]),
            ("/held", held, ["publish", "kill"], ["publish", "kill"]),
            ("/published", published, ["unpublish", "kill"], ["unpublish", "kill"]),
            ("/killed", killed, [], []),
        ]
        for path, item_id, on_row, on_strip in expected:
            page = client.get(path).text
            assert buttons(page, "alpha", item_id) == on_row, path
            assert ">Read</a>" in row(page, "alpha", item_id), path
            strip = page.split("data-bulk>", 1)
            found = BUTTON.findall(strip[1].split("</form>", 1)[0]) if len(strip) > 1 else []
            assert found == on_strip, path
            assert ('type="checkbox" name="pick"' in page) == bool(on_row), path
            # A tick box belongs to the strip by form=, so no form is nested in another.
            assert not re.search(r"<form(?:(?!</form>).)*<form", page, re.DOTALL), path
        published_page = client.get("/published").text
        assert 'data-confirm-template="Unpublish {n} {stories}?' in published_page
        assert 'data-confirm-template="Kill {n} {stories}?' in published_page
        assert "data-confirm" not in row(published_page, "alpha", published)

        city = client.get("/c/alpha/").text
        assert buttons(city, "alpha", waiting) == ["publish", "hold", "kill"]
        assert buttons(city, "alpha", held) == ["publish", "kill"]
        assert buttons(city, "alpha", published) == ["unpublish", "kill"]
        assert 'href="/c/alpha/?read=alpha%3A' in city


def test_one_row_press_returns_to_the_same_list_at_the_next_row(tmp_path, monkeypatch):
    cities, alpha, _ = two_cities(tmp_path)
    ids = [
        add_item(
            alpha,
            f"Story {n}",
            meeting_id=f"s{n}",
            status="held",
            updated_at=f"2026-12-20T1{9 - n}:00:00-07:00",
        )
        for n in range(3)
    ]
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        reply = press(client, app, "kill", [f"alpha:{ids[1]}:held"], view="held", city="alpha")
        assert reply.status_code == 303, reply.text
        location = reply.headers["location"]
        assert location.startswith("/held?city=alpha&done=")
        assert location.endswith(f"#row-alpha-{ids[2]}")
        assert "Story" not in location and "read=" not in location
        page = client.get(location).text
        assert "Killed: Story 1." in page
        assert 'class="row-story"' not in page
        assert status(alpha, ids[1]) == "killed"
        # The last row has no next one: land on the one before it.
        reply = press(client, app, "kill", [f"alpha:{ids[2]}:held"], view="held")
        assert reply.headers["location"].endswith(f"#row-alpha-{ids[0]}")


def test_bulk_kill_publish_unpublish_and_hold(tmp_path, monkeypatch):
    cities, alpha, bravo = two_cities(tmp_path)
    a = add_item(alpha, "Alpha one", meeting_id="a1")
    b = add_item(bravo, "Bravo one", meeting_id="b1")
    c = add_item(alpha, "Alpha two", meeting_id="a2")
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        told = spy_publishes(app, "alpha", "bravo")

        def go(action: str, was: str, view: str) -> str:
            picks = [f"alpha:{a}:{was}", f"bravo:{b}:{was}", f"alpha:{c}:{was}"]
            reply = press(client, app, action, picks, view=view)
            assert reply.status_code == 303, reply.text
            return client.get(reply.headers["location"]).text

        assert "Held 3 stories." in go("hold", "review", "today")
        assert told == []  # nothing public changed
        assert "Published 3 stories." in go("publish", "held", "held")
        assert told == ["alpha", "bravo"]  # once per city, not once per story
        assert [status(alpha, a), status(bravo, b), status(alpha, c)] == ["published"] * 3
        told.clear()
        assert "Unpublished 3 stories." in go("unpublish", "published", "published")
        assert told == ["alpha", "bravo"]
        told.clear()
        assert "Killed 3 stories." in go("kill", "held", "held")
        assert told == []
        assert [status(alpha, a), status(bravo, b), status(alpha, c)] == ["killed"] * 3
        killed = client.get("/killed").text
        assert "Alpha one" in killed and "Bravo one" in killed


def test_partial_failure_and_stale_rows_are_named_and_the_rest_go_through(tmp_path, monkeypatch):
    cities, alpha, bravo = two_cities(tmp_path)
    good = add_item(alpha, "Good story", meeting_id="good")
    stale = add_item(alpha, "Moved story", meeting_id="stale", status="published")
    broken = add_item(bravo, "Broken story", meeting_id="broken")
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        told = spy_publishes(app, "alpha", "bravo")
        desk = app.state.hub.desks["bravo"].app.state.desk

        def fail(*args, **kwargs):
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(desk, "run_action", fail)
        picks = [
            f"bravo:{broken}:review",
            f"alpha:{stale}:review",
            "nowhere:1:review",
            "alpha:9999:review",
            "not a pick",
            f"alpha:{good}:review",
        ]
        reply = press(client, app, "kill", picks)
        assert reply.status_code == 303, reply.text
        page = unescape(client.get(reply.headers["location"]).text)
        assert "Killed 1 story." in page
        alert = page.split('<div role="alert">', 1)[1].split("</div>", 1)[0]
        assert "Broken story: the desk could not do this." in alert
        assert "Moved story: it changed after this page was shown (it is now published)." in alert
        assert "Story 1 in nowhere: that city is not in this desk." in alert
        assert "Story 9999 in alpha: it is not on the desk." in alert
        assert "One ticked row could not be read." in alert
        assert status(alpha, good) == "killed"
        assert status(alpha, stale) == "published"
        assert status(bravo, broken) == "review"
        assert told == []  # the only change was never public


def test_publish_refuses_text_that_changed_after_the_page_was_shown(tmp_path, monkeypatch):
    cities, alpha, _ = two_cities(tmp_path)
    item = add_item(alpha, "Waiting one", meeting_id="w")
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        shown = re.search(r'name="pick" value="([^"]+)"', client.get("/").text)
        assert shown is not None
        with sqlite3.connect(alpha) as conn:  # a weekly run writes a new text
            conn.execute("UPDATE items SET title = title || ' new', script = script || ' new'")
            conn.execute(
                'UPDATE items SET article = replace(article, \'"dek":"\', \'"dek":"New \')'
            )
        reply = press(client, app, "publish", [shown[1]])
        page = unescape(client.get(reply.headers["location"]).text)
        assert "its text changed after this page was shown" in page
        assert status(alpha, item) == "review"
        again = re.search(r'name="pick" value="([^"]+)"', page)
        assert again is not None and again[1] != shown[1]
        press(client, app, "publish", [again[1]])
        assert status(alpha, item) == "published"


def test_a_press_the_state_does_not_allow_changes_nothing(tmp_path, monkeypatch):
    cities, alpha, _ = two_cities(tmp_path)
    live = add_item(alpha, "Live story", meeting_id="live", status="published")
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        told = spy_publishes(app, "alpha")
        reply = press(client, app, "hold", [f"alpha:{live}:published"], view="published")
        page = unescape(client.get(reply.headers["location"]).text)
        assert "Live story: it is published, so it cannot be held." in page
        assert status(alpha, live) == "published"
        assert told == []


def test_nothing_ticked_says_so(tmp_path, monkeypatch):
    cities, alpha, _ = two_cities(tmp_path)
    item = add_item(alpha, "Waiting one", meeting_id="w")
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        reply = press(client, app, "kill", [])
        assert reply.status_code == 303
        assert "Tick at least one story first." in client.get(reply.headers["location"]).text
        assert status(alpha, item) == "review"


def test_more_ticked_rows_than_a_browser_form_default(tmp_path, monkeypatch):
    cities, alpha, _ = two_cities(tmp_path)
    item = add_item(alpha, "Waiting one", meeting_id="w")
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        picks = [f"alpha:{n}:review" for n in range(10_000, 11_100)] + [f"alpha:{item}:review"]
        assert press(client, app, "kill", picks).status_code == 303
        assert status(alpha, item) == "killed"


def test_stories_route_guards_and_known_values(tmp_path, monkeypatch):
    cities, alpha, _ = two_cities(tmp_path)
    item = add_item(alpha, "Waiting one", meeting_id="w")
    pick = [f"alpha:{item}:review"]
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        unsigned = press(client, app, "kill", pick)
        assert unsigned.status_code == 401
        sign_up(client, app)
        token = app.state.hub.token
        no_token = client.post("/stories/kill", data={"view": "today", "pick": pick})
        assert no_token.status_code == 403
        cross = client.post(
            "/stories/kill",
            data={"token": token, "view": "today", "pick": pick},
            headers={"sec-fetch-site": "cross-site"},
        )
        assert cross.status_code == 403
        assert press(client, app, "redraft", pick).status_code == 404
        for bad in (
            {"view": "https://evil.example"},
            {"view": "city"},
            {"view": "today", "city": "nowhere"},
            {"view": "held", "tab": "other"},
            {"view": "held", "show": "1;x"},
        ):
            where = dict(bad)
            reply = press(client, app, "kill", pick, view=where.pop("view"), **where)
            assert reply.status_code == 400, bad
        assert client.get("/stories/kill").status_code == 405
        assert status(alpha, item) == "review"


def test_read_opens_one_story_in_place_and_a_bad_value_opens_nothing(tmp_path, monkeypatch):
    cities, alpha, _ = two_cities(tmp_path)
    first = add_item(alpha, "Article story", meeting_id="a", article=_article())
    second = add_item(alpha, "Episode story", meeting_id="e")
    held = add_item(alpha, "Held <b>story</b>", meeting_id="h", status="held")
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        page = client.get(f"/?read=alpha:{first}").text
        assert page.count('class="row-story"') == 1
        opened = row(page, "alpha", first)
        assert "The budget passed 6-1." in opened and "The vote was 6-1." in opened
        assert f'href="/#row-alpha-{first}">Close</a>' in opened
        assert f'href="/c/alpha/items/{first}?edit=1#edit-text">Edit</a>' in opened
        assert BUTTON.findall(opened.split("row-open-bar", 1)[1]) == ["publish", "hold", "kill"]
        assert "Recap." not in row(page, "alpha", second)

        # The item page reads from the same partial.
        assert "The budget passed 6-1." in client.get(f"/c/alpha/items/{first}").text
        on_held = client.get(f"/held?city=alpha&read=alpha:{held}").text
        assert "Recap." in on_held
        assert f'href="/held?city=alpha#row-alpha-{held}">Close</a>' in on_held
        assert "Held <b>story</b>" not in on_held
        assert 'class="row-story"' in client.get(f"/c/alpha/?read=alpha:{second}").text

        for bad in ("nothing", "alpha:9999", "bravo:1", f"alpha:{held}", "<script>"):
            reply = client.get("/", params={"read": bad})
            assert reply.status_code == 200, bad
            assert 'class="row-story"' not in reply.text, bad
            assert "<script>" not in reply.text
        # Reading changes nothing.
        assert [status(alpha, n) for n in (first, second, held)] == ["review", "review", "held"]


def test_a_city_page_press_lands_back_on_that_city_page(tmp_path, monkeypatch):
    cities, alpha, _ = two_cities(tmp_path)
    first = add_item(alpha, "First", meeting_id="1")
    second = add_item(alpha, "Second", meeting_id="2")
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        order = [int(n) for n in re.findall(r'id="row-alpha-(\d+)"', client.get("/c/alpha/").text)]
        assert sorted(order) == [first, second]
        reply = press(client, app, "publish", [f"alpha:{order[0]}:review"], "city", city="alpha")
        location = reply.headers["location"]
        assert location.startswith("/c/alpha/?done=")
        assert location.endswith(f"#row-alpha-{order[1]}")
        page = client.get(location).text
        assert "Published: " in page
        assert status(alpha, order[0]) == "published"


def test_held_tabs_keep_the_city_and_a_page_holds_200(tmp_path, monkeypatch):
    cities, alpha, bravo = two_cities(tmp_path)
    add_item(alpha, "Manual", meeting_id="m", status="held", note="wait")
    add_item(
        alpha,
        "Old",
        meeting_id="o",
        status="held",
        note="trimmed 2026-12-01: older than one week",
    )
    add_item(bravo, "Elsewhere", meeting_id="b", status="held", note="wait")
    with ReviewStore(alpha) as store:
        for n in range(205):
            item = store.add_item(
                meeting_id=f"bulk-{n}",
                title=f"Bulk {n}",
                meeting_date="2026-12-01",
                body="City Council",
                speakers={"voice 01": "unknown"},
                recap="Recap.",
                script="[S1] Script.",
            )
            store.hold(item.id, "system did not run: it failed an automated check")
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        page = client.get("/held?city=alpha").text
        for label in ("All (207)", "Did not run (205)", "Held (1)", "Old stories (1)"):
            assert label in page
        assert 'href="/held?tab=old_story&amp;city=alpha"' in page
        assert "Showing 200 of 207." in page
        assert 'href="/held?show=207&amp;city=alpha"' in page

        old = client.get("/held?tab=old_story&city=alpha").text
        assert "Showing 1 of 1." in old and ">Old</a>" in old and "Manual" not in old
        assert 'href="/held?city=bravo&amp;tab=old_story"' in old
        did = client.get("/held?tab=did_not_run").text
        assert "Showing 200 of 205." in did
        assert 'href="/held?show=205&amp;tab=did_not_run"' in did
        assert client.get("/held?tab=nonsense").status_code == 200


def test_story_page_back_button_names_the_list(tmp_path, monkeypatch):
    cities, alpha, _ = two_cities(tmp_path)
    ids = {
        "/|Today": add_item(alpha, "W", meeting_id="w"),
        "/held|Held": add_item(alpha, "H", meeting_id="h", status="held"),
        "/published|Published": add_item(alpha, "P", meeting_id="p", status="published"),
        "/killed|Killed": add_item(alpha, "K", meeting_id="k", status="killed"),
    }
    app = hub_app(tmp_path, monkeypatch, cities)
    with anon(app) as client:
        sign_up(client, app)
        for key, item_id in ids.items():
            href, label = key.split("|")
            page = client.get(f"/c/alpha/items/{item_id}").text
            assert f'<a class="back-button" href="{href}">&larr; {label}</a>' in page
