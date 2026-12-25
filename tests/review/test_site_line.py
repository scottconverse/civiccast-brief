"""A press on a city's desk starts the site update, and the desk says how that went."""

from __future__ import annotations

import html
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
from civiccast_brief.weekly.on_site import key
from civiccast_brief.weekly.run import STATE_NAME, State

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

    def record(self, *items: int, **data) -> None:
        """What the last deploy put online: these items with the text they have now."""
        path = self.db.parent / "runs" / "weekly" / STATE_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        state = State(path, publishing=True)
        with ReviewStore(self.db) as store:
            found = [store.get_item(item) for item in items]
        texts = {key(item.kind, item.meeting_id): item.content_hash for item in found}
        now = datetime.now().astimezone().isoformat()
        state.data.update({"on_site": {"at": now, "items": texts}, **data})
        state.save()

    def settle(self, state: str, reason: str = "") -> None:
        """What the publish command does at its end; "done" means the site follows the desk."""
        if state == "done":
            with ReviewStore(self.db) as store:
                self.record(*(item.id for item in store.list_items("published")))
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
    with ReviewStore(city.db) as store:
        form.setdefault("hash", store.get_item(item_id).content_hash)
        form.setdefault("status", store.get_item(item_id).status)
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
    # It follows the update by itself, at the item's own address: never by sending a press again.
    assert f'data-follow="/c/alpha/items/{item}"' in page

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


# ----- the text a person read is the text that goes out --------------------------------------


def _change_text(city, item: int, words: str) -> None:
    with ReviewStore(city.db) as store:
        article = _article()
        article["headline"] = words
        store.update_content(item, article=article)


def test_publish_refuses_a_text_that_changed_after_the_page_was_opened(client, city):
    item = add_item(city.db, "Story", meeting_id="m1", article=_article())
    page = client.get(f"/c/alpha/items/{item}").text
    read = page.split('name="hash" value="', 1)[1].split('"', 1)[0]
    _change_text(city, item, "Words nobody read")
    form = {"token": city.app.state.hub.token, "hash": read}
    reply = client.post(f"/c/alpha/items/{item}/publish", data=form)
    assert reply.status_code == 409
    assert "The text changed after you opened this page, so nothing was published" in reply.text
    assert "Words nobody read" in reply.text
    assert city.desk.store.get_item(item).status == "review"
    # The page now shows the new text, so its own Publish button publishes that.
    shown = reply.text.split('name="hash" value="', 1)[1].split('"', 1)[0]
    assert client.post(f"/c/alpha/items/{item}/publish", data={**form, "hash": shown}).is_success
    assert city.desk.store.get_item(item).status == "published"


def test_a_page_that_does_not_say_what_it_showed_publishes_nothing(client, city):
    item = add_item(city.db, "Story", meeting_id="m1")
    for action in ("publish", "save"):
        reply = client.post(
            f"/c/alpha/items/{item}/{action}", data={"token": city.app.state.hub.token}
        )
        assert reply.status_code == 400 and "did not say which text" in reply.text
    assert city.desk.store.get_item(item).status == "review"


def test_a_save_from_a_second_tab_loses_neither_text(client, city):
    item = add_item(city.db, "Story", meeting_id="m1", article=_article(), status="published")
    page = client.get(f"/c/alpha/items/{item}?edit=1").text
    read = page.split('name="hash" value="', 1)[1].split('"', 1)[0]
    act(client, city, item, "save", headline="From tab one", dek="d")
    reply = client.post(
        f"/c/alpha/items/{item}/save",
        data={
            "token": city.app.state.hub.token,
            "hash": read,
            "status": "published",
            "headline": "From tab two",
        },
    )
    assert reply.status_code == 409 and "nothing was saved" in reply.text
    assert 'value="From tab one"' in reply.text  # the form has the text the desk holds now
    assert "From tab two" in _own_text(reply.text)
    assert city.desk.store.get_item(item).headline == "From tab one"


def _own_text(page: str) -> str:
    """The read-only box with what a refused Save would have saved."""
    _, found, rest = page.partition('id="typed-text"')
    assert found and "readonly" in rest.split(">", 1)[0]
    return html.unescape(rest.split(">", 1)[1].split("</textarea>", 1)[0])


