"""No meeting is lost: an unfinished one is tried again after its date left the window."""

import json
from dataclasses import replace
from datetime import date, timedelta
from itertools import pairwise
from types import SimpleNamespace as NS

import pytest
from test_weekly_run import (
    COUNCIL,
    COUNCIL_MEETING,
    LAST,
    OLDER_MEETING,
    PZ,
    PZ_MEETING,
    CaptionsNotYetFake,
    Fake,
    MeetingAdvancesClock,
    MovingClock,
    _positional,
    _settings,
)

from civiccast_brief.meeting.capture import LIVE_NOT_STARTED_REASON
from civiccast_brief.sources import Source
from civiccast_brief.weekly import __main__ as cli
from civiccast_brief.weekly import run as weekly
from civiccast_brief.weekly.find import NO_MEDIA, Found, Listers, find_again
from civiccast_brief.weekly.run import STATE_NAME, State, run_week

CHANNEL = "UC" + "a" * 22
PARKS = "Parks Advisory Board"
PARKS_TITLE = "Parks Advisory Board Meeting December 18, 2026"
PARKS_KEY = "youtube:5hmtB5yIB6s"


def _state(settings):
    return json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))


def _write_state(work, meetings, roundups=None):
    work.mkdir(parents=True, exist_ok=True)
    data = {"format": 1, "meetings": meetings, "roundups": roundups or {}}
    (work / STATE_NAME).write_text(json.dumps(data), encoding="utf-8")


def _old_failure(**changes):
    """The entry the code before this fix wrote for Nederland's Dec 18 2026 parks meeting."""
    entry = {
        "title": PARKS_TITLE,
        "week": "2026-12-25",
        "body": PARKS,
        "day": "2026-12-18",
        "done": ["roster", "recap"],
        "status": "failed",
        "error": "script write failed (no script was written)",
    }
    return {**entry, **changes}


def _city(tmp_path):
    city = tmp_path / "city"
    (city / "rosters").mkdir(parents=True)
    (city / "city.json").write_text(json.dumps({"slug": "nederland", "name": "Nederland"}))
    for body in (COUNCIL, PARKS):
        name = body.lower().replace(" ", "-")
        (city / "rosters" / f"{name}.json").write_text(json.dumps({"body": body}))
    (city / "roster.json").write_text(json.dumps({"body": COUNCIL}))
    source = {"kind": "youtube", "channel_id": CHANNEL, "bodies": [COUNCIL, PARKS]}
    (city / "sources.json").write_text(json.dumps({"format": 1, "sources": [source]}))
    return city


def _video(video_id, title, posted):
    return NS(video_id=video_id, title=title, published=posted)


def _run_cli(tmp_path, monkeypatch, feed, last, *extra, fake=None):
    """A real ``weekly run`` over 14 days with a stand-in feed and stand-in steps."""
    fake = fake or Fake()
    monkeypatch.setattr(weekly, "Steps", fake.steps)
    city = tmp_path / "city"
    if not city.exists():
        _city(tmp_path)
    argv = ["run", "--city", str(city), "--work", str(tmp_path / "work")]
    argv += ["--db", str(tmp_path / "desk.db"), "--days", "14", "--last", last, *extra]
    code = cli._run(cli.build_parser().parse_args(argv), Listers(youtube=lambda channel: feed))
    return code, [_positional(a) for step, a in fake.calls if step == "meeting"], fake


def _entry(tmp_path, key=PARKS_KEY):
    return json.loads((tmp_path / "work" / STATE_NAME).read_text(encoding="utf-8"))["meetings"][key]


NEW_COUNCIL = _video("NEWCOUNCIL1", "City Council Meeting December 29, 2026", date(2026, 12, 30))
PARKS_VIDEO = _video("5hmtB5yIB6s", PARKS_TITLE, date(2026, 12, 19))
#: A meeting from before the window the software never tried: it must stay untouched.
OLD_COUNCIL = _video("OLDCOUNCIL1", "City Council Meeting December 15, 2026", date(2026, 12, 16))


def test_a_failure_in_an_old_state_file_runs_again_after_its_date_left_the_window(
    tmp_path, monkeypatch, capsys
):
    _write_state(tmp_path / "work", {PARKS_KEY: _old_failure(done=["roster"])})
    code, ran, _ = _run_cli(
        tmp_path, monkeypatch, [NEW_COUNCIL, PARKS_VIDEO, OLD_COUNCIL], "2027-01-01"
    )
    assert code == 0
    assert ran == ["5hmtB5yIB6s", "NEWCOUNCIL1"]
    assert _entry(tmp_path)["status"] == "done"
    assert f"2026-12-18 {PARKS_TITLE}: done" in capsys.readouterr().out


