from __future__ import annotations

import json
from datetime import datetime

from desk_signin import signed_in

from civiccast_brief.review import plain, web
from civiccast_brief.review import store as review_store
from civiccast_brief.review.store import ReviewStore
from civiccast_brief.review.web import make_desk_app
from civiccast_brief.station.runner import Schedule, Station


def test_control_room_summarizes_the_latest_city_log(tmp_path, monkeypatch, article):
    def time(at: str) -> str:
        return datetime.fromisoformat(at).astimezone().isoformat()

    city = tmp_path / "city"
    city.mkdir()
    logs = tmp_path / "live" / "logs"
    logs.mkdir(parents=True)
    with ReviewStore(tmp_path / "desk.db") as store:
        monkeypatch.setattr(review_store, "_now", lambda: time("2026-12-02T16:15:02"))
        previous = store.add_item(
            meeting_id="earlier",
            title="Council",
            meeting_date="2026-12-01",
            checks_passed=True,
            auto_publish=True,
        )
        old_held = store.add_item(
            meeting_id="old", title="Historical held item", meeting_date="2026-11-15"
        )
        store.hold(old_held.id)
        monkeypatch.setattr(review_store, "_now", lambda: time("2026-12-03T06:47:32"))
        published = store.add_item(
            meeting_id="new",
            title="Museum",
            meeting_date="2026-11-16",
            checks_passed=True,
            auto_publish=True,
        )
        held = store.add_item(
            meeting_id="roundup",
            title="Weekly roundup",
            meeting_date="2026-12-03",
            kind="article",
            article=article,
            checks_passed=False,
            auto_publish=True,
        )
        (logs / "2026-12-03_0600.log").write_text(
            f"""2026-12-03T06:00:01 weekly run started
staged item {published.id}
staged article item {held.id} (review)
skipped item {old_held.id} (old): status is held; only published items are exported
unchanged live/episodes/old-council.json
2026-12-01 City Council: done in an earlier run
2026-12-02 Council: special session: not run: the portal lists no video for this meeting
2026-12-02 Cancelled meeting: not run: the meeting was cancelled
2026-12-03 Duplicate meeting: not run: another video of this meeting runs (unique)
roundup: failed: roundup article stage failed
2026-12-03T07:24:51 weekly run exit code 1
2026-12-03T07:25:22 deploy exit code 0
""",
            encoding="utf-8",
        )
        (logs / "2026-12-04_0600.log").write_text(
            "2026-12-04T06:00:01 weekly run started\n",
            encoding="utf-8",
        )
        app = make_desk_app(store, city_dir=city)
        client = signed_in(app)
        page = client.get("/")
        assert page.status_code == 200
        block = page.text.split('aria-labelledby="weekly-summary-title">', 1)[1]
        block = block.split("</section>", 1)[0]
        assert "Newly published on the desk (1)" in block
        assert f'href="/items/{published.id}"' in block
        assert f'href="/items/{previous.id}"' not in block
        assert "Held for review (1)" in block and f'href="/items/{held.id}"' in block
        assert "Historical held item" not in block
        assert "Waiting for evidence or audio (1)" in block
        assert "Council: special session" in block
        assert "Needs attention (1)" in block and "roundup article stage failed" in block
        assert "Processed in earlier runs (1)" in block and "2026-12-01 City Council" in block
        assert "Website deployment reported successful." in block


def test_weekly_job_keeps_its_summary_after_test_and_publish_runs(tmp_path):
    city = tmp_path / "city"
    city.mkdir()
    with ReviewStore(tmp_path / "desk.db") as store:

        def fake_run(argv, cwd, output):
            if argv == ["weekly"]:
                output("roundup: failed: script repair failed")
                return 1
            output("roundup: failed: output unrelated to the weekly run")
            return 0

        station = Station(
            store.path,
            [["weekly"]],
            Schedule.parse("thursday", "06:00", "America/Denver"),
            runner=fake_run,
            scheduled=False,
        )
        weekly_id = station.run_once("schedule")
        for _ in range(20):
            station.run_once("test")
        station.run_once("publish")
        app = make_desk_app(store, city_dir=city, station=station)
        page = signed_in(app).get("/runs")
        assert page.status_code == 200
        assert f'href="/runs/{weekly_id}">Run output' in page.text
        assert "script repair failed" in page.text
        assert "output unrelated" not in page.text


