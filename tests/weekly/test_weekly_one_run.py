"""One run per meeting: the videos of one meeting settle each other, and nothing is lost."""

import json
from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace as NS

import pytest
from test_weekly_lost import CHANNEL, _old_failure, _write_state
from test_weekly_run import (
    COUNCIL,
    COUNCIL_MEETING,
    LAST,
    PZ,
    PZ_MEETING,
    CaptionsNotYetFake,
    Fake,
    _failed_roundup,
    _positional,
    _settings,
    _site,
)

from civiccast_brief.weekly import __main__ as cli
from civiccast_brief.weekly import run as weekly
from civiccast_brief.weekly.find import Found, Listers
from civiccast_brief.weekly.run import STATE_NAME, State, run_week

TOWN = "Town Council"
TITLE = "Town Council Meeting December 15, 2026"
UPLOAD = "youtube:YTUPLOAD001"
PORTAL = "civicclerk:superiorco/civicclerk-superiorco-15"
AGENDA = "civicweb:superior:2026-12-15:Town Council agenda"
YOUTUBE = {"kind": "youtube", "channel_id": CHANNEL, "bodies": [TOWN]}
CLERK = {"kind": "civicclerk", "tenant": "superiorco", "bodies": [TOWN]}
CIVICWEB = {"kind": "civicweb", "tenant": "superior", "bodies": [TOWN]}


def _owed(**changes):
    changes = {"title": TITLE, "week": "2026-12-23", "done": ["roster"], **changes}
    return _old_failure(body=TOWN, day="2026-12-15", **changes)


def _done(**changes):
    done = ["roster", "recap", "script", "episode", "article"]
    return _owed(status="done", error="", done=done, **changes)


def _upload(video_id="YTUPLOAD001", title=TITLE, posted=date(2026, 12, 15)):
    return NS(video_id=video_id, title=title, published=posted)


def _portal(tenant, first, last):
    day = date(2026, 12, 15)
    video = NS(
        video_id="15",
        title="Town Council Meeting",
        published=day,
        channel_id=TOWN,
        media_url="https://media.example.org/15.mp4",
        captions_url=None,
    )
    return [video] if first <= day <= last else []


def _agenda(source, first, last):
    day = date(2026, 12, 15)
    doc = NS(body=TOWN, day=day, title="Town Council agenda", url="u", kind="agenda")
    return [doc] if first <= day <= last and source.kind == "civicweb" else []


def _set_up(folder, sources, name):
    (folder / "rosters").mkdir(parents=True)
    (folder / "city.json").write_text(json.dumps({"slug": name.lower(), "name": name}))
    (folder / "roster.json").write_text(json.dumps({"body": sources[0]["bodies"][0]}))
    (folder / "sources.json").write_text(json.dumps({"format": 1, "sources": sources}))


def _run(
    tmp_path,
    monkeypatch,
    sources,
    meetings,
    feed=(),
    last="2026-12-30",
    extra=(),
    fake=None,
    city="Superior",
):
    """One ``weekly run``. With ``sources`` None it is the next run of the same work folder."""
    name, city = city, tmp_path / "city"
    if sources is not None:
        _set_up(city, sources, name)
        _write_state(tmp_path / "work", meetings)
    fake = fake or Fake()
    monkeypatch.setattr(weekly, "Steps", fake.steps)
    argv = ["run", "--city", str(city), "--work", str(tmp_path / "work")]
    argv += ["--db", str(tmp_path / "desk.db"), "--days", "14", "--last", last, *extra]
    listers = Listers(
        youtube=lambda channel: list(feed),
        civicclerk=_portal,
        documents=_agenda,
        read_documents=lambda docs: ({"format": 1, "documents": []}, []),
        city=name,
    )
    code = cli._run(cli.build_parser().parse_args(argv), listers)
    ran = [_positional(a) for step, a in fake.calls if step == "meeting"]
    state = json.loads((tmp_path / "work" / STATE_NAME).read_text(encoding="utf-8"))
    return code, ran, state["meetings"]