def test_a_late_meeting_keeps_the_steps_it_had_done(tmp_path, monkeypatch):
    folder = tmp_path / "work" / "2026-12-18-parks-advisory-board-5hmtb5yib6s"
    folder.mkdir(parents=True)
    recap = {"video_id": "5hmtB5yIB6s", "claims": [{"id": "c01", "text": "A fact."}]}
    (folder / "recap.json").write_text(json.dumps(recap), encoding="utf-8")
    _write_state(tmp_path / "work", {PARKS_KEY: _old_failure()})
    code, ran, fake = _run_cli(tmp_path, monkeypatch, [PARKS_VIDEO], "2027-01-01", "--audio")
    assert (code, ran) == (0, [])
    assert fake.names()[0] == ("article", "skill")
    assert _entry(tmp_path)["status"] == "done"


def test_a_video_the_feed_no_longer_lists_is_found_from_the_state(tmp_path, monkeypatch):
    # YouTube's public feed holds a channel's 15 newest videos only.
    _write_state(tmp_path / "work", {PARKS_KEY: _old_failure(done=["roster"])})
    code, ran, fake = _run_cli(tmp_path, monkeypatch, [NEW_COUNCIL], "2027-01-01")
    assert code == 0
    assert ran == ["5hmtB5yIB6s", "NEWCOUNCIL1"]
    argv = next(argv for step, argv in fake.calls if step == "meeting")
    assert argv[argv.index("--meeting-date") + 1] == "December 18, 2026"


def test_a_dateless_video_keeps_the_day_its_first_run_settled(tmp_path, monkeypatch):
    entry = _old_failure(title="Parks Advisory Board Meeting", done=["roster"])
    _write_state(tmp_path / "work", {PARKS_KEY: entry})
    video = _video("5hmtB5yIB6s", "Parks Advisory Board Meeting", date(2026, 12, 19))
    code, ran, _ = _run_cli(tmp_path, monkeypatch, [video], "2027-01-02")
    assert (code, ran) == (0, ["5hmtB5yIB6s"])
    assert _entry(tmp_path)["day"] == "2026-12-18"


def test_a_portal_meeting_is_listed_again_back_to_its_own_day_and_alone():
    # Superior's Dec 15 2026 council meeting, for the Dec 30 run.
    asked = []

    def civicclerk(tenant, first, last):
        asked.append((first, last))
        return [
            NS(
                video_id=str(number),
                title=f"Town Council Meeting 12/{number}/26",
                published=date(2026, 12, number),
                channel_id="Town Council",
                media_url=f"https://media.example.org/{number}.mp4",
                captions_url=None,
            )
            for number in (15, 16)
        ]

    source = Source("civicclerk", ("Town Council",), tenant="superiorco")
    key = "civicclerk:superiorco/civicclerk-superiorco-15"
    owed = {key: _old_failure(day="2026-12-15", body="Town Council")}
    found, problems = find_again([source], owed, date(2026, 12, 30), Listers(civicclerk=civicclerk))
    assert problems == []
    assert [(m.key, m.reason) for m in found] == [(key, "")]
    assert asked == [(date(2026, 12, 15), date(2026, 12, 30))]


def test_a_source_with_no_media_today_does_not_settle_a_failed_meeting(tmp_path):
    settings = _settings(tmp_path)
    run_week(settings, [COUNCIL_MEETING], LAST, Fake(fail={"meeting": 1}).steps())
    report = run_week(settings, [replace(COUNCIL_MEETING, reason=NO_MEDIA)], LAST, Fake().steps())
    assert any(f"not run: {NO_MEDIA}" in line for line in report.lines)
    assert list(weekly.owed_meetings(State(settings.work / STATE_NAME), LAST)) == [
        COUNCIL_MEETING.key
    ]


def test_the_software_gives_up_loudly_and_once_after_three_attempts(tmp_path, monkeypatch, capsys):
    _write_state(tmp_path / "work", {PARKS_KEY: _old_failure(done=["roster"])})
    outcomes = []
    for last in ("2027-01-01", "2027-01-08", "2027-01-15"):
        code, ran, _ = _run_cli(
            tmp_path, monkeypatch, [PARKS_VIDEO], last, fake=Fake(fail={"meeting": 1})
        )
        outcomes.append((code, ran, "GAVE UP" in capsys.readouterr().out))
    assert outcomes == [
        (1, ["5hmtB5yIB6s"], False),
        (1, ["5hmtB5yIB6s"], True),
        (0, [], False),
    ]
    entry = _entry(tmp_path)
    assert (entry["status"], entry["attempts"]) == ("gave up", 3)
    assert entry["error"] == "meeting run failed"


