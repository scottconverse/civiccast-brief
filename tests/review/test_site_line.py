"""A press on a city's desk starts the site update, and the desk says how that went."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from test_hub_desk import _article, add_item, anon, make_city, sign_up
from test_hub_lists import press, row

from civiccast_brief.review import live_tasks, site_settings, web
from civiccast_brief.review.hub import make_hub_app
from civiccast_brief.review.site_settings import SiteSettings
from civiccast_brief.review.store import ReviewStore
from civiccast_brief.station.runner import PUBLISH_DELAY_SECONDS, PUBLISH_RETRIES_MAX, Station

LATER = timedelta(seconds=PUBLISH_DELAY_SECONDS)


class City:
    """One city in the hub with a website, a clock, and a publish command that only notes itself."""

    def __init__(self, tmp_path, monkeypatch, *, website: bool = True) -> None:
        self.tmp_path = tmp_path
        self.now = datetime.now().astimezone()
        self.ran: list[list[str]] = []
        self.code = 0
        self.during = lambda: None
        folder = make_city(tmp_path / "cities", "alpha", "Alpha City")
        self.db = folder / "desk.db"
        if website:
            site_settings.save(
                folder / "site.json",
                SiteSettings(
                    target="folder",
                    base_url="https://alpha.example.org",
                    media_base_url="https://alpha.example.org/media",
                    out=str(tmp_path / "www"),
                    media_out=str(tmp_path / "www-media"),
                ),
            )
        city = self

        class TestStation(Station):
            def __init__(self, *args, **kw):
                super().__init__(*args, **kw, clock=lambda: city.now, runner=city.run)

            def start(self) -> None:  # the test turns the clock by hand
                pass

        monkeypatch.setattr(web, "Station", TestStation)

    def run(self, step, cwd, output) -> int:
        self.ran.append(list(step))
        self.during()
        return self.code

    def open(self) -> None:
        self.app = make_hub_app(self.tmp_path / "hub.db", self.tmp_path / "cities")

    @property
    def desk(self):
        return self.app.state.hub.ensure("alpha")

    def settle(self, state: str, reason: str = "") -> None:
        with ReviewStore(self.db) as store:
            for change in store.open_site_changes():
                store.settle_site_change(change, state, reason)

    def tick(self) -> None:
        self.now += LATER
        self.desk.station.tick()


@pytest.fixture
def city(tmp_path, monkeypatch):
    return City(tmp_path, monkeypatch)


@pytest.fixture
def client(city):
    city.open()
    with anon(city.app) as client:
        sign_up(client, city.app)
        yield client


def act(client, city, item_id: int, action: str, **form) -> str:
    reply = client.post(
        f"/c/alpha/items/{item_id}/{action}", data={"token": city.app.state.hub.token, **form}
    )
    assert reply.status_code == 200, reply.text
    return client.get(f"/c/alpha/items/{item_id}").text


def test_a_kill_starts_the_site_update_and_the_page_says_each_step(client, city):
    item = add_item(city.db, "Council night", meeting_id="m1", status="published")
    page = act(client, city, item, "kill")
    assert "Taking it off the site now." in page
    assert "Off the site." not in page and "stays off the site" not in page
    assert "data-follow>" in page  # it follows the update by itself

    city.during = lambda: city.settle("done")
    city.tick()
    [step] = city.ran
    assert step[3:5] == ["publish", "folder"]  # no meeting is looked for and no model is asked
    page = client.get(f"/c/alpha/items/{item}").text
    assert "Off the site." in page
    assert "data-follow" not in page


def test_a_failed_update_says_not_off_the_site_everywhere_it_matters(client, city):
    item = add_item(city.db, "Council night", meeting_id="m1", status="published")
    act(client, city, item, "kill")
    city.code = 1
    city.during = lambda: city.settle("failed", "Pages deploy failed")
    city.tick()
    line = "NOT off the site: Pages deploy failed"
    assert line in client.get(f"/c/alpha/items/{item}").text
    assert line in row(client.get("/killed").text, "alpha", item)
    assert "It stays off the site" not in client.get("/killed").text
    assert line in client.get("/").text  # Today
    assert line in client.get("/c/alpha/").text  # the city's Problems


@pytest.mark.parametrize("action", ["unpublish", "kill"])
def test_a_press_on_a_list_does_the_same(client, city, action):
    ids = [add_item(city.db, f"S{n}", meeting_id=f"m{n}", status="published") for n in (1, 2)]
    reply = press(client, city.app, action, [f"alpha:{n}:published" for n in ids], "published")
    assert "is updating the site" in client.get(reply.headers["location"]).text
    page = client.get("/held" if action == "unpublish" else "/killed").text
    assert all("Taking it off the site now." in row(page, "alpha", n) for n in ids)
    city.tick()
    assert len(city.ran) == 1  # quick presses join into one run


def test_publish_and_an_edit_go_out_and_say_so(client, city):
    item = add_item(city.db, "Story", meeting_id="m1", article=_article())
    page = act(client, city, item, "publish")
    assert "Putting this version on the site now." in page
    city.during = lambda: city.settle("done")
    city.tick()
    assert "This version is on the site." in client.get(f"/c/alpha/items/{item}").text
    page = act(client, city, item, "save", headline="A new headline", dek="d")
    assert "Putting this version on the site now." in page
    city.during = lambda: city.settle("failed", "it was left out of the site")
    city.tick()
    page = client.get(f"/c/alpha/items/{item}").text
    assert "This version is NOT on the site: it was left out of the site" in page


def test_a_decision_on_a_story_readers_never_saw_starts_nothing(client, city):
    item = add_item(city.db, "Draft", meeting_id="m1")
    page = act(client, city, item, "kill")
    assert "off the site now" not in page and "NOT off" not in page
    city.tick()
    assert city.ran == []


def test_a_press_during_a_run_causes_one_more_run(client, city):
    first = add_item(city.db, "S1", meeting_id="m1", status="published")
    second = add_item(city.db, "S2", meeting_id="m2", status="published")
    act(client, city, first, "kill")

    def press_twice() -> None:
        city.during = lambda: None
        act(client, city, second, "unpublish")
        act(client, city, second, "publish")

    city.during = press_twice
    city.tick()
    city.tick()
    city.tick()
    assert len(city.ran) == 2


def test_a_restarted_desk_tries_an_unfinished_removal_again(client, city):
    item = add_item(city.db, "S1", meeting_id="m1", status="published")
    act(client, city, item, "kill")
    city.code = 1
    for _ in range(PUBLISH_RETRIES_MAX + 1):  # the desk gives up on its own after these
        city.now += timedelta(hours=1)
        city.desk.station.tick()
    # The command never got as far as saying why.
    page = client.get(f"/c/alpha/items/{item}").text
    assert "NOT off the site: the site update did not finish" in page
    ran = len(city.ran)
    city.now += timedelta(hours=5)
    city.desk.station.tick()
    assert len(city.ran) == ran

    city.app.state.hub.stop()
    city.open()
    city.app.state.hub.start()
    city.code = 0
    city.tick()
    assert len(city.ran) == ran + 1


@pytest.mark.parametrize("from_list", [False, True])
def test_pressing_kill_again_retries_a_removal_that_failed(client, city, from_list):
    item = add_item(city.db, "S1", meeting_id="m1", status="published")
    act(client, city, item, "unpublish")
    city.during = lambda: city.settle("failed", "Pages deploy failed")
    city.tick()
    assert "Nothing needs you." not in client.get("/").text
    if from_list:
        press(client, city.app, "kill", [f"alpha:{item}:held"], "held")
    else:
        act(client, city, item, "kill")
    assert "Taking it off the site now." in row(client.get("/killed").text, "alpha", item)
    city.tick()
    assert len(city.ran) == 2


def test_a_city_with_no_website_settings_promises_only_the_weekly_run(tmp_path, monkeypatch):
    city = City(tmp_path, monkeypatch, website=False)
    city.open()
    with anon(city.app) as client:
        sign_up(client, city.app)
        item = add_item(city.db, "S1", meeting_id="m1", status="published")
        assert "next weekly run" in client.get(f"/c/alpha/items/{item}").text
        reply = client.post(f"/c/alpha/items/{item}/kill", data={"token": city.app.state.hub.token})
        assert "comes off with the next weekly run" in reply.text
        assert "Taking it off the site now" not in reply.text


def test_the_failed_check_is_shown_before_a_person_publishes_over_it(client, city):
    failed = {
        "checks_passed": False,
        "checks_note": "CHECK RESULT: FAIL\nheadline name: name 'X' is not in the cited claims",
        "article": _article(),
    }
    waiting = add_item(city.db, "W", meeting_id="w", **failed)
    held = add_item(
        city.db, "H", meeting_id="h", status="held",
        note="system did not run: headline name: name 'X' is not in the cited claims", **failed,
    )  # fmt: skip
    for item in (waiting, held):
        page = client.get(f"/c/alpha/items/{item}").text
        callout = page.split('<section class="why-callout', 1)[1].split("</section>", 1)[0]
        assert "X" in callout and "failed" in callout
        assert ">Publish</button>" in page
    assert "Putting this version on the site now." in act(client, city, held, "publish")


def test_saving_the_website_page_keeps_a_live_city_s_voices(client, city):
    path = city.db.with_name("site.json")
    settings, _ = site_settings.load(path)
    kept = {"audio_engine": "gemini", "audio_fallback_engine": "lfm3"}
    site_settings.save(path, SiteSettings(**{**vars(settings), **kept}))
    form = {key: value for key, value in vars(settings).items() if not key.startswith("audio")}
    reply = client.post(
        "/setup/website",
        data={**form, "token": city.app.state.hub.token, "action": "save"},
        follow_redirects=False,
    )
    assert reply.status_code == 303
    assert site_settings.load(path)[0].audio_engine == "gemini"


@pytest.fixture
def copy_of_live(tmp_path, monkeypatch):
    """A live city's folder on a computer that no longer runs it: the task is disabled."""
    city = City(tmp_path, monkeypatch, website=False)
    folder = city.db.parent
    (folder / "weekly-alpha.ps1").write_text(LIVE_SCRIPT, encoding="utf-8")
    (folder / "city").rename(folder / "alpha")
    (folder / "cities").mkdir()
    (folder / "alpha").rename(folder / "cities" / "alpha")
    with ReviewStore(city.db):
        pass
    city.tasks = {"tasks": []}
    asks = live_tasks.LiveTasks(
        lambda argv: (0, json.dumps(city.tasks), ""), start=lambda work: work()
    )
    monkeypatch.setattr(web, "LIVE_TASKS", asks)
    city.asks = asks
    return city