def test_an_owed_portal_meeting_and_its_late_upload_are_one_run(tmp_path, monkeypatch):
    feed = [_upload(posted=date(2026, 12, 18))]  # posted inside the window
    code, ran, state = _run(tmp_path, monkeypatch, [CLERK, YOUTUBE], {PORTAL: _owed()}, feed)
    # The portal's video failed before, so the upload nobody tried goes first.
    assert (code, ran) == (0, ["YTUPLOAD001"])
    assert state[PORTAL]["status"] == "not run"
    assert state[PORTAL]["error"] == "another video of this meeting runs (YTUPLOAD001)"


def test_an_owed_uploads_meeting_runs_from_the_video_nobody_tried(tmp_path, monkeypatch):
    code, ran, state = _run(tmp_path, monkeypatch, [CLERK, YOUTUBE], {UPLOAD: _owed()}, [_upload()])
    assert (code, ran) == (0, ["civicclerk-superiorco-15"])
    assert state[PORTAL]["status"] == "done"
    assert state[UPLOAD]["status"] == "not run"


def test_a_new_upload_of_a_meeting_done_from_another_video_does_not_run(tmp_path, monkeypatch):
    feed = [_upload(posted=date(2026, 12, 18))]
    code, ran, state = _run(tmp_path, monkeypatch, [YOUTUBE], {PORTAL: _done()}, feed)
    assert (code, ran) == (0, [])
    assert state[UPLOAD]["error"] == (
        "another video of this meeting is done (civicclerk-superiorco-15)"
    )


@pytest.mark.parametrize("last", ["2026-12-30", "2027-01-14"])
def test_an_owed_video_is_settled_by_a_done_one_and_not_given_up_on(
    tmp_path, monkeypatch, capsys, last
):
    meetings = {UPLOAD: _owed(), PORTAL: _done()}
    code, ran, state = _run(tmp_path, monkeypatch, [YOUTUBE], meetings, last=last)
    assert (code, ran, state[UPLOAD]["status"]) == (0, [], "not run")
    out = capsys.readouterr().out
    assert "GAVE UP" not in out
    assert f"{TITLE}: not run: another video of this meeting is done" in out


@pytest.mark.parametrize("last", ["2026-12-30", "2027-01-14"])
def test_a_failed_document_brief_is_settled_when_the_meetings_video_is_done(
    tmp_path, monkeypatch, capsys, last
):
    brief = _owed(brief="agenda", title="Town Council agenda", error="article stage failed")
    meetings = {AGENDA: brief, UPLOAD: _done()}
    code, ran, state = _run(
        tmp_path, monkeypatch, [CIVICWEB, YOUTUBE], meetings, last=last, extra=["--document-briefs"]
    )
    assert (code, ran) == (0, [])
    assert (state[AGENDA]["status"], state[AGENDA]["error"]) == (
        "not run",
        "a video of this meeting is done (YTUPLOAD001)",
    )
    assert "GAVE UP" not in capsys.readouterr().out


def test_a_done_brief_does_not_settle_the_meetings_video(tmp_path, monkeypatch):
    # Lyons, Dec 14 2026: the brief went out first and the video failed after it.
    meetings = {AGENDA: _done(brief="agenda", title="Town Council agenda"), UPLOAD: _owed()}
    code, ran, _ = _run(tmp_path, monkeypatch, [YOUTUBE], meetings)
    assert (code, ran) == (0, ["YTUPLOAD001"])


def test_another_event_of_the_body_that_day_does_not_settle_an_owed_one(tmp_path, monkeypatch):
    # Superior, Dec 18 2026: the commission's meeting is done, its fall program is still owed.
    meetings = {
        UPLOAD: _owed(title="Town Council's Annual Fall Program"),
        "youtube:MEETINGDONE": _done(),
    }
    code, ran, _ = _run(tmp_path, monkeypatch, [YOUTUBE], meetings)
    assert (code, ran) == (0, ["YTUPLOAD001"])