@pytest.mark.parametrize(("last", "runs"), [("2027-01-15", True), ("2027-01-16", False)])
def test_a_meeting_is_tried_for_21_days_after_it_was_first_unfinished(
    tmp_path, monkeypatch, capsys, last, runs
):
    _write_state(tmp_path / "work", {PARKS_KEY: _old_failure(done=["roster"])})
    code, ran, _ = _run_cli(tmp_path, monkeypatch, [PARKS_VIDEO], last)
    out = capsys.readouterr().out
    assert bool(ran) is runs
    assert ("GAVE UP" in out) is not runs
    assert code == (0 if runs else 1)
    if not runs:
        assert "script write failed (no script was written)" in out
        assert "Video: https://www.youtube.com/watch?v=5hmtB5yIB6s" in out


def test_a_live_event_that_never_aired_is_dropped_once_and_is_not_a_failure(
    tmp_path, monkeypatch, capsys
):
    entry = _old_failure(status="not run", error=LIVE_NOT_STARTED_REASON, done=["roster"])
    _write_state(tmp_path / "work", {PARKS_KEY: entry})
    outcomes = []
    for last in ("2027-01-16", "2027-01-23"):
        code, ran, _ = _run_cli(tmp_path, monkeypatch, [PARKS_VIDEO], last)
        out = capsys.readouterr().out
        assert "GAVE UP" not in out
        outcomes.append((code, ran, [line for line in out.splitlines() if "Parks" in line]))
    line = f"2026-12-18 {PARKS_TITLE}: dropped: the live event never aired"
    assert outcomes == [(0, [], [line]), (0, [], [])]


def test_a_run_over_earlier_dates_neither_retries_nor_gives_up_on_a_later_failure(
    tmp_path, monkeypatch, capsys
):
    _write_state(tmp_path / "work", {PARKS_KEY: _old_failure()})
    code, ran, _ = _run_cli(tmp_path, monkeypatch, [PARKS_VIDEO], "2026-11-20")
    assert (code, ran) == (0, [])
    assert "Parks" not in capsys.readouterr().out
    assert _entry(tmp_path)["status"] == "failed"


@pytest.mark.parametrize("extra", [("--limit", "1"), ("--redo", "NEWCOUNCIL1")])
def test_a_run_of_named_meetings_leaves_late_ones_alone(tmp_path, monkeypatch, extra):
    _write_state(tmp_path / "work", {PARKS_KEY: _old_failure()})
    _, ran, _ = _run_cli(tmp_path, monkeypatch, [NEW_COUNCIL, PARKS_VIDEO], "2027-01-01", *extra)
    assert ran == ["NEWCOUNCIL1"]
    assert _entry(tmp_path) == _old_failure()


def test_an_unfinished_meeting_no_source_lists_is_named_until_the_end(tmp_path):
    settings = _settings(tmp_path)
    entry = _old_failure(week="2026-11-05", day="2026-10-28", title="Board Meeting")
    _write_state(settings.work, {"cablecast:tv.example.org/9": entry})
    report = run_week(settings, [], LAST, Fake().steps())
    assert report.failed == 0
    [line] = [line for line in report.lines if "Board Meeting" in line]
    assert "not listed by its source now" in line and "2026-11-26" in line


def test_a_meeting_the_time_budget_cut_off_is_remembered(tmp_path):
    clock = MovingClock(minutes=420)
    settings = _settings(tmp_path)
    run_week(
        settings,
        [COUNCIL_MEETING, OLDER_MEETING],
        LAST,
        MeetingAdvancesClock(clock).steps(),
        time_budget_s=6 * 3600,
        clock=clock,
    )
    entry = _state(settings)["meetings"][OLDER_MEETING.key]
    assert (entry["status"], entry["day"], entry["body"]) == ("waiting", "2026-11-01", COUNCIL)
    assert "attempts" not in entry
    owed = weekly.owed_meetings(State(settings.work / STATE_NAME), LAST + timedelta(days=7))
    assert list(owed) == [OLDER_MEETING.key]


def test_a_run_killed_mid_meeting_leaves_every_meeting_it_owed_in_the_state(tmp_path):
    class Killed(BaseException):
        pass

    class KilledFake(Fake):
        def meeting(self, argv):
            raise Killed

    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))
    with pytest.raises(Killed):
        run_week(settings, [COUNCIL_MEETING, PZ_MEETING], LAST, KilledFake().steps())
    owed = weekly.owed_meetings(State(settings.work / STATE_NAME), LAST)
    assert set(owed) == {COUNCIL_MEETING.key, PZ_MEETING.key}
    assert _state(settings)["meetings"][COUNCIL_MEETING.key]["attempts"] == 1