def test_an_old_roundup_is_not_in_the_summary_while_roundups_are_off(
    tmp_path, monkeypatch, article
):
    city, work = tmp_path / "city", tmp_path / "runs" / "weekly"
    logs = tmp_path / "live" / "logs"
    for folder in (city, work, logs):
        folder.mkdir(parents=True)
    at = datetime.fromisoformat("2026-12-03T06:47:32").astimezone().isoformat()
    monkeypatch.setattr(review_store, "_now", lambda: at)
    with ReviewStore(tmp_path / "desk.db") as store:
        held = store.add_item(
            meeting_id="roundup December 3, 2026",
            title="The week",
            meeting_date="December 3, 2026",
            kind="article",
            article=article,
            checks_passed=False,
            auto_publish=True,
        )
        (logs / "2026-12-03_0600.log").write_text(
            "2026-12-03T06:00:01 weekly run started\n"
            f"staged article item {held.id} (review)\n"
            "roundup: failed: roundup article stage failed\n"
            "2026-12-03T07:24:51 weekly run exit code 1\n"
            "2026-12-03T07:25:22 deploy exit code 0\n",
            encoding="utf-8",
        )
        client = signed_in(make_desk_app(store, city_dir=city, weekly_work=work))

        def summary() -> str:
            page = client.get("/").text.split('aria-labelledby="weekly-summary-title">', 1)[1]
            return page.split("</section>", 1)[0]

        assert "Needs attention (1)" not in summary()
        assert "roundup article stage failed" not in summary()
        assert "Weekly roundup (article)" not in summary()
        (work / "weekly-state.json").write_text(
            json.dumps({"meetings": {}, "roundups": {}, "roundups_on": True}), encoding="utf-8"
        )
        assert "roundup article stage failed" in summary()
        assert "Weekly roundup (article)" in summary()


def test_the_problems_list_leaves_out_an_old_roundup_while_roundups_are_off(tmp_path, article):
    city, work = tmp_path / "city", tmp_path / "runs" / "weekly"
    for folder in (city, work):
        folder.mkdir(parents=True)
    with ReviewStore(tmp_path / "desk.db") as store:

        def roundup(day: str, *, passed: bool) -> int:
            return store.add_item(
                meeting_id=f"roundup December {day}, 2026",
                title=f"Week {day}",
                meeting_date=f"December {day}, 2026",
                kind="article",
                article={**article, "headline": f"Week {day}"},
                checks_passed=passed,
            ).id

        roundup("2", passed=True)
        roundup("3", passed=False)
        store.hold(roundup("4", passed=False))
        online = roundup("5", passed=True)
        store.publish(online)
        client = signed_in(make_desk_app(store, city_dir=city, weekly_work=work))

        def problems() -> str:
            return client.get("/").text.split("<h3>Problems (", 1)[1].split("</section>", 1)[0]

        assert problems().startswith("0)")
        (work / "weekly-state.json").write_text(
            json.dumps({"meetings": {}, "roundups": {}, "roundups_on": True}), encoding="utf-8"
        )
        assert problems().startswith("3)")
        # A published roundup that did not reach the site is a problem all the same.
        lines = {online: plain.SiteLine("Not on the site: signed out.", "failed")}
        [problem] = web._problems(store.list_items(), None, lines, roundups=False)
        assert problem.why == "Not on the site: signed out."


def test_an_old_podcast_raises_nothing_while_podcasts_are_off(tmp_path, monkeypatch):
    city, work = tmp_path / "city", tmp_path / "runs" / "weekly"
    logs = tmp_path / "live" / "logs"
    for folder in (city, work, logs):
        folder.mkdir(parents=True)
    at = datetime.fromisoformat("2026-12-03T06:47:32").astimezone().isoformat()
    monkeypatch.setattr(review_store, "_now", lambda: at)
    unchecked = (
        "the script could not be checked against the meeting record; it is tried again next run"
    )
    with ReviewStore(tmp_path / "desk.db") as store:
        held = store.add_item(
            meeting_id="abc",
            title="Council podcast",
            meeting_date="December 2, 2026",
            body="City Council",
            checks_passed=False,
            auto_publish=True,
        )

        def log(*extra: str) -> None:
            lines = [
                "2026-12-03T06:00:01 weekly run started",
                f"error: episode {held.id} (abc) needs script repair:",
                "2026-12-02 City Council: failed: episode stage failed",
                f"2026-12-02 Parks Board: failed: {unchecked}",
                *extra,
                "2026-12-03T07:24:51 weekly run exit code 1",
                "2026-12-03T07:25:22 deploy exit code 0",
            ]
            (logs / "2026-12-03_0600.log").write_text("\n".join(lines), encoding="utf-8")

        client = signed_in(make_desk_app(store, city_dir=city, weekly_work=work))

        def page() -> str:
            return client.get("/").text

        log()
        text = page()
        assert "Needs attention (0)" in text and "Held for review (0)" in text
        assert text.split("<h3>Problems (", 1)[1].startswith("0)")
        # A story that failed beside its podcast is told.
        log("2026-12-02 Library Board: failed: script repair failed; article stage failed")
        assert "Needs attention (1)" in page()
        # So are a website that was not built and a meeting that was given up on.
        gave_up = "GAVE UP: 2026-11-01 Parks: not done after 5 attempt(s) since 2026-11-02; "
        log(
            "site: waiting for the desk to finish publishing",
            "site: site build failed",
            f"{gave_up}it will not be tried again. Last problem: article stage failed.",
            f"{gave_up}it will not be tried again. Last problem: episode stage failed.",
        )
        text = page()
        assert "Needs attention (2)" in text
        assert "site build failed" in text and "article stage failed" in text
        log()
        (work / "weekly-state.json").write_text(
            json.dumps({"meetings": {}, "roundups": {}, "audio_on": True}), encoding="utf-8"
        )
        text = page()
        assert "Needs attention (2)" in text and "Held for review (1)" in text
        assert text.split("<h3>Problems (", 1)[1].startswith("1)")