def test_a_study_session_and_a_regular_meeting_on_one_day_both_run(tmp_path, monkeypatch):
    feed = [
        _upload("REGULAR0001", "Town Council Regular Session December 28, 2026"),
        _upload("STUDY000001", "Town Council Study Session December 28, 2026"),
    ]
    code, ran, _ = _run(tmp_path, monkeypatch, [YOUTUBE], {}, feed)
    assert (code, sorted(ran)) == (0, ["REGULAR0001", "STUDY000001"])


class BrokenFake(Fake):
    """The council meeting's run ends in an error the software did not foresee."""

    def __init__(self, error):
        super().__init__()
        self.error = error

    def meeting(self, argv):
        if _positional(argv) == COUNCIL_MEETING.video:
            raise self.error
        return super().meeting(argv)


@pytest.mark.parametrize("late", [False, True])
def test_an_unexpected_error_is_one_meetings_failure(tmp_path, capsys, late):
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))
    fake = BrokenFake(FileNotFoundError("recap.json is gone"))
    window = [PZ_MEETING] if late else [COUNCIL_MEETING, PZ_MEETING]
    report = run_week(settings, window, LAST, fake.steps(), late=[COUNCIL_MEETING] if late else [])
    meetings = State(settings.work / STATE_NAME).data["meetings"]
    entry = meetings[COUNCIL_MEETING.key]
    assert (entry["status"], entry["attempts"]) == ("failed", 1)
    assert "FileNotFoundError: recap.json is gone" in entry["error"]
    assert meetings[PZ_MEETING.key]["status"] == "done"
    assert report.failed == 1
    assert any(line.startswith("roundup:") for line in report.lines)
    assert "Traceback (most recent call last)" in capsys.readouterr().err


def test_an_unexpected_error_in_a_document_brief_is_that_meetings_failure(tmp_path, monkeypatch):
    def broken(*args):
        raise KeyError("pages")

    monkeypatch.setattr(weekly, "run_document_brief", broken)
    settings = replace(_settings(tmp_path, rosters=(COUNCIL, PZ)), document_briefs=True)
    brief = Found(COUNCIL, date(2026, 11, 4), "Agenda", "d", documents=dict, reason=weekly.NO_VIDEO)
    report = run_week(settings, [brief, PZ_MEETING], LAST, Fake().steps())
    meetings = State(settings.work / STATE_NAME).data["meetings"]
    assert "KeyError: 'pages'" in meetings[brief.key]["error"]
    assert meetings[PZ_MEETING.key]["status"] == "done"
    assert report.failed == 1


@pytest.mark.parametrize("error", [KeyboardInterrupt(), SystemExit(1), weekly.StateError("x")])
def test_a_stop_and_a_state_error_still_end_the_run(tmp_path, error):
    settings = _settings(tmp_path)
    with pytest.raises(type(error)):
        run_week(settings, [COUNCIL_MEETING], LAST, BrokenFake(error).steps())


@pytest.mark.parametrize(
    ("before", "problem"),
    [
        ({"status": "failed", "error": "meeting run failed"}, "meeting run failed"),
        ({"status": "waiting", "error": weekly.NOT_TRIED_REASON}, weekly.CUT_OFF_REASON),
    ],
)
def test_giving_up_after_killed_runs_names_the_last_problem(tmp_path, before, problem):
    settings = _settings(tmp_path)
    entry = _old_failure(week="2026-10-20", since="2026-10-20", attempts=2, done=[], **before)
    _write_state(settings.work, {COUNCIL_MEETING.key: entry})
    with pytest.raises(KeyboardInterrupt):
        run_week(settings, [COUNCIL_MEETING], LAST, BrokenFake(KeyboardInterrupt()).steps())
    report = run_week(settings, [], LAST, Fake().steps())
    [line] = [line for line in report.lines if "GAVE UP" in line]
    assert f"Last problem: {problem}." in line