def test_waiting_for_captions_is_owed_and_is_not_an_attempt(tmp_path):
    settings = _settings(tmp_path)
    run_week(settings, [COUNCIL_MEETING], LAST, CaptionsNotYetFake().steps())
    owed = weekly.owed_meetings(State(settings.work / STATE_NAME), LAST + timedelta(days=21))
    assert list(owed) == [COUNCIL_MEETING.key]
    assert owed[COUNCIL_MEETING.key]["attempts"] == 0


def _late(settings, *, others, last, fake=None):
    fake = fake or Fake()
    return run_week(settings, others, last, fake.steps(), late=[COUNCIL_MEETING]), fake


def _roundup_folders(fake):
    return [
        [a.split("2026-")[1][:5] for f, a in pairwise(argv) if f == "--recap"]
        for step, argv in fake.calls
        if step == "script" and argv[0] == "roundup"
    ]


def test_a_late_meeting_is_in_the_roundup_of_the_week_it_was_done_and_no_other(tmp_path):
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))
    run_week(settings, [COUNCIL_MEETING], LAST, Fake(fail={"meeting": 1}).steps())
    later = LAST + timedelta(days=14)
    pz = Found(PZ, date(2026, 11, 20), "Planning and Zoning Commission", "p", "PZTWO123456")
    _, fake = _late(settings, others=[pz], last=later)
    assert _roundup_folders(fake) == [["11-03", "11-20"]]

    council = Found(COUNCIL, date(2026, 11, 28), "City Council", "p", "COUNCILNEW1")
    fake = Fake()
    report = run_week(settings, [council], later + timedelta(days=7), fake.steps())
    assert "roundup: not made (1 meeting(s) done this week; it needs 2)" in report.lines


def test_a_late_meeting_done_alone_waits_for_the_next_roundup(tmp_path):
    # An in-window meeting done alone is carried to the next run by its window; a late one is not
    # listed again, so the roundup itself has to remember it.
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))
    run_week(settings, [COUNCIL_MEETING], LAST, Fake(fail={"meeting": 1}).steps())
    later = LAST + timedelta(days=14)
    report, _ = _late(settings, others=[], last=later)
    assert "roundup: not made (1 meeting(s) done this week; it needs 2)" in report.lines

    pz = Found(PZ, date(2026, 11, 28), "Planning and Zoning Commission", "p", "PZTWO123456")
    fake = Fake()
    run_week(settings, [pz], later + timedelta(days=7), fake.steps())
    assert _roundup_folders(fake) == [["11-03", "11-28"]]


def test_a_crash_while_saving_leaves_the_last_good_state(tmp_path, monkeypatch):
    state = State(tmp_path / STATE_NAME)
    state.meeting("youtube:a")["status"] = "done"
    state.save()

    def crash(*args):
        raise OSError("power cut")

    monkeypatch.setattr(weekly.os, "replace", crash)
    state.meeting("youtube:b")["status"] = "done"
    with pytest.raises(OSError, match="power cut"):
        state.save()
    assert list(State(tmp_path / STATE_NAME).data["meetings"]) == ["youtube:a"]


def test_a_reader_holding_the_state_file_for_a_moment_does_not_end_the_run(tmp_path, monkeypatch):
    # Windows refuses to replace a file the status page has open.
    real, refusals = weekly.os.replace, iter([PermissionError, PermissionError])

    def replace(source, target):
        for refusal in refusals:
            raise refusal
        real(source, target)

    monkeypatch.setattr(weekly.os, "replace", replace)
    monkeypatch.setattr(weekly.time, "sleep", lambda seconds: None)
    state = State(tmp_path / STATE_NAME)
    state.save()
    assert State(tmp_path / STATE_NAME).data == state.data


@pytest.mark.parametrize("text", ["", '{"format": 1, "meetings": {"youtube:a"', "[]", "{}"])
def test_a_state_file_that_cannot_be_read_stops_the_run_and_is_kept(
    tmp_path, monkeypatch, capsys, text
):
    path = tmp_path / "work" / STATE_NAME
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    with pytest.raises(weekly.StateError):
        State(path)
    code, ran, fake = _run_cli(tmp_path, monkeypatch, [NEW_COUNCIL], "2027-01-01")
    assert (code, ran, fake.calls) == (1, [], [])
    err = capsys.readouterr().err
    assert str(path) in err and "nothing was run" in err
    assert path.read_text(encoding="utf-8") == text