def _paragraphs(*texts: str) -> dict:
    article = _article()
    article["sections"] = [
        {
            "heading": "",
            "paragraphs": [{"text": t, "cites": [f"c{n}"]} for n, t in enumerate(texts)],
        }
    ]
    return article


def test_a_refused_save_keeps_all_that_was_typed_and_puts_none_of_it_on_other_citations(
    client, city
):
    item = add_item(city.db, "S", meeting_id="m1", article=_paragraphs("One.", "Two.", "Three."))
    with ReviewStore(city.db) as store:
        read = store.get_item(item).content_hash
        store.update_content(item, article=_paragraphs("Another first."))
    reply = client.post(
        f"/c/alpha/items/{item}/save",
        data={
            "token": city.app.state.hub.token,
            "hash": read,
            "status": "review",
            "headline": "Typed headline",
            "dek": "Typed dek",
            "s0_heading": "Typed heading",
            "s0_p0": "Typed one.",
            "s0_p1": "Typed two.",
            "s0_p2": "Typed three, </textarea><b>last</b>.",
        },
    )
    assert reply.status_code == 409
    own = _own_text(reply.text)
    for typed in ("headline", "dek", "heading", "one.", "two.", "three, </textarea><b>last</b>."):
        assert f"Typed {typed}" in own
    form = reply.text.split('id="edit-text"', 1)[1]
    assert "Another first." in form and "Typed" not in form


def test_a_refused_episode_save_keeps_the_script_and_the_names(client, city):
    item = add_item(city.db, "S", meeting_id="m1")
    with ReviewStore(city.db) as store:
        read = store.get_item(item).content_hash
        store.update_content(item, script="[S1] Their script.")
    form = {"token": city.app.state.hub.token, "hash": read, "status": "review"}
    typed = {"script": "[S1] My script.", "speaker:voice 01": "Ann Lee"}
    reply = client.post(f"/c/alpha/items/{item}/save", data={**form, **typed})
    own = _own_text(reply.text)
    assert "[S1] My script." in own and "Ann Lee" in own
    assert "[S1] Their script." in reply.text.split('id="edit-text"', 1)[1]


def test_a_save_that_said_back_to_review_does_not_publish(client, city):
    item = add_item(city.db, "Story", meeting_id="m1", article=_article())
    page = client.get(f"/c/alpha/items/{item}?edit=1").text
    assert "Saving a change sends the item back to review." in page
    assert 'name="status" value="review"' in page
    with ReviewStore(city.db) as store:
        read = store.get_item(item).content_hash
        store.publish(item)  # another tab
    form = {"token": city.app.state.hub.token, "hash": read, "status": "review"}
    typed = {"headline": "Not read by anybody", "dek": "d"}
    reply = client.post(f"/c/alpha/items/{item}/save", data={**form, **typed})
    assert reply.status_code == 409
    assert "This item was in review when you opened this page and is now published" in reply.text
    assert "nothing was saved" in reply.text
    after = city.desk.store.get_item(item)
    assert (after.status, after.content_hash) == ("published", read)
    # The text is the same, so what was typed is still in the form, which now says the truth.
    assert 'value="Not read by anybody"' in reply.text
    assert "Saving a change publishes the change." in reply.text
    assert 'name="status" value="published"' in reply.text


def test_an_error_page_never_follows_the_update(client, city):
    """Reloading it would send the refused press again."""
    item = add_item(city.db, "Story", meeting_id="m1", status="published")
    act(client, city, item, "unpublish")
    reply = client.post(
        f"/c/alpha/items/{item}/unpublish", data={"token": city.app.state.hub.token}
    )
    assert reply.status_code == 400 and "Taking it off the site now." in reply.text
    assert "data-follow" not in reply.text


# ----- the line says what the site holds now --------------------------------------------------


def _line(client, item: int) -> str:
    page = client.get(f"/c/alpha/items/{item}").text
    _, found, rest = page.partition("check-note site-line")
    return rest.split("</p>", 1)[0] if found else ""


def test_a_failure_clears_when_the_weekly_run_put_the_site_right(client, city):
    item = add_item(city.db, "S1", meeting_id="m1", status="published")
    city.record(item)
    act(client, city, item, "kill")
    city.code, city.during = 1, lambda: city.settle("failed", "Pages deploy failed")
    city.tick()
    assert "NOT off the site: Pages deploy failed" in _line(client, item)
    city.record()  # the weekly run deployed a site without it
    assert "Off the site." in _line(client, item)
    assert "NOT off" not in client.get("/").text