def test_giving_up_names_the_video_and_no_command_that_would_not_find_it(tmp_path):
    settings = _settings(tmp_path)
    entry = _old_failure(week="2026-10-01")
    _write_state(settings.work, {"youtube:5hmtB5yIB6s": entry})
    report = run_week(settings, [], LAST, Fake().steps())
    [line] = [line for line in report.lines if "GAVE UP" in line]
    assert "Video: https://www.youtube.com/watch?v=5hmtB5yIB6s" in line
    assert "weekly run" not in line


def test_a_portal_meeting_given_up_on_names_its_own_link(tmp_path):
    settings = _settings(tmp_path)
    meeting = Found(
        COUNCIL,
        date(2026, 11, 3),
        "City Council",
        "civicclerk:x",
        "15",
        media_url="https://media.example.org/15.mp4",
    )
    run_week(settings, [meeting], LAST, Fake(fail={"meeting": 1}).steps())
    report = run_week(settings, [], date(2026, 12, 20), Fake().steps())
    [line] = [line for line in report.lines if "GAVE UP" in line]
    assert "Video: https://media.example.org/15.mp4" in line


def test_a_state_read_that_windows_refuses_for_a_moment_is_tried_again(tmp_path, monkeypatch):
    State(tmp_path / STATE_NAME).save()
    real, refusals = weekly.Path.read_text, iter([PermissionError, PermissionError])

    def read_text(path, *args, **kwargs):
        for refusal in refusals:
            raise refusal
        return real(path, *args, **kwargs)

    monkeypatch.setattr(weekly.Path, "read_text", read_text)
    monkeypatch.setattr(weekly.time, "sleep", lambda seconds: None)
    assert State(tmp_path / STATE_NAME).data["meetings"] == {}


def test_a_save_that_stays_refused_leaves_no_spare_file_and_says_so(tmp_path, monkeypatch):
    path = tmp_path / STATE_NAME
    state = State(path)
    state.save()

    def refuse(*args):
        raise PermissionError("in use")

    monkeypatch.setattr(weekly.os, "replace", refuse)
    monkeypatch.setattr(weekly.time, "sleep", lambda seconds: None)
    with pytest.raises(weekly.StateError, match="could not be saved"):
        state.save()
    # The lock file beside it is empty of state and stays; no half-written copy does.
    assert {file.name for file in tmp_path.iterdir()} == {STATE_NAME, "weekly-state.lock"}


def test_a_state_error_during_the_run_ends_the_command_with_its_message(
    tmp_path, monkeypatch, capsys
):
    def fail(*args, **kwargs):
        raise weekly.StateError("weekly-state.json could not be saved")

    monkeypatch.setattr(cli, "run_week", fail)
    code, ran, _ = _run(tmp_path, monkeypatch, [YOUTUBE], {})
    assert (code, ran) == (1, [])
    assert "error: weekly-state.json could not be saved" in capsys.readouterr().err


def test_a_roundup_leaves_out_a_second_video_of_a_covered_body_and_day(tmp_path):
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))
    covered = {**_done(title="Part A"), "body": COUNCIL, "day": "2026-11-03", "week": "2026-11-03"}
    rounds = {"2026-11-03": {"status": "done", "meetings": ["youtube:PARTAPARTAA"]}}
    _write_state(settings.work, {"youtube:PARTAPARTAA": covered}, rounds)
    report = run_week(settings, [COUNCIL_MEETING, PZ_MEETING], LAST, Fake().steps())
    assert "roundup: not made (1 meeting(s) done this week; it needs 2)" in report.lines


def test_a_redo_killed_midway_keeps_the_done_record(tmp_path):
    settings = _settings(tmp_path)
    run_week(settings, [COUNCIL_MEETING], LAST, Fake().steps())
    before = State(settings.work / STATE_NAME).data["meetings"]
    redo = replace(settings, redo=(COUNCIL_MEETING.video,))
    with pytest.raises(KeyboardInterrupt):
        run_week(redo, [COUNCIL_MEETING], LAST, BrokenFake(KeyboardInterrupt()).steps())
    assert State(settings.work / STATE_NAME).data["meetings"] == before


class BrokenRoundupFake(Fake):
    def script(self, argv):
        if argv[0] == "roundup":
            raise KeyError("claims")
        return super().script(argv)