LIVE_SCRIPT = """
$Bucket = 'civiccast-brief-media'
$Prefix = 'alpha/'
$Project = 'civiccast-brief-alpha'
--base-url https://alpha.example.org --media-base-url https://media.example.org/alpha
"""


def test_a_copy_says_it_does_not_update_the_site_and_keeps_the_press_visible(copy_of_live):
    city = copy_of_live
    city.open()
    with anon(city.app) as client:
        sign_up(client, city.app)
        item = add_item(city.db, "S1", meeting_id="m1", status="published")
        page = client.get(f"/c/alpha/items/{item}").text
        assert "This desk cannot update the site now" in page
        assert "no enabled scheduled task" in page
        page = act(client, city, item, "kill")
        assert "NOT off the site: this computer has no enabled scheduled task" in page
        assert "Taking it off the site now" not in page
        assert "NOT off the site" in client.get("/").text

        action = f"pwsh.exe -File {city.db.with_name('weekly-alpha.ps1')}"
        city.tasks = {"tasks": [{"enabled": True, "action": action}]}
        city.asks.forget()
        assert "Taking it off the site now." in client.get(f"/c/alpha/items/{item}").text


def test_a_press_stays_visible_when_the_script_can_no_longer_be_read(copy_of_live):
    city = copy_of_live
    script = city.db.with_name("weekly-alpha.ps1")
    script.write_text(LIVE_SCRIPT.replace("$Project", "$Projekt"), encoding="utf-8")
    city.open()
    with anon(city.app) as client:
        sign_up(client, city.app)
        item = add_item(city.db, "S1", meeting_id="m1", status="published")
        page = act(client, city, item, "kill")
        assert "NOT off the site: " in page and "weekly-alpha.ps1 cannot be used" in page


def test_an_open_change_stays_visible_after_the_website_is_turned_off(client, city):
    item = add_item(city.db, "S1", meeting_id="m1", status="published")
    act(client, city, item, "kill")
    site_settings.save(city.db.with_name("site.json"), SiteSettings())
    city.desk.station.set_publish([])
    page = client.get(f"/c/alpha/items/{item}").text
    assert "NOT off the site: this desk has no website set up for the city" in page