def test_on_the_site_is_not_said_when_the_weekly_run_left_it_out(client, city):
    item = add_item(city.db, "S1", meeting_id="m1", status="published")
    act(client, city, item, "publish")
    city.during = lambda: city.settle("done")
    city.tick()
    assert "This version is on the site." in _line(client, item)
    city.record()
    assert _line(client, item) == ""


def test_a_killed_item_that_came_back_says_so_and_kill_takes_it_off_again(client, city):
    item = add_item(city.db, "S1", meeting_id="m1", status="published")
    act(client, city, item, "kill")
    city.during = lambda: city.settle("done")
    city.tick()
    city.record(item)
    assert "NOT off the site: a later update put it back" in _line(client, item)
    act(client, city, item, "kill")
    assert "Taking it off the site now." in _line(client, item)


def test_a_page_that_is_down_with_its_audio_still_up_is_not_off(client, city):
    item = add_item(city.db, "S1", meeting_id="m1", status="published")
    act(client, city, item, "kill")
    city.during = lambda: city.settle("failed", "the page is down, but its audio is still online")
    city.code = 1
    city.tick()
    city.record(names={"m1": ["ep1"]}, media_off=["ep1"])
    assert "its audio is still online" in _line(client, item)
    city.record(media_off=[])
    assert "Off the site." in _line(client, item)


def test_a_press_waits_for_the_run_that_is_going(client, city):
    item = add_item(city.db, "S1", meeting_id="m1", status="published")
    act(client, city, item, "kill")
    seen = []

    def during() -> None:
        seen.append(_line(client, item))  # the update has not begun: something else holds it
        with ReviewStore(city.db) as store:
            store.start_site_changes(store.open_site_changes())
        seen.append(_line(client, item))

    city.during = during
    city.tick()
    assert "Waiting for the current run to finish, then it comes off." in seen[0]
    assert "Taking it off the site now." in seen[1]


def test_a_kill_during_the_update_that_publishes_never_says_off_or_on(client, city):
    """The site does not have the story yet, but the update that is running puts it on."""
    item = add_item(city.db, "S1", meeting_id="m1")
    city.record()
    act(client, city, item, "publish")
    seen = []

    def during() -> None:
        with ReviewStore(city.db) as store:
            store.start_site_changes(store.open_site_changes())
        act(client, city, item, "kill")
        seen.append(client.get(f"/c/alpha/items/{item}").text)
        city.record(item)
        act(client, city, item, "kill")
        seen.append(client.get(f"/c/alpha/items/{item}").text)

    city.during = during
    city.tick()
    for page in seen:
        assert "Waiting for the current run to finish, then it comes off." in page
        assert "Off the site." not in page and "data-follow=" in page


def test_a_retry_that_runs_does_not_repeat_the_old_failure(client, city):
    item = add_item(city.db, "S1", meeting_id="m1", status="published")
    act(client, city, item, "kill")
    city.code, city.during = 1, lambda: city.settle("failed", "Pages deploy failed")
    city.tick()
    with ReviewStore(city.db) as store:
        store.start_site_changes(store.open_site_changes())
        [change] = store.open_site_changes()
    assert (change.state, change.reason) == ("updating", "")


def test_the_reason_is_the_one_that_holds_now(client, city):
    item = add_item(city.db, "S1", meeting_id="m1", status="published")
    act(client, city, item, "kill")
    city.code, city.during = 1, lambda: city.settle("failed", "Pages deploy failed")
    city.tick()
    city.record(names={"m1": ["ep1"]}, media_off=["ep1"])  # a later run took the page down
    line = _line(client, item)
    assert "NOT off the site: the page is down, but its audio is still online." in line
    city.record(item)
    city.settle("failed", "the page is down, but its audio is still online: R2 refused")
    assert "the page is down" not in _line(client, item)


def test_audio_left_behind_is_not_a_story_s_problem(client, city):
    item = add_item(city.db, "S", meeting_id="m1", article=_article(), status="published")
    act(client, city, item, "kill")
    city.code, city.during = 1, lambda: city.settle("failed", "Pages deploy failed")
    city.tick()
    city.record(names={"m1": ["ep1"]}, media_off=["ep1"])
    assert "Off the site." in _line(client, item)