def _roundup_failure_reaches_the_site(settings, meetings, last, key, capsys):
    fake = BrokenRoundupFake()
    report = run_week(settings, meetings, last, fake.steps())
    entry = State(settings.work / STATE_NAME).data["roundups"][key]
    assert (entry["status"], entry["error"]) == ("failed", "unexpected error: KeyError: 'claims'")
    assert report.failed == 1
    assert ("review", "export") in fake.names()  # the site steps still ran
    assert "Traceback (most recent call last)" in capsys.readouterr().err


def test_an_unexpected_error_in_this_weeks_roundup_is_its_failure(tmp_path, capsys):
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ), site=_site(tmp_path))
    meetings = [COUNCIL_MEETING, PZ_MEETING]
    _roundup_failure_reaches_the_site(settings, meetings, LAST, LAST.isoformat(), capsys)


def test_an_unexpected_error_in_a_retried_roundup_is_its_failure(tmp_path, capsys):
    settings, _, _ = _failed_roundup(tmp_path)
    settings = replace(settings, site=_site(tmp_path))
    _roundup_failure_reaches_the_site(settings, [], date(2026, 11, 17), LAST.isoformat(), capsys)


SPECIAL = "Town Council Special Meeting December 22, 2026"


@pytest.mark.parametrize(
    "saved",
    [
        {"title": SPECIAL},
        {"title": "Town Council Meeting December 22, 2026"},  # renamed since it was done
        {"title": SPECIAL, "day": "2026-12-21"},  # its day was corrected since
    ],
)
def test_the_second_upload_of_a_done_meeting_stays_behind_it(tmp_path, monkeypatch, saved):
    posted = date(2026, 12, 22)
    feed = [_upload("VIDEOAAAAA1", SPECIAL, posted), _upload("VIDEOBBBBB1", SPECIAL, posted)]
    done = {**_done(), "day": "2026-12-22", **saved}
    code, ran, state = _run(tmp_path, monkeypatch, [YOUTUBE], {"youtube:VIDEOAAAAA1": done}, feed)
    assert (code, ran) == (0, [])
    assert "is done (VIDEOAAAAA1)" in state["youtube:VIDEOBBBBB1"]["error"]


def test_an_owed_second_upload_loses_to_a_done_one_renamed_since(tmp_path, monkeypatch):
    # Both are from before the window: the late pass must see the done video too.
    feed = [_upload("VIDEOAAAAA1"), _upload("VIDEOBBBBB1")]
    meetings = {
        "youtube:VIDEOAAAAA1": _done(title="Town Council Budget Workshop December 15, 2026"),
        "youtube:VIDEOBBBBB1": _owed(),
    }
    before = dict(meetings["youtube:VIDEOAAAAA1"])
    code, ran, state = _run(tmp_path, monkeypatch, [YOUTUBE], meetings, feed)
    assert (code, ran) == (0, [])
    assert state["youtube:VIDEOBBBBB1"]["status"] == "not run"
    assert state["youtube:VIDEOAAAAA1"] == before  # not counted as this week's


#: Longmont posts one meeting twice: (body, day, one title, the other title), from its state file.
LONGMONT = [
    (
        "City Council",
        "2026-11-03",
        "City Council Regular Session - 03 November 2026",
        "City Council Regular Session - November 3, 2026",
    ),
    (
        "Historic Preservation Commission",
        "2026-11-05",
        "Historic Preservation Commission - November 5, 2026",
        "Historic Preservation Commission Nov. 5, 2026 Meeting",
    ),
    (
        "Longmont Housing Authority Advisory Board",
        "2026-11-10",
        "Longmont Housing Authority(LHA) Advisory Board of Commissioners Meeting, Nov. 10, 2026",
        "Longmont Housing Authority Board Meeting, Nov. 10, 2026",
    ),
    (
        "Transportation Advisory Board",
        "2026-12-14",
        "Transportation Advisory Board - December 14, 2026",
        "Transportation Advisory Board Meeting Dec. 14, 2026",
    ),
]