# ----- killed before the desk kept records ----------------------------------------------------


@pytest.mark.parametrize(("website", "when"), [(True, "update"), (False, "weekly run")])
def test_an_item_killed_before_the_upgrade_is_not_called_off_without_proof(
    tmp_path, monkeypatch, website, when
):
    city = City(tmp_path, monkeypatch, website=website)
    old = add_item(city.db, "K", meeting_id="k", status="killed")
    held = add_item(city.db, "U", meeting_id="u", status="held", note="unpublished")
    waiting = add_item(city.db, "H", meeting_id="h", status="held", note="")
    city.open()
    with anon(city.app) as client:
        sign_up(client, city.app)

        def says(text: str) -> None:
            assert text in _line(client, old) and text in _line(client, held)
            assert text in row(client.get("/killed").text, "alpha", old)
            assert text in row(client.get("/held").text, "alpha", held)
            assert "stays off" not in client.get("/killed").text
            assert text not in row(client.get("/held").text, "alpha", waiting)

        says(f"If it is on the site, it comes off with the next {when}.")
        city.record(old, held)
        says(f"Comes off with the next {when}.")
        city.record()
        says("Off the site.")


def test_a_second_kill_takes_off_an_item_killed_before_the_upgrade(client, city):
    item = add_item(city.db, "K", meeting_id="k", status="killed")
    act(client, city, item, "kill")
    assert "Taking it off the site now." in _line(client, item)


# ----- lists ----------------------------------------------------------------------------------


def test_the_lists_say_when_each_city_s_site_follows(client, city):
    """Alpha updates its own site; Beta has none here and waits for its weekly run."""
    beta = make_city(city.tmp_path / "cities", "beta", "Beta City") / "desk.db"
    with ReviewStore(beta):
        pass
    city.app.state.hub.ensure("beta")
    ours = add_item(city.db, "A", meeting_id="a", status="published")
    theirs = add_item(beta, "B", meeting_id="b", status="published")
    page = client.get("/published").text
    confirm = page.split('data-verb="Kill"', 1)[1].split("data-busy", 1)[0]
    assert "In Beta City, if it was on the site, it comes off with the next weekly run." in confirm
    assert "in a minute or so" in confirm
    assert "minute" not in client.get("/published?city=beta").text.split('data-verb="Kill"', 1)[1]
    add_item(beta, "H", meeting_id="h", status="held", note="")
    held = client.get("/held?city=beta").text
    confirm = held.split('data-verb="Publish"', 1)[1].split("data-busy", 1)[0]
    assert "In Beta City, it goes on the site with the next weekly run." in confirm
    assert "minute" not in confirm

    picks = [f"alpha:{ours}:published"]
    with ReviewStore(beta) as store:
        picks.append(f"beta:{theirs}:published:{store.get_item(theirs).content_hash[:16]}")
    reply = press(client, city.app, "unpublish", picks, "published")
    said = client.get(reply.headers["location"]).text.split('class="desk-flash"', 1)[1]
    assert "The desk is updating the site." in said
    assert "In Beta City, it comes off the site with the next weekly run." in said
    held = client.get("/held").text
    assert "Taking it off the site now." in row(held, "alpha", ours)
    assert "comes off with the next weekly run" in row(held, "beta", theirs)
    press(client, city.app, "kill", [picks[1].replace("published", "held")], "held")
    killed = row(client.get("/killed").text, "beta", theirs)
    assert "comes off with the next weekly run" in killed and "stays off" not in killed


def test_the_held_list_shows_the_failed_check_beside_publish(client, city):
    failed = {
        "checks_passed": False,
        "checks_note": "CHECK RESULT: FAIL\nheadline name: name 'X' is not in the cited claims",
        "article": _article(),
    }
    item = add_item(city.db, "H", meeting_id="h", status="held", note="", **failed)
    shown = row(client.get("/held").text, "alpha", item)
    assert "You set it aside" in shown
    assert "Failed an automatic check:" in shown and "X" in shown
    assert "data-failed" in shown  # the question over a bulk Publish counts these


def test_a_killed_item_is_not_told_that_publish_puts_it_on_the_site(client, city):
    item = add_item(city.db, "K", meeting_id="k", status="killed")
    page = client.get(f"/c/alpha/items/{item}").text
    assert "Publish puts it on the site" not in page
    assert "A killed item cannot be published" in page