@pytest.mark.parametrize("renamed", [False, True])
@pytest.mark.parametrize("pair", LONGMONT, ids=lambda pair: pair[0])
def test_longmonts_second_upload_never_runs(tmp_path, monkeypatch, pair, renamed):
    body, day, first, second = pair
    posted = date.fromisoformat(day)
    entry = {**_done(), "body": body, "day": day, "title": "Old name" if renamed else first}
    feed = [_upload("FIRSTVIDEO1", first, posted), _upload("SECONDVIDE1", second, posted)]
    source = {**YOUTUBE, "bodies": [body]}
    last = (posted + timedelta(days=7)).isoformat()
    _, ran, state = _run(
        tmp_path, monkeypatch, [source], {"youtube:FIRSTVIDEO1": entry}, feed, last, city="Longmont"
    )
    assert ran == []
    assert "is done (FIRSTVIDEO1)" in state["youtube:SECONDVIDE1"]["error"]


class PortalDownFake(Fake):
    """The portal's video never downloads; the channel's upload is fine."""

    def meeting(self, argv):
        if _positional(argv).startswith("civicclerk"):
            self.calls.append(("meeting", list(argv)))
            return 1
        return super().meeting(argv)


@pytest.mark.parametrize("in_feed", [True, False])
def test_a_broken_portal_video_does_not_block_a_good_upload(tmp_path, monkeypatch, in_feed):
    # The upload is from before the second run's window, and may have left the feed by then.
    feed = [_upload()]
    _, first, state = _run(
        tmp_path, monkeypatch, [CLERK, YOUTUBE], {}, feed, "2026-12-23", fake=PortalDownFake()
    )
    assert first == ["civicclerk-superiorco-15"]
    assert state[UPLOAD]["status"] == "not run"
    code, second, state = _run(
        tmp_path, monkeypatch, None, None, feed if in_feed else [], fake=PortalDownFake()
    )
    assert (code, second) == (0, ["YTUPLOAD001"])
    assert (state[UPLOAD]["status"], state[PORTAL]["status"]) == ("done", "not run")


def test_two_broken_videos_of_one_meeting_take_turns_and_are_given_up_on(tmp_path, monkeypatch):
    class Down(Fake):
        def meeting(self, argv):
            self.calls.append(("meeting", list(argv)))
            return 1

    _, ran, state = _run(
        tmp_path, monkeypatch, [CLERK, YOUTUBE], {}, [_upload()], "2026-12-16", fake=Down()
    )
    runs = [ran]
    for week in range(1, 9):
        last = (date(2026, 12, 16) + timedelta(weeks=week)).isoformat()
        _, ran, state = _run(tmp_path, monkeypatch, None, None, [_upload()], last, fake=Down())
        runs.append(ran)
    assert runs[:3] == [["civicclerk-superiorco-15"], ["YTUPLOAD001"], ["civicclerk-superiorco-15"]]
    assert runs[-2:] == [[], []]
    assert "gave up" in {entry["status"] for entry in state.values()}


@pytest.mark.parametrize("ends", ["killed", "failed", "waiting"])
def test_a_redo_that_does_not_end_well_leaves_the_done_run_untouched(tmp_path, ends):
    settings = _settings(tmp_path)
    run_week(settings, [COUNCIL_MEETING], LAST, Fake().steps())
    saved = (settings.work / STATE_NAME).read_bytes()
    [folder] = [path for path in settings.work.iterdir() if path.is_dir()]
    files = {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}
    redo = replace(settings, redo=(COUNCIL_MEETING.video,))
    if ends == "killed":
        with pytest.raises(KeyboardInterrupt):
            run_week(redo, [COUNCIL_MEETING], LAST, BrokenFake(KeyboardInterrupt()).steps())
    else:
        fake = CaptionsNotYetFake() if ends == "waiting" else Fake(fail={"meeting": 1})
        run_week(redo, [COUNCIL_MEETING], LAST, fake.steps())
    assert (settings.work / STATE_NAME).read_bytes() == saved
    assert {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()} == files
