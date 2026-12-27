"""The weekly run with stand-in steps: each one writes the files the real one writes."""

import json
import os
import shutil
import subprocess
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from civiccast_brief.meeting.capture import CAPTIONS_NOT_YET_REASON
from civiccast_brief.review.store import ReviewStore
from civiccast_brief.script.writer import load_script, render_txt
from civiccast_brief.sources import MeetingCorrection
from civiccast_brief.weekly.find import NO_VIDEO, Agenda, Found
from civiccast_brief.weekly.run import (
    NO_FACTS_LINE,
    NO_PODCAST_LINE,
    STATE_NAME,
    Settings,
    Site,
    Steps,
    _rebase_media,
    roster_for,
    run_week,
)

COUNCIL = "City Council"
PZ = "Planning and Zoning Commission"
LAST = date(2026, 11, 10)


def _opt(argv, name):
    return argv[argv.index(name) + 1]


def _positional(argv):
    return argv[argv.index("--") + 1]


@pytest.fixture(autouse=True)
def _stand_in_episodes(monkeypatch):
    """The stand-in episode files are too small for the site's own check."""
    monkeypatch.setattr("civiccast_brief.weekly.run.usable_episode", lambda path: True)


class Fake:
    """Stand-in mains. ``fail`` maps a step name to how many times it fails first."""

    def __init__(self, fail=None, claims=1):
        self.calls = []
        self.claims = claims
        self.fail = dict(fail or {})
        self.exported = {}

    def _failing(self, name):
        if self.fail.get(name, 0) > 0:
            self.fail[name] -= 1
            return True
        return False

    def steps(self):
        return Steps(
            meeting=self.meeting,
            script=self.script,
            episode=self.episode,
            article=self.article,
            review=self.review,
            audio=self.audio,
            site=self.site,
        )

    def meeting(self, argv):
        self.calls.append(("meeting", list(argv)))
        if self._failing("meeting"):
            return 1
        out = Path(_opt(argv, "--out"))
        video = _positional(argv)
        claims = [{"id": f"c{n:02d}", "text": "A fact."} for n in range(1, self.claims + 1)]
        recap = {
            "body": "x",
            "meeting_date": "November 3, 2026",
            "video_id": video,
            "claims": claims,
        }
        (out / "recap.json").write_text(json.dumps(recap), encoding="utf-8")
        (out / "transcript.json").write_text(json.dumps({"video_id": video}), encoding="utf-8")
        return 0

    def script(self, argv):
        self.calls.append(("script", list(argv)))
        command = argv[0]
        if command in ("write", "repair"):
            out = Path(_opt(argv, "--out"))
            out.write_text("[S1] hi\n", encoding="utf-8")
            out.with_suffix(".json").write_text(
                '[{"speaker": "S1", "text": "hi", "claim_ids": []}]', encoding="utf-8"
            )
            return 1 if self._failing(command) else 0
        if command == "check":
            Path(_opt(argv, "--report")).write_text("line 3 ERROR outro", encoding="utf-8")
            return 1
        if command == "roundup":
            Path(_opt(argv, "--out")).write_text(
                json.dumps({"meeting_date": "November 3, 2026 and November 5, 2026"}),
                encoding="utf-8",
            )
            return 1 if self._failing("roundup") else 0
        raise AssertionError(argv)

    def episode(self, argv):
        self.calls.append(("episode", list(argv)))
        slug = _opt(argv, "--slug") if "--slug" in argv else None
        if argv[0] == "assemble":
            meeting_id = json.loads((Path(_opt(argv, "--item")) / "item.json").read_text())[
                "meeting_id"
            ]
            name = slug or f"ep-{meeting_id}"
            Path(_opt(argv, "--out")).write_text(json.dumps({"id": name}), encoding="utf-8")
        if argv[0] == "story":
            meeting_id = json.loads((Path(_opt(argv, "--article")) / "item.json").read_text())[
                "meeting_id"
            ]
            name = slug or f"st-{meeting_id}"
            Path(_opt(argv, "--out")).write_text(json.dumps({"id": name}))
        return 1 if self._failing("episode") else 0

    def article(self, argv):
        self.calls.append(("article", list(argv)))
        if argv[0] in ("write", "skill", "from-stories"):
            out = Path(_opt(argv, "--out"))
            if not self._failing("article"):
                out.with_suffix(".json").write_text("{}", encoding="utf-8")
                if argv[0] != "write":
                    # The skill writes the evidence its story rests on beside the meeting.
                    Path(_opt(argv, "--recap")).with_name("story-recap.json").write_text(
                        "{}", encoding="utf-8"
                    )
                return 0
            return 1
        if argv[0] == "stage":
            self._story_on_desk(argv)
        return 0

    def _story_on_desk(self, argv):
        """The real stage puts a meeting's story on the desk, where the podcast looks for it."""
        recap = json.loads(Path(_opt(argv, "--recap")).read_text(encoding="utf-8"))
        with ReviewStore(_opt(argv, "--db")) as store:
            if "video_id" in recap and store.item_for(recap["video_id"], "article") is None:
                store.add_item(
                    kind="article",
                    meeting_id=recap["video_id"],
                    title="t",
                    meeting_date=recap.get("meeting_date", ""),
                    article=STORY,
                    checks_passed=True,
                    auto_publish="--review-only" not in argv,
                )

    def review(self, argv):
        self.calls.append(("review", list(argv)))
        out = Path(_opt(argv, "--out"))
        out.mkdir(parents=True, exist_ok=True)
        (out / "manifest.json").write_text(
            json.dumps({"items": [{"folder": name} for name in self.exported]}), encoding="utf-8"
        )
        for name, meta in self.exported.items():
            (out / name).mkdir(parents=True, exist_ok=True)
            (out / name / "item.json").write_text(json.dumps(meta), encoding="utf-8")
            if "script" in meta:  # the real export writes the desk's script.txt
                (out / name / "script.txt").write_text(meta["script"], encoding="utf-8")
        return 0

    def audio(self, argv):
        self.calls.append(("audio", list(argv)))
        out = Path(_opt(argv, "--out"))
        out.mkdir(parents=True, exist_ok=True)
        for name in ("episode.mp3", "chapters.json", "transcript.vtt"):
            (out / name).write_text(name, encoding="utf-8")
        return 0

    def site(self, argv):
        self.calls.append(("site", list(argv)))
        return 0

    def names(self):
        return [(step, argv[0]) for step, argv in self.calls]


def _city(tmp_path, rosters=(COUNCIL,)):
    city = tmp_path / "city"
    (city / "rosters").mkdir(parents=True)
    (city / "roster.json").write_text(json.dumps({"body": COUNCIL}), encoding="utf-8")
    for body in rosters:
        if body != COUNCIL:
            name = body.lower().replace(" ", "-")
            (city / "rosters" / f"{name}.json").write_text(json.dumps({"body": body}))
    return city


def _settings(tmp_path, site=None, **kw):
    """The settings of a run with ``--roundups`` and ``--audio``, so those steps stay tested."""
    return Settings(
        city=_city(tmp_path, **kw),
        work=tmp_path / "work",
        db=tmp_path / "desk.db",
        site=site,
        roundups=True,
        audio=True,
    )


def _brief_documents():
    """A documents-only meeting's fetch: one agenda page, enough for an agenda brief."""
    return (
        {
            "format": 1,
            "documents": [
                {
                    "kind": "agenda",
                    "url": "https://www.longmontco.gov/agenda.pdf",
                    "sha256": "x",
                    "pages": [{"page": 1, "text": "The agenda lists approval of the minutes."}],
                }
            ],
        },
        ["agenda: 1 pages"],
    )


def test_corrected_partial_run_restarts_its_stages_under_the_same_source_key(tmp_path):
    settings = _settings(tmp_path)
    settings.work.mkdir()
    old_folder = settings.work / "wrong-date"
    old_folder.mkdir()
    old_recap = old_folder / "recap.json"
    old_recap.write_text("previous evidence", encoding="utf-8")
    state_path = settings.work / STATE_NAME
    key = "youtube:8xLtDBxDrUs"
    state_path.write_text(
        json.dumps(
            {
                "meetings": {
                    key: {
                        "folder": str(old_folder),
                        "day": "2026-11-19",
                        "status": "failed",
                        "done": ["documents", "roster", "recap", "script"],
                        "script_json": str(old_folder / "script.json"),
                        "incomplete_recap": "old-inputs",
                    }
                },
                "roundups": {},
            }
        ),
        encoding="utf-8",
    )
    day = date(2026, 11, 18)
    title = "City Council November 18, 2026"
    correction = MeetingCorrection("8xLtDBxDrUs", day, title, "nederlandco", 1958)
    documents = {"documents": [{"url": "https://nederlandco.civicweb.net/document/133238/"}]}
    meeting = Found(
        COUNCIL,
        day,
        title,
        "channel",
        correction.video_id,
        documents=lambda: (documents, []),
        official_record=correction,
    )
    fake = Fake()
    report = run_week(settings, [meeting], day, fake.steps(), limit=1)
    assert report.failed == 0, report.lines
    (args,) = [argv for step, argv in fake.calls if step == "meeting"]
    assert _opt(args, "--meeting-date") == "November 18, 2026"
    assert _opt(args, "--title") == title
    assert Path(_opt(args, "--documents")).is_file()
    assert "--reuse-draft" not in args
    entries = json.loads(state_path.read_text(encoding="utf-8"))["meetings"]
    assert list(entries) == [key]
    assert entries[key]["status"] == "done"
    assert entries[key]["official_record"] == correction.to_json()
    assert old_recap.read_text(encoding="utf-8") == "previous evidence"


def _loveland(tmp_path):
    """Loveland's city folder: a city name, and one roster for the City Council."""
    city = tmp_path / "loveland"
    (city / "rosters").mkdir(parents=True)
    (city / "city.json").write_text(json.dumps({"name": "Loveland"}), encoding="utf-8")
    (city / "roster.json").write_text(json.dumps({"body": COUNCIL}), encoding="utf-8")
    return city


def test_a_council_meeting_type_uses_the_council_roster(tmp_path):
    city = _loveland(tmp_path)
    for body in (
        "LOVELAND CITY COUNCIL SPECIAL MEETING",
        "LOVELAND CITY COUNCIL STUDY SESSION",
        "LOVELAND CITY COUNCIL MEETING",
        "City Council Regular Meeting",
    ):
        assert roster_for(city, body) == city / "roster.json"


def test_another_body_gets_no_roster_from_a_meeting_type(tmp_path):
    city = _loveland(tmp_path)
    assert roster_for(city, "LOVELAND URBAN RENEWAL AUTHORITY BOARD") is None
    assert roster_for(city, "Planning Commission") is None


def test_a_meeting_type_finds_the_bodys_own_roster_file(tmp_path):
    city = _loveland(tmp_path)
    own = city / "rosters" / "planning-commission.json"
    own.write_text(json.dumps({"body": "Planning Commission"}), encoding="utf-8")
    assert roster_for(city, "Planning Commission Study Session") == own


def test_the_plain_body_and_a_city_without_city_json_still_find_their_roster(tmp_path):
    city = _loveland(tmp_path)
    assert roster_for(city, COUNCIL) == city / "roster.json"
    bare = tmp_path / "bare"
    (bare / "rosters").mkdir(parents=True)
    (bare / "roster.json").write_text(json.dumps({"body": COUNCIL}), encoding="utf-8")
    assert roster_for(bare, COUNCIL) == bare / "roster.json"


AGENDA = Agenda("https://longmont.primegov.com/agenda/9", ("1. Call to order",))
COUNCIL_MEETING = Found(
    COUNCIL, date(2026, 11, 3), "City Council Regular Session", "p", "oWZpzjzjwnE", agenda=AGENDA
)
PZ_MEETING = Found(PZ, date(2026, 11, 5), "Planning and Zoning Commission", "p", "PZPZPZPZPZ1")
NEXT_COUNCIL_MEETING = Found(
    COUNCIL, date(2026, 11, 12), "City Council Regular Session", "p", "NEWCOUNCIL1"
)
NEXT_PZ_MEETING = Found(
    PZ, date(2026, 11, 14), "Planning and Zoning Commission", "p", "NEWPZ1234567"
)


def _failed_roundup(tmp_path):
    """A run whose roundup failed its first stage, leaving its saved meeting list and folder."""
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))
    fake = Fake(fail={"roundup": 1})
    report = run_week(settings, [COUNCIL_MEETING, PZ_MEETING], LAST, fake.steps())
    assert report.failed == 1
    path = settings.work / STATE_NAME
    data = json.loads(path.read_text(encoding="utf-8"))
    entry = data["roundups"][LAST.isoformat()]
    assert entry["status"] == "failed"
    assert entry["attempts"] == 1
    assert set(entry["meetings"]) == {COUNCIL_MEETING.key, PZ_MEETING.key}
    return settings, path, entry


def test_review_only_adds_the_flag_to_the_article_stage_call(tmp_path):
    """The desk's Test one meeting runs each stage for review; the weekly job does not. The story
    waits for the editor, so there is no podcast."""
    fake = Fake()
    settings = replace(_settings(tmp_path), review_only=True)
    run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())
    stages = [argv for step, argv in fake.calls if argv[0] == "stage"]
    assert [step for step, argv in fake.calls if argv[0] == "stage"] == ["article"]
    assert all("--review-only" in argv for argv in stages)


def test_without_review_only_the_stage_calls_have_no_such_flag(tmp_path):
    fake = Fake()
    run_week(_settings(tmp_path), [COUNCIL_MEETING], LAST, fake.steps())
    stages = [argv for step, argv in fake.calls if argv[0] == "stage"]
    assert stages and all("--review-only" not in argv for argv in stages)


def test_one_meeting_runs_every_step_in_order_with_its_roster_and_agenda(tmp_path):
    fake = Fake()
    settings = _settings(tmp_path)
    report = run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())

    assert report.failed == 0
    assert fake.names() == [
        ("meeting", "run"),
        ("article", "skill"),
        ("article", "stage"),
        ("script", "write"),
        ("episode", "stage"),
    ]
    run_argv = fake.calls[0][1]
    assert "--transcribe-youtube" not in run_argv
    folder = settings.work / "2026-11-03-city-council-owzpzjzjwne"
    assert _positional(run_argv) == "oWZpzjzjwnE"
    assert _opt(run_argv, "--out") == str(folder)
    assert _opt(run_argv, "--roster") == str(settings.city / "roster.json")
    agenda = Path(_opt(run_argv, "--agenda")).read_text(encoding="utf-8")
    assert agenda.startswith("Source: https://longmont.primegov.com/agenda/9\nRetrieved ")
    assert "AGENDA\n1. Call to order" in agenda
    write, stage = fake.calls[3][1], fake.calls[4][1]
    assert "--city" not in stage
    assert _opt(write, "--story") == _opt(stage, "--story") == str(folder / "article.json")
    assert _opt(write, "--db") == str(settings.db)
    assert _opt(stage, "--script") == str(folder / "script.json")
    assert "roundup: not made (1 meeting(s) done this week; it needs 2)" in report.lines
    state = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    entry = state["meetings"]["youtube:oWZpzjzjwnE"]
    assert entry["status"] == "done"
    assert entry["done"] == ["roster", "recap", "article", "script", "episode"]


def test_a_regular_meeting_script_is_written_with_its_body_roster(tmp_path):
    """The meeting path passes its body, so a bare first name the claims carry can print in
    full. The roundup path has no single body and stays without a roster."""
    fake = Fake()
    settings = _settings(tmp_path)
    report = run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())

    assert report.failed == 0
    write_argv = next(argv for step, argv in fake.calls if step == "script" and argv[0] == "write")
    assert _opt(write_argv, "--roster") == str(settings.city / "roster.json")


def test_a_leading_dash_video_id_is_passed_after_the_option_terminator(tmp_path):
    fake = Fake()
    settings = _settings(tmp_path)
    meeting = Found(
        COUNCIL,
        date(2026, 11, 3),
        "City Council Regular Session",
        "p",
        "-kPuLsOsvhk",
    )

    report = run_week(settings, [meeting], LAST, fake.steps())

    assert report.failed == 0
    run_argv = next(argv for step, argv in fake.calls if step == "meeting")
    assert run_argv[-2:] == ["--", "-kPuLsOsvhk"]


def test_the_meeting_parser_accepts_a_leading_dash_video_id_after_double_dash():
    from civiccast_brief.meeting.cli import build_parser

    args = build_parser().parse_args(["run", "--out", "out", "--", "-abc123def45"])

    assert args.video_id == "-abc123def45"


def test_a_dateless_video_runs_on_the_date_found_for_its_meeting(tmp_path):
    fake = Fake()
    settings = _settings(tmp_path, rosters=("Board of Trustees",))
    meeting = Found(
        "Board of Trustees",
        date(2026, 11, 2),
        "Board of Trustees Budget Workshop",
        "civicplus:www.townoflyons.com",
        "LLLLLLLLLLL",
    )

    report = run_week(settings, [meeting], LAST, fake.steps())

    assert report.failed == 0
    run_argv = fake.calls[0][1]
    assert _opt(run_argv, "--meeting-date") == "November 2, 2026"
    assert Path(_opt(run_argv, "--out")).name == ("2026-11-02-board-of-trustees-lllllllllll")


def test_a_failing_script_is_written_again_with_the_report_then_repaired(tmp_path):
    fake = Fake(fail={"write": 2})
    settings = _settings(tmp_path)
    run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())

    scripts = [argv for step, argv in fake.calls if step == "script"]
    assert [argv[0] for argv in scripts] == ["write", "check", "write", "repair"]
    folder = settings.work / "2026-11-03-city-council-owzpzjzjwne"
    assert _opt(scripts[2], "--feedback") == str(folder / "script-report.txt")
    stage = next(argv for step, argv in fake.calls if step == "episode")
    assert _opt(stage, "--script") == str(folder / "script-final.json")


def test_a_failure_is_recorded_the_next_meeting_still_runs_and_a_rerun_resumes(tmp_path):
    fake = Fake(fail={"meeting": 1})
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))
    report = run_week(settings, [COUNCIL_MEETING, PZ_MEETING], LAST, fake.steps())

    assert report.failed == 1
    assert "2026-11-03 City Council Regular Session: failed: meeting run failed" in report.lines
    assert "2026-11-05 Planning and Zoning Commission: done" in report.lines
    pz_run = [argv for step, argv in fake.calls if step == "meeting"][1]
    assert _opt(pz_run, "--roster").endswith("planning-and-zoning-commission.json")
    assert "--agenda" not in pz_run

    rerun = Fake()
    report = run_week(settings, [COUNCIL_MEETING, PZ_MEETING], LAST, rerun.steps())
    assert report.failed == 0
    assert [_positional(argv) for step, argv in rerun.calls if step == "meeting"] == ["oWZpzjzjwnE"]
    assert "2026-11-05 Planning and Zoning Commission: done in an earlier run" in report.lines


class NotStartedFake(Fake):
    """The first meeting run says the video has not started; the next one runs normally."""

    def __init__(self):
        super().__init__()
        self.not_started = 1

    def meeting(self, argv):
        if self.not_started:
            self.not_started -= 1
            self.calls.append(("meeting", list(argv)))
            return 3
        return super().meeting(argv)


def test_a_live_event_that_has_not_started_is_not_run_and_is_retried_later(tmp_path):
    fake = NotStartedFake()
    settings = _settings(tmp_path)
    report = run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())

    assert report.failed == 0
    assert (
        "2026-11-03 City Council Regular Session: not run: "
        "the video is a live event that has not started yet" in report.lines
    )
    state = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    assert state["meetings"][COUNCIL_MEETING.key]["status"] == "not run"
    # Nothing after the meeting ran.
    assert fake.names() == [("meeting", "run")]

    # The next week picks the video up again now that it has aired.
    again = Fake()
    report = run_week(settings, [COUNCIL_MEETING], LAST, again.steps())
    assert report.failed == 0
    assert "2026-11-03 City Council Regular Session: done" in report.lines
    assert [step for step, _ in again.calls if step == "meeting"] == ["meeting"]


class CaptionsNotYetFake(Fake):
    """The first meeting run says YouTube has not posted the captions yet."""

    def __init__(self):
        super().__init__()
        self.not_yet = 1

    def meeting(self, argv):
        if self.not_yet:
            self.not_yet -= 1
            self.calls.append(("meeting", list(argv)))
            return 4
        return super().meeting(argv)


def test_captions_not_posted_yet_leaves_the_meeting_waiting(tmp_path):
    fake = CaptionsNotYetFake()
    settings = _settings(tmp_path)
    report = run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())

    assert report.failed == 0
    assert f"2026-11-03 City Council Regular Session: {CAPTIONS_NOT_YET_REASON}" in report.lines
    state = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    assert state["meetings"][COUNCIL_MEETING.key]["status"] == "waiting"
    assert state["meetings"][COUNCIL_MEETING.key]["error"] == CAPTIONS_NOT_YET_REASON
    # Nothing after the meeting ran.
    assert fake.names() == [("meeting", "run")]


@pytest.mark.parametrize("prior_status", ["waiting", "failed"])
def test_explicit_caption_recovery_resumes_the_existing_youtube_run(tmp_path, prior_status):
    video = COUNCIL_MEETING.video
    settings = _settings(tmp_path)
    prior = CaptionsNotYetFake() if prior_status == "waiting" else Fake(fail={"meeting": 1})
    run_week(settings, [COUNCIL_MEETING], LAST, prior.steps())
    path = settings.work / STATE_NAME
    original = json.loads(path.read_text(encoding="utf-8"))["meetings"][COUNCIL_MEETING.key]
    assert original["status"] == prior_status and original["done"] == ["roster"]

    recovery = replace(settings, transcribe_youtube=video)
    fake = Fake()
    assert run_week(recovery, [COUNCIL_MEETING], LAST, fake.steps(), limit=1).failed == 0
    argv = fake.calls[0][1]
    assert "--transcribe-youtube" in argv and _positional(argv) == video
    meetings = json.loads(path.read_text(encoding="utf-8"))["meetings"]
    assert list(meetings) == [COUNCIL_MEETING.key]
    entry = meetings[COUNCIL_MEETING.key]
    assert entry["folder"] == original["folder"] == _opt(argv, "--out")
    assert entry["status"] == "done"
    completed = Fake()
    assert run_week(recovery, [COUNCIL_MEETING], LAST, completed.steps(), limit=1).failed == 0
    assert not completed.calls


def test_only_an_incomplete_recap_with_unchanged_inputs_resumes_its_draft(tmp_path):
    from civiccast_brief.meeting.cli import INCOMPLETE_RECAP_EXIT

    class IncompleteRecap(Fake):
        def meeting(self, argv):
            self.calls.append(("meeting", list(argv)))
            return INCOMPLETE_RECAP_EXIT

    settings = _settings(tmp_path)
    first = IncompleteRecap()
    report = run_week(settings, [COUNCIL_MEETING], LAST, first.steps())
    assert report.failed == 1
    assert "--reuse-draft" not in first.calls[0][1]

    second = IncompleteRecap()
    report = run_week(settings, [COUNCIL_MEETING], LAST, second.steps())
    assert report.failed == 1
    assert "--reuse-draft" in second.calls[0][1]

    roster = roster_for(settings.city, COUNCIL)
    roster.write_text(roster.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    changed = IncompleteRecap()
    report = run_week(settings, [COUNCIL_MEETING], LAST, changed.steps())
    assert report.failed == 1
    assert "--reuse-draft" not in changed.calls[0][1]


def test_a_failed_story_does_not_redo_the_steps_before_it(tmp_path):
    settings = _settings(tmp_path)
    fake = Fake(fail={"article": 1})
    report = run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())
    assert report.failed == 1
    assert "failed: article skill failed (no story was written)" in report.lines[0]

    rerun = Fake()
    run_week(settings, [COUNCIL_MEETING], LAST, rerun.steps())
    story = [("article", "skill"), ("article", "stage")]
    assert not {n for n in fake.names() if n[0] in ("script", "episode")}  # no story, no script
    assert rerun.names() == [*story, ("script", "write"), ("episode", "stage")]


def test_meetings_that_cannot_run_are_listed_and_run_nothing(tmp_path):
    fake = Fake()
    settings = _settings(tmp_path)  # no roster for the commission
    cancelled = Found(
        COUNCIL, date(2026, 11, 10), "CANCELLED", "p", reason="the meeting was cancelled"
    )
    report = run_week(settings, [cancelled, PZ_MEETING], LAST, fake.steps())

    assert "2026-11-10 CANCELLED: not run: the meeting was cancelled" in report.lines
    assert any(
        "failed: no roster for Planning and Zoning Commission "
        "(add rosters/planning-and-zoning-commission.json)" in line
        for line in report.lines
    )
    assert fake.calls == []
    assert report.failed == 1


def test_two_meetings_make_a_roundup_with_their_recaps_in_date_order(tmp_path):
    fake = Fake()
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))
    report = run_week(settings, [PZ_MEETING, COUNCIL_MEETING], LAST, fake.steps())

    assert "roundup: done (2 meetings)" in report.lines
    roundup = next(argv for step, argv in fake.calls if step == "script" and argv[0] == "roundup")
    recaps = [roundup[i + 1] for i, a in enumerate(roundup) if a == "--recap"]
    assert [Path(r).parent.name for r in recaps] == [
        "2026-11-03-city-council-owzpzjzjwne",
        "2026-11-05-planning-and-zoning-commission-pzpzpzpzpz1",
    ]
    tail = fake.names()[-6:]
    assert tail == [
        ("script", "roundup"),
        ("script", "write"),
        ("article", "title"),
        ("article", "from-stories"),
        ("article", "stage"),
        ("episode", "stage"),
    ]
    assert _opt(fake.calls[-1][1], "--meeting") == str(settings.work / "2026-11-10-roundup")
    # The site's city goes with the recaps, so a board it shares from another city counts.
    assert _opt(roundup, "--city") == str(settings.city)


def test_a_document_brief_is_left_out_of_the_roundup(tmp_path):
    """A brief has no audio, so the roundup covers only the meetings that were run."""
    settings = replace(_settings(tmp_path), document_briefs=True)
    brief = Found(
        COUNCIL,
        date(2026, 11, 12),
        "City Council November 12, 2026",
        "civicplus:www.longmontco.gov",
        documents=_brief_documents,
        reason=NO_VIDEO,
    )
    fake = Fake()
    report = run_week(settings, [COUNCIL_MEETING, brief], LAST, fake.steps())

    assert any("briefed (From the agenda)" in line for line in report.lines)
    assert "roundup: not made (1 meeting(s) done this week; it needs 2)" in report.lines
    assert not any(step == "script" and argv[0] == "roundup" for step, argv in fake.calls)


def test_failed_roundup_within_21_days_is_retried_with_its_own_key_and_meetings(tmp_path):
    settings, path, before = _failed_roundup(tmp_path)
    fake = Fake()

    report = run_week(settings, [], date(2026, 12, 1), fake.steps())

    assert report.failed == 0, report.lines
    assert "roundup 2026-11-10 (retry 2): done (2 meetings)" in report.lines
    assert "roundup: not made (0 meeting(s) done this week; it needs 2)" in report.lines
    roundup = next(argv for step, argv in fake.calls if step == "script" and argv[0] == "roundup")
    recaps = [Path(roundup[i + 1]).parent.name for i, arg in enumerate(roundup) if arg == "--recap"]
    assert recaps == [
        "2026-11-03-city-council-owzpzjzjwne",
        "2026-11-05-planning-and-zoning-commission-pzpzpzpzpz1",
    ]
    assert _opt(fake.calls[-1][1], "--meeting") == str(settings.work / "2026-11-10-roundup")
    after = json.loads(path.read_text(encoding="utf-8"))["roundups"][LAST.isoformat()]
    assert after["status"] == "done"
    assert after["attempts"] == 2
    assert after["meetings"] == before["meetings"]
    assert after["folder"] == before["folder"]


class _Killed(BaseException):
    """Stands in for the station task's hard time limit ending the process mid-roundup."""


def test_a_roundup_cut_off_mid_run_is_retried_next_week(tmp_path):
    settings, fake = _settings(tmp_path, rosters=(COUNCIL, PZ)), Fake()
    kill = lambda argv: (
        (_ for _ in ()).throw(_Killed) if argv[0] == "from-stories" else fake.article(argv)
    )
    with pytest.raises(_Killed):
        run_week(settings, [COUNCIL_MEETING, PZ_MEETING], LAST, replace(fake.steps(), article=kill))
    data = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    assert data["roundups"][LAST.isoformat()]["status"] == "failed"
    report = run_week(settings, [], date(2026, 11, 17), Fake().steps())
    assert report.failed == 0, report.lines
    assert "roundup 2026-11-10 (retry 2): done (2 meetings)" in report.lines


def test_meetings_from_failed_roundup_stay_out_of_current_roundup(tmp_path):
    settings, _, _ = _failed_roundup(tmp_path)
    fake = Fake()

    report = run_week(
        settings,
        [COUNCIL_MEETING, PZ_MEETING, NEXT_COUNCIL_MEETING, NEXT_PZ_MEETING],
        date(2026, 11, 17),
        fake.steps(),
    )

    assert report.failed == 0, report.lines
    assert "roundup 2026-11-10 (retry 2): done (2 meetings)" in report.lines
    assert "roundup: done (2 meetings)" in report.lines
    roundups = [argv for step, argv in fake.calls if step == "script" and argv[0] == "roundup"]
    assert len(roundups) == 2
    recaps = [
        [Path(argv[i + 1]).parent.name for i, arg in enumerate(argv) if arg == "--recap"]
        for argv in roundups
    ]
    assert recaps == [
        [
            "2026-11-03-city-council-owzpzjzjwne",
            "2026-11-05-planning-and-zoning-commission-pzpzpzpzpz1",
        ],
        [
            "2026-11-12-city-council-newcouncil1",
            "2026-11-14-planning-and-zoning-commission-newpz1234567",
        ],
    ]


def test_failed_roundup_retry_increments_attempts_and_stops_after_three(tmp_path):
    settings, path, _ = _failed_roundup(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["roundups"][LAST.isoformat()].pop("attempts")  # an entry from before the counter
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    for attempt, day in ((2, date(2026, 11, 17)), (3, date(2026, 11, 24))):
        fake = Fake(fail={"roundup": 1})
        report = run_week(settings, [], day, fake.steps())

        assert report.failed == 1
        assert (
            f"roundup 2026-11-10 (retry {attempt}): failed: script roundup failed" in report.lines
        )
        entry = json.loads(path.read_text(encoding="utf-8"))["roundups"][LAST.isoformat()]
        assert entry["status"] == "failed"
        assert entry["attempts"] == attempt

    stopped = Fake()
    report = run_week(settings, [], date(2026, 12, 1), stopped.steps())

    assert report.failed == 0
    assert stopped.calls == []
    assert not any(line.startswith("roundup 2026-11-10") for line in report.lines)
    entry = json.loads(path.read_text(encoding="utf-8"))["roundups"][LAST.isoformat()]
    assert entry["status"] == "failed"
    assert entry["attempts"] == 3


def test_failed_roundup_older_than_21_days_is_not_retried(tmp_path):
    settings, path, before = _failed_roundup(tmp_path)
    fake = Fake()

    report = run_week(settings, [], date(2026, 12, 2), fake.steps())

    assert report.failed == 0
    assert fake.calls == []
    assert not any(line.startswith("roundup 2026-11-10") for line in report.lines)
    after = json.loads(path.read_text(encoding="utf-8"))["roundups"][LAST.isoformat()]
    assert after == before


def test_done_roundup_is_not_touched(tmp_path):
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))
    first = Fake()
    assert run_week(settings, [COUNCIL_MEETING, PZ_MEETING], LAST, first.steps()).failed == 0
    path = settings.work / STATE_NAME
    before = json.loads(path.read_text(encoding="utf-8"))["roundups"][LAST.isoformat()]
    assert before["status"] == "done"
    assert before["attempts"] == 1
    later = Fake()

    report = run_week(settings, [], date(2026, 11, 17), later.steps())

    assert report.failed == 0
    assert later.calls == []
    after = json.loads(path.read_text(encoding="utf-8"))["roundups"][LAST.isoformat()]
    assert after == before


@pytest.mark.parametrize("mode", ["redo", "limit"])
def test_redo_and_limit_runs_skip_roundup_retries(tmp_path, mode):
    settings, path, before = _failed_roundup(tmp_path)
    fake = Fake()
    if mode == "redo":
        settings = replace(settings, redo=(COUNCIL_MEETING.video,))
        report = run_week(settings, [COUNCIL_MEETING], date(2026, 11, 17), fake.steps())
        assert "roundup: skipped (redo)" in report.lines
    else:
        report = run_week(settings, [COUNCIL_MEETING], date(2026, 11, 17), fake.steps(), limit=1)
        assert "roundup: skipped (--limit)" in report.lines

    assert report.failed == 0, report.lines
    assert not any(line.startswith("roundup 2026-11-10") for line in report.lines)
    assert not any(step == "script" and argv[0] == "roundup" for step, argv in fake.calls)
    after = json.loads(path.read_text(encoding="utf-8"))["roundups"][LAST.isoformat()]
    assert after == before


def test_publish_builds_each_published_episode_once_with_its_story(tmp_path):
    site = Site(
        episodes=tmp_path / "site-in",
        media=tmp_path / "media",
        out=tmp_path / "site",
        base_url="https://longmont.civiccastbrief.org",
        media_base_url="https://media.example.org",
        slug="longmont",
    )
    settings = _settings(tmp_path, site=site)
    fake = Fake()
    fake.exported = {
        "0001-episode": {"kind": "episode", "status": "published", "meeting_id": "oWZpzjzjwnE"},
        "0002-article": {"kind": "article", "status": "published", "meeting_id": "oWZpzjzjwnE"},
        "0003-episode": {"kind": "episode", "status": "published", "meeting_id": "OLDOLDOLD01"},
    }
    report = run_week(
        settings, [COUNCIL_MEETING], LAST, fake.steps(), published="2026-11-10T09:00:00-07:00"
    )

    assert report.failed == 0
    assert "OLDOLDOLD01: published, but no run of it is in this work folder" in report.lines
    assert "oWZpzjzjwnE: built episode ep-oWZpzjzjwnE" in report.lines
    assemble = next(
        argv for step, argv in fake.calls if step == "episode" and argv[0] == "assemble"
    )
    assert _opt(assemble, "--article") == str(settings.work / "exported" / "0002-article")
    assert _opt(assemble, "--published") == "2026-11-10T09:00:00-07:00"
    assert _opt(assemble, "--city") == "longmont"
    assert (site.episodes / "ep-oWZpzjzjwnE.json").is_file()
    assert sorted(p.name for p in site.media.iterdir()) == [
        "ep-oWZpzjzjwnE-chapters.json",
        "ep-oWZpzjzjwnE.mp3",
        "ep-oWZpzjzjwnE.vtt",
    ]
    assert fake.names()[-1] == ("site", "build")

    rerun = Fake()
    rerun.exported = fake.exported
    run_week(settings, [COUNCIL_MEETING], LAST, rerun.steps())
    # Nothing is built again; the built episode and story only get the current name fixes.
    assert rerun.names() == [
        ("review", "export"),
        ("episode", "names"),
        ("episode", "names"),
        ("site", "build"),
    ]
    refreshed = [_opt(a, "--file") for step, a in rerun.calls if a[0] == "names"]
    assert refreshed == [
        str(site.episodes / "ep-oWZpzjzjwnE.json"),
        str(site.episodes / "stories" / "owzpzjzjwne.json"),
    ]


def test_a_redrafted_episode_is_built_again_with_audio_from_the_desks_script(tmp_path):
    site = Site(
        episodes=tmp_path / "site-in",
        media=tmp_path / "media",
        out=tmp_path / "site",
        base_url="https://longmont.civiccastbrief.org",
        media_base_url="https://media.example.org",
        slug="longmont",
    )
    settings = _settings(tmp_path, site=site)
    item = {"kind": "episode", "status": "published", "meeting_id": "oWZpzjzjwnE"}
    fake = Fake()
    fake.exported = {"0001-episode": {**item, "content_hash": "a" * 64, "script": "[S1] hi\n"}}
    run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())
    first_audio = next(argv for step, argv in fake.calls if step == "audio")

    # The editor redrafts the script on the desk and publishes it again.
    redrafted = "[CHAPTER Budget]\n[S1] The council passed the budget.\n[S2] Seven to zero.\n"
    again = Fake()
    again.exported = {"0001-episode": {**item, "content_hash": "b" * 64, "script": redrafted}}
    report = run_week(settings, [COUNCIL_MEETING], LAST, again.steps())

    assert "oWZpzjzjwnE: built episode ep-oWZpzjzjwnE" in report.lines
    audio = next(argv for step, argv in again.calls if step == "audio")
    assert Path(audio[0]).read_text(encoding="utf-8") == redrafted
    assert _opt(audio, "--out") != _opt(first_audio, "--out"), "not the old audio folder"
    assemble = next(
        argv for step, argv in again.calls if step == "episode" and argv[0] == "assemble"
    )
    assert _opt(assemble, "--audio") == _opt(audio, "--out")
    script = json.loads(Path(_opt(assemble, "--script")).read_text(encoding="utf-8"))
    assert [(line["speaker"], line["text"]) for line in script] == [
        ("CHAPTER", "Budget"),
        ("S1", "The council passed the budget."),
        ("S2", "Seven to zero."),
    ]


def test_the_meetings_documents_are_written_passed_to_the_story_and_reported(tmp_path):
    from dataclasses import replace

    data = {"format": 1, "documents": [{"kind": "packet", "url": "https://x.test/p", "pages": []}]}
    lines = ["packet: 38 pages", "minutes: draft minutes on pages 17-38 of the November 17 packet"]
    asked = []

    def documents():
        asked.append(1)
        return data, lines

    fake = Fake(fail={"article": 1})
    settings = _settings(tmp_path)
    meeting = replace(COUNCIL_MEETING, documents=documents)
    run_week(settings, [meeting], LAST, fake.steps())
    report = run_week(settings, [meeting], LAST, fake.steps())

    folder = settings.work / "2026-11-03-city-council-owzpzjzjwne"
    written = folder / "documents.json"
    assert json.loads(written.read_text(encoding="utf-8")) == data
    # Fetched once; the rerun after the failed story does not ask the portal again.
    assert asked == [1]
    articles = [argv for step, argv in fake.calls if step == "article"]
    assert [a[0] for a in articles] == ["skill", "skill", "stage"]
    assert all(_opt(a, "--documents") == str(written) for a in articles)
    # The stage check needs the roster, as the write check does: without it a seat is named
    # from the packet's surname alone and the printed name is repaired twice.
    assert all(_opt(a, "--city") == str(settings.city) for a in articles)
    assert report.lines[:3] == [
        "2026-11-03 City Council Regular Session: done",
        "2026-11-03 City Council Regular Session: packet: 38 pages",
        "2026-11-03 City Council Regular Session: " + lines[1],
    ]


def test_the_documents_come_before_the_recap_so_the_recap_can_read_names_from_them(tmp_path):
    from dataclasses import replace

    data = {"format": 1, "documents": [{"kind": "minutes", "url": "https://x.test/m", "pages": []}]}
    fake = Fake()
    seen = []
    meeting_main = fake.meeting

    def meeting(argv):
        documents = Path(_opt(argv, "--documents"))
        seen.append(json.loads(documents.read_text(encoding="utf-8")))
        return meeting_main(argv)

    fake.meeting = meeting
    settings = _settings(tmp_path)
    run_week(settings, [replace(COUNCIL_MEETING, documents=lambda: (data, []))], LAST, fake.steps())
    assert seen == [data]
    # A meeting with no portal documents runs without the flag.
    other = Fake()
    run_week(_settings(tmp_path / "b"), [COUNCIL_MEETING], LAST, other.steps())
    [argv] = [a for step, a in other.calls if step == "meeting"]
    assert "--documents" not in argv


def test_nothing_published_yet_waits_for_review_and_is_not_a_failure(tmp_path):
    site = Site(
        episodes=tmp_path / "site-in",
        media=tmp_path / "media",
        out=tmp_path / "site",
        base_url="https://longmont.civiccastbrief.org",
        media_base_url="https://media.example.org",
        slug="longmont",
    )
    site.episodes.mkdir()
    (site.episodes / "city.json").write_text("{}", encoding="utf-8")
    settings = _settings(tmp_path, site=site)
    fake = Fake()
    fake.exported = {}  # every item is still on the desk for review
    report = run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())

    assert report.failed == 0
    assert ("site", "build") not in fake.names()
    assert "site: not built: no episode is published yet; approve items on the desk" in report.lines


def test_a_documents_fetch_that_breaks_is_reported_and_the_meeting_still_runs(tmp_path):
    from dataclasses import replace

    calls = []

    def documents():
        calls.append(1)
        raise RuntimeError("Cannot send a request, as the client has been closed.")

    fake = Fake()
    settings = _settings(tmp_path)
    meeting = replace(COUNCIL_MEETING, documents=documents)
    report = run_week(settings, [meeting], LAST, fake.steps())

    folder = settings.work / "2026-11-03-city-council-owzpzjzjwne"
    assert not (folder / "documents.json").exists()
    assert "2026-11-03 City Council Regular Session: done" in report.lines
    assert (
        "2026-11-03 City Council Regular Session: DOCUMENT PROBLEM: "
        "the meeting's documents could not be fetched: "
        "Cannot send a request, as the client has been closed." in report.lines
    )
    assert ("meeting", "run") in fake.names()
    assert calls == [1]
    assert report.failed == 0


def test_a_failed_meeting_also_says_which_documents_could_not_be_fetched(tmp_path):
    from dataclasses import replace

    why = "DOCUMENT PROBLEM: packet could not be fetched: HTTP 500"
    meeting = replace(COUNCIL_MEETING, documents=lambda: ({"documents": []}, [why]))
    steps = replace(Fake().steps(), meeting=lambda argv: 1)
    report = run_week(_settings(tmp_path), [meeting], LAST, steps)

    assert report.failed == 1
    assert f"2026-11-03 City Council Regular Session: {why}" in report.lines


STORY = {
    "headline": "h",
    "dek": "",
    "sections": [{"heading": None, "paragraphs": [{"text": "p", "cites": []}]}],
    "votes": [],
    "quotes": [],
    "topics": [],
}


class DeskFake(Fake):
    """Stages on a real desk, the way the real episode and article stages do: a second
    stage of the same item fails with "already exists"."""

    def __init__(self, db, crash_on=None):
        super().__init__()
        self.db, self.crash_on = db, crash_on

    def _stage(self, kind, argv):
        from civiccast_brief.review import desk
        from civiccast_brief.review.store import ReviewError

        if kind == self.crash_on:
            raise RuntimeError("the run stopped here")
        name = "--meeting" if kind == "episode" else "--recap"
        folder = Path(_opt(argv, name))
        folder = folder if folder.is_dir() else folder.parent
        recap = json.loads((folder / "recap.json").read_text(encoding="utf-8"))
        try:
            desk.stage_item(
                self.db, kind=kind, meeting_id=recap["video_id"], title="t",
                meeting_date="2026-11-03", body=COUNCIL, checks_passed=True,
                article=STORY if kind == "article" else None,
            )  # fmt: skip
        except ReviewError:
            return 1
        return 0

    def episode(self, argv):
        if argv[0] == "stage":
            self.calls.append(("episode", list(argv)))
            return self._stage("episode", argv)
        return super().episode(argv)

    def article(self, argv):
        if argv[0] == "stage":
            self.calls.append(("article", list(argv)))
            return self._stage("article", argv)
        return super().article(argv)


def test_a_run_that_stopped_after_staging_resumes_without_staging_again(tmp_path):
    settings = _settings(tmp_path)
    crashed = DeskFake(settings.db, crash_on="episode")
    try:
        run_week(settings, [COUNCIL_MEETING], LAST, crashed.steps())
    except RuntimeError:
        pass  # the run stopped after the story went on the desk

    rerun = DeskFake(settings.db)
    report = run_week(settings, [COUNCIL_MEETING], LAST, rerun.steps())

    assert report.failed == 0, report.lines
    assert "2026-11-03 City Council Regular Session: done" in report.lines
    assert ("article", "stage") not in rerun.names()  # the story on the desk is kept
    assert ("episode", "stage") in rerun.names()


def test_an_auto_stage_failure_is_reported_and_the_story_can_still_publish(tmp_path):
    from civiccast_brief.review import desk
    from civiccast_brief.review.store import ReviewStore

    class FailingEpisode(DeskFake):
        def _stage(self, kind, argv):
            if kind != "episode":
                return super()._stage(kind, argv)
            assert "--require-published" in argv
            if "--recheck" not in argv:
                desk.stage_item(
                    self.db,
                    kind="episode",
                    meeting_id=COUNCIL_MEETING.video,
                    title="t",
                    meeting_date="2026-11-03",
                    body=COUNCIL,
                    checks_passed=False,
                    script="[S1] hi\n",
                    recap="r",
                )
                return 1
            with ReviewStore(self.db) as store:
                store.recheck_staged(
                    COUNCIL_MEETING.video,
                    kind="episode",
                    recap="r",
                    script="[S1] hi\n",
                    passed=True,
                    report="passed",
                )
            return 0

    settings = _settings(tmp_path)
    first = FailingEpisode(settings.db)
    report = run_week(settings, [COUNCIL_MEETING], LAST, first.steps())
    assert report.failed == 1
    assert any("episode stage failed" in line for line in report.lines)
    with ReviewStore(settings.db) as store:
        assert {(i.kind, i.status) for i in store.list_items()} == {
            ("episode", "review"),
            ("article", "published"),
        }

    retry = FailingEpisode(settings.db)
    report = run_week(settings, [COUNCIL_MEETING], LAST, retry.steps())
    assert report.failed == 0, report.lines
    assert retry.names() == [("episode", "stage")]
    with ReviewStore(settings.db) as store:
        assert len(store.list_items("published")) == 2


def test_auto_stage_preserves_a_failed_draft_intentionally_sent_to_review(tmp_path):
    from civiccast_brief.review import desk
    from civiccast_brief.review.store import ReviewStore

    settings = _settings(tmp_path)
    prior = desk.stage_item(
        settings.db,
        kind="episode",
        meeting_id=COUNCIL_MEETING.video,
        title="t",
        meeting_date="2026-11-03",
        body=COUNCIL,
        checks_passed=False,
        script="s",
        recap="r",
        auto_publish=False,
    )
    fake = DeskFake(settings.db)
    report = run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())
    assert report.failed == 0, report.lines
    assert ("episode", "stage") not in fake.names()
    with ReviewStore(settings.db) as store:
        assert store.get_item(prior.id).status == "review"
        assert [entry.action for entry in store.history(prior.id)] == ["staged"]


def test_a_story_already_on_the_desk_is_not_written_again(tmp_path):
    settings = _settings(tmp_path)
    first = DeskFake(settings.db)
    run_week(settings, [COUNCIL_MEETING], LAST, first.steps())
    state = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    for entry in state["meetings"].values():  # as if the run stopped before saving
        entry.update(status="", done=["recap", "script"])
    (settings.work / STATE_NAME).write_text(json.dumps(state), encoding="utf-8")

    rerun = DeskFake(settings.db)
    report = run_week(settings, [COUNCIL_MEETING], LAST, rerun.steps())

    assert report.failed == 0, report.lines
    assert rerun.names() == []


def _site(tmp_path):
    return Site(
        episodes=tmp_path / "site-in",
        media=tmp_path / "media",
        out=tmp_path / "site",
        base_url="https://longmont.civiccastbrief.org",
        media_base_url="https://media.example.org",
        slug="longmont",
    )


def test_a_published_story_reaches_the_site_with_no_published_episode(tmp_path):
    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site)
    fake = Fake()
    fake.exported = {
        "0002-article": {
            "kind": "article",
            "status": "published",
            "meeting_id": "oWZpzjzjwnE",
            "content_hash": "a" * 64,
        }
    }
    report = run_week(
        settings, [COUNCIL_MEETING], LAST, fake.steps(), published="2026-11-10T09:00:00-07:00"
    )

    assert report.failed == 0
    assert "oWZpzjzjwnE: built story owzpzjzjwne.json" in report.lines
    story = next(a for step, a in fake.calls if step == "episode" and a[0] == "story")
    assert _opt(story, "--article") == str(settings.work / "exported" / "0002-article")
    assert _opt(story, "--city") == "longmont"
    assert (site.episodes / "stories" / "owzpzjzjwne.json").is_file()
    assert not any(a[0] == "assemble" for step, a in fake.calls if step == "episode")
    # The site is built (no "nothing published" stop) and fetches the meeting stills.
    build = fake.calls[-1]
    assert build[0] == "site" and "--stills" in build[1]

    again = Fake()
    again.exported = fake.exported
    run_week(settings, [COUNCIL_MEETING], LAST, again.steps())
    # Not made twice; the built story only gets the current name fixes.
    assert again.names() == [("review", "export"), ("episode", "names"), ("site", "build")]


def test_a_story_no_longer_published_leaves_the_site(tmp_path):
    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site)
    fake = Fake()
    fake.exported = {
        "0002-article": {"kind": "article", "status": "published", "meeting_id": "oWZpzjzjwnE"}
    }
    run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())
    story_file = site.episodes / "stories" / "owzpzjzjwne.json"
    assert story_file.is_file()

    # The real export removes the folder of an item that is no longer published.
    shutil.rmtree(settings.work / "exported")
    held = Fake()
    report = run_week(settings, [COUNCIL_MEETING], LAST, held.steps())
    assert not story_file.exists()
    assert "owzpzjzjwne: story is no longer published; removed from the site" in report.lines


def test_one_meeting_published_twice_reaches_the_site_once(tmp_path):
    # Longmont uploaded the Nov 3 session twice; both videos were published on the desk and
    # their stories got the same id, which the site build refuses. (Two videos with one name are
    # one run now, so the second has a name of its own here.)
    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site)
    twice = Found(COUNCIL, date(2026, 11, 3), "City Council Recording", "p", "Q3Cpd52hWa4")
    fake = Fake()
    fake.exported = {
        f"000{n}-article": {"kind": "article", "status": "published", "meeting_id": video}
        for n, video in ((2, "oWZpzjzjwnE"), (3, "Q3Cpd52hWa4"))
    }
    story = fake.episode

    def same_id(argv):
        code = story(argv)
        if argv[0] == "story":
            Path(_opt(argv, "--out")).write_text(json.dumps({"id": "2026-11-03-council"}))
        return code

    fake.episode = same_id
    report = run_week(settings, [COUNCIL_MEETING, twice], LAST, fake.steps())

    stories = sorted(p.name for p in (site.episodes / "stories").glob("*.json"))
    assert stories == ["owzpzjzjwne.json"]
    assert report.failed == 1
    assert any(
        line.startswith("q3cpd52hwa4: same meeting as owzpzjzjwne (story 2026-11-03-council)")
        and "Kill one copy on the desk" in line
        for line in report.lines
    ), report.lines
    assert fake.calls[-1][0] == "site"  # the site is still built


class _SameDayFake(Fake):
    """A run whose meetings all carry one body: Longmont's Board of Education, Nov 11 2026."""

    def meeting(self, argv):
        code = super().meeting(argv)
        out = Path(_opt(argv, "--out"))
        recap = json.loads((out / "recap.json").read_text(encoding="utf-8"))
        recap["body"] = "Board of Education"
        (out / "recap.json").write_text(json.dumps(recap), encoding="utf-8")
        return code


def test_two_meetings_of_one_body_on_one_day_get_their_own_ids(tmp_path):
    # Nov 11 2026: a Regular Meeting and a Study Session, two Vimeo videos of one board.
    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site)
    regular = Found(
        COUNCIL, date(2026, 11, 11), "Board of Education Regular Meeting", "p", "VID00000002"
    )
    study = Found(
        COUNCIL, date(2026, 11, 11), "Board of Education Study Session (Audio Only)", "p",
        "VID00000003",
    )  # fmt: skip
    fake = _SameDayFake()
    fake.exported = {
        "0001-episode": {"kind": "episode", "status": "published", "meeting_id": "VID00000002"},
        "0002-article": {"kind": "article", "status": "published", "meeting_id": "VID00000002"},
        "0003-episode": {"kind": "episode", "status": "published", "meeting_id": "VID00000003"},
        "0004-article": {"kind": "article", "status": "published", "meeting_id": "VID00000003"},
    }
    report = run_week(
        settings, [regular, study], LAST, fake.steps(), published="2026-11-11T09:00:00-07:00"
    )

    assert report.failed == 0, report.lines
    assert not any("same meeting as" in line for line in report.lines), report.lines
    base = "2026-11-03-longmont-board-of-education"  # the fake's meeting date
    assembled = {_opt(a, "--item"): _opt(a, "--slug") for s, a in fake.calls if a[0] == "assemble"}
    assert assembled == {
        str(settings.work / "exported" / "0001-episode"): base,
        str(settings.work / "exported" / "0003-episode"): f"{base}-study-session",
    }
    assert sorted(p.name for p in site.episodes.glob("2026-*.json")) == [
        f"{base}-study-session.json",
        f"{base}.json",
    ]
    stories = {
        json.loads(p.read_text(encoding="utf-8"))["id"]
        for p in (site.episodes / "stories").glob("*.json")
    }
    assert stories == {base, f"{base}-study-session"}  # both stories, two ids, none dropped

    # A second run leaves both ids alone: neither is built again.
    again = _SameDayFake()
    again.exported = fake.exported
    second = run_week(settings, [regular, study], LAST, again.steps())
    assert second.failed == 0, second.lines
    assert not any(a[0] in ("assemble", "story") for _s, a in again.calls)
    state = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    assert state["built"]["VID00000002"] == base
    assert state["built"]["VID00000003"] == f"{base}-study-session"


def test_the_meeting_already_on_the_site_keeps_the_plain_id(tmp_path):
    """The built map decides which of a day's meetings keeps the unsuffixed id."""
    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site)
    regular = Found(
        COUNCIL, date(2026, 11, 11), "Board of Education Regular Meeting", "p", "VID00000002"
    )
    study = Found(
        COUNCIL, date(2026, 11, 11), "Board of Education Study Session", "p", "VID00000003"
    )
    settings.work.mkdir(parents=True)
    (settings.work / STATE_NAME).write_text(
        json.dumps(
            {
                "format": 1,
                "meetings": {},
                "roundups": {},
                "built": {"VID00000003": "2026-11-03-longmont-board-of-education"},
            }
        ),
        encoding="utf-8",
    )
    fake = _SameDayFake()
    fake.exported = {
        "0001-episode": {"kind": "episode", "status": "published", "meeting_id": "VID00000002"},
        "0003-episode": {"kind": "episode", "status": "published", "meeting_id": "VID00000003"},
    }
    run_week(settings, [regular, study], LAST, fake.steps())
    state = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    base = "2026-11-03-longmont-board-of-education"
    assert state["built"]["VID00000003"] == base  # already on the site: keeps the plain id
    assert state["built"]["VID00000002"] == f"{base}-regular-meeting"


def test_two_meetings_built_under_one_id_before_the_fix_are_split(tmp_path):
    """The failed Nov 23 2026 stage left both meetings' episodes named by the one shared id."""
    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site)
    regular = Found(
        COUNCIL, date(2026, 11, 11), "Board of Education Regular Meeting", "p", "VID00000002"
    )
    study = Found(
        COUNCIL, date(2026, 11, 11), "Board of Education Study Session", "p", "VID00000003"
    )
    base = "2026-11-03-longmont-board-of-education"
    settings.work.mkdir(parents=True)
    (settings.work / STATE_NAME).write_text(
        json.dumps(
            {
                "format": 1,
                "meetings": {},
                "roundups": {},
                "built": {"VID00000002": base, "VID00000003": base},
            }
        ),
        encoding="utf-8",
    )
    fake = _SameDayFake()
    fake.exported = {
        "0001-episode": {"kind": "episode", "status": "published", "meeting_id": "VID00000002"},
        "0003-episode": {"kind": "episode", "status": "published", "meeting_id": "VID00000003"},
    }
    report = run_week(settings, [regular, study], LAST, fake.steps())

    assert report.failed == 0, report.lines
    # Both are built again, so the shared file cannot keep the wrong meeting's episode.
    assembled = sorted(_opt(a, "--slug") for _s, a in fake.calls if a[0] == "assemble")
    assert assembled == [base, f"{base}-study-session"]
    state = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    assert state["built"] == {"VID00000002": base, "VID00000003": f"{base}-study-session"}


class _LongBodyFake(_SameDayFake):
    """Boulder's Environmental Advisory Board: a long body name, two meetings on one day."""

    def meeting(self, argv):
        code = super().meeting(argv)
        out = Path(_opt(argv, "--out"))
        recap = json.loads((out / "recap.json").read_text(encoding="utf-8"))
        recap["body"] = "Environmental Advisory Board"
        (out / "recap.json").write_text(json.dumps(recap), encoding="utf-8")
        return code


def test_a_long_same_day_id_is_fitted_and_kept_distinct(tmp_path):
    """The 2026-12-02 Boulder case: the second same-day meeting's id ran to 84 characters and
    the site build refused it. The run fits each planned id and the day's ids stay apart."""
    from civiccast_brief.site.model import SLUG_MAX_LENGTH, SLUG_RE

    site = replace(_site(tmp_path), slug="boulder")
    settings = _settings(tmp_path, site=site)
    regular = Found(
        COUNCIL,
        date(2026, 12, 2),
        "Environmental Advisory Board Regular Meeting",
        "p",
        "VID00000002",
    )
    breakout = Found(
        COUNCIL,
        date(2026, 12, 2),
        "Environmental Advisory Board 12/2/26 EAB Breakout Room Discussion",
        "p",
        "VID00000003",
    )
    fake = _LongBodyFake()
    fake.exported = {
        "0001-episode": {"kind": "episode", "status": "published", "meeting_id": "VID00000002"},
        "0003-episode": {"kind": "episode", "status": "published", "meeting_id": "VID00000003"},
    }
    report = run_week(settings, [regular, breakout], LAST, fake.steps())

    assert report.failed == 0, report.lines
    planned = [_opt(a, "--slug") for _s, a in fake.calls if a[0] == "assemble"]
    assert len(planned) == 2
    assert len(set(planned)) == 2, planned  # the same-day siblings stay apart
    for name in planned:
        assert len(name) <= SLUG_MAX_LENGTH
        assert SLUG_RE.match(name), name
    # The plain id is short and byte-identical; only the long sibling is shortened.
    assert "2026-11-03-boulder-environmental-advisory-board" in planned
    assert sorted(p.name for p in site.episodes.glob("2026-*.json")) == sorted(
        f"{name}.json" for name in planned
    )


def test_an_already_written_long_id_is_built_again(tmp_path):
    """A long id written before this fix must not survive a run whose desk content is unchanged."""
    from civiccast_brief.site.model import SLUG_RE

    site = replace(_site(tmp_path), slug="boulder")
    settings = _settings(tmp_path, site=site)
    broken = Found(
        COUNCIL,
        date(2026, 12, 2),
        "Environmental Advisory Board 12/2/26 EAB Breakout Room Discussion",
        "p",
        "VID00000003",
    )
    long_id = "2026-11-03-boulder-environmental-advisory-board-12-2-26-eab-breakout-room-discussion"
    assert not SLUG_RE.match(long_id)
    settings.work.mkdir(parents=True)
    (settings.work / STATE_NAME).write_text(
        json.dumps(
            {
                "format": 1,
                "meetings": {},
                "roundups": {},
                "built": {"VID00000003": long_id},
            }
        ),
        encoding="utf-8",
    )
    # The site folder already holds the file the site refuses, which is why the build failed.
    site.episodes.mkdir(parents=True, exist_ok=True)
    stale = site.episodes / f"{long_id}.json"
    stale.write_text(json.dumps({"id": long_id}), encoding="utf-8")
    fake = _LongBodyFake()
    fake.exported = {
        "0003-episode": {"kind": "episode", "status": "published", "meeting_id": "VID00000003"}
    }
    report = run_week(settings, [broken], LAST, fake.steps())
    # The file under the refused id is assembled again; the step fits the id it writes.
    assert any(a[0] == "assemble" for _s, a in fake.calls), fake.calls
    # The stale file is gone, so the next site build does not still read the long id.
    assert not stale.exists()
    assert any("is too long for the site; removed its old files" in line for line in report.lines)


def test_a_meeting_posted_twice_is_in_the_roundup_once(tmp_path):
    """Council's November 3 meeting has two videos; the roundup took both."""
    twice = Found(COUNCIL, date(2026, 11, 3), "City Council Regular Session", "p", "Q3Cpd52hWa4")
    fake = Fake()
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))
    report = run_week(settings, [COUNCIL_MEETING, twice, PZ_MEETING], LAST, fake.steps())

    assert "roundup: done (2 meetings)" in report.lines
    roundup = next(argv for step, argv in fake.calls if step == "script" and argv[0] == "roundup")
    assert roundup.count("--recap") == 2


def test_next_weeks_roundup_leaves_out_what_this_weeks_covered(tmp_path):
    """The run looks back 14 days, so each week's roundup repeated the week before."""
    fake = Fake()
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))
    run_week(settings, [COUNCIL_MEETING, PZ_MEETING], LAST, fake.steps())
    later = Found(COUNCIL, date(2026, 11, 12), "City Council Regular Session", "p", "NEWNEWNEW01")
    fake.calls.clear()
    report = run_week(settings, [PZ_MEETING, later], date(2026, 11, 17), fake.steps())

    assert "roundup: not made (1 meeting(s) done this week; it needs 2)" in report.lines


def test_an_episode_killed_on_the_desk_leaves_the_site(tmp_path):
    """Killing a published episode took its story off the site but left the episode there."""
    import shutil

    site = Site(
        episodes=tmp_path / "site-in",
        media=tmp_path / "media",
        out=tmp_path / "site",
        base_url="https://longmont.civiccastbrief.org",
        media_base_url="https://media.example.org",
        slug="longmont",
    )
    settings = _settings(tmp_path, site=site)
    (site.episodes).mkdir(parents=True)
    (site.episodes / "older-episode.json").write_text("{}", encoding="utf-8")
    fake = Fake()
    fake.exported = {
        "0001-episode": {"kind": "episode", "status": "published", "meeting_id": "oWZpzjzjwnE"}
    }
    run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())
    assert (site.episodes / "ep-oWZpzjzjwnE.json").is_file()

    shutil.rmtree(settings.work / "exported")  # the real export drops what is not published
    killed = Fake()
    killed.exported = {}
    report = run_week(settings, [COUNCIL_MEETING], LAST, killed.steps())

    assert "oWZpzjzjwnE: no longer published; episode ep-oWZpzjzjwnE removed" in report.lines
    assert sorted(p.name for p in site.episodes.glob("*.json")) == ["older-episode.json"]
    assert list(site.media.iterdir()) == []


def test_a_killed_copy_that_shares_an_episode_name_does_not_stay_on_the_site(tmp_path):
    """Live on 13 November 2026: two videos of the 5 November preservation commission built the
    same episode file; the second was killed on the desk and its episode stayed on the site,
    because the copy left published was not built again."""
    from civiccast_brief.weekly.run import State, _drop_unpublished_episodes

    site = Site(
        episodes=tmp_path / "site-in",
        media=tmp_path / "media",
        out=tmp_path / "site",
        base_url="https://longmont.civiccastbrief.org",
        media_base_url="https://media.example.org",
        slug="longmont",
    )
    site.episodes.mkdir()
    (site.episodes / "2026-11-05-hpc.json").write_text('{"video": "killed"}', encoding="utf-8")
    state = State(tmp_path / STATE_NAME)
    state.data["built"] = {"kqArjgcjLF0": "2026-11-05-hpc", "yK8bes8CYTM": "2026-11-05-hpc"}
    state.data["built_from"] = {"kqArjgcjLF0": "hash-kept", "yK8bes8CYTM": "hash-killed"}
    items = [
        (tmp_path, {"kind": "episode", "status": "published", "meeting_id": "kqArjgcjLF0"}),
    ]

    _drop_unpublished_episodes(site, state, items)

    assert state.data["built"] == {"kqArjgcjLF0": "2026-11-05-hpc"}
    # The kept copy is built again, so its episode replaces the killed one's in the file.
    assert "kqArjgcjLF0" not in state.data["built_from"]


def test_a_meeting_run_before_keeps_its_run_when_it_would_not_be_run_now(tmp_path):
    """Live on 13 November 2026: a preservation commission video already run was found again as
    the second video of its meeting; its entry became 'not run' and its published episode could
    not be built ("no run of it is in this work folder")."""
    from dataclasses import replace

    settings = _settings(tmp_path)
    run_week(settings, [COUNCIL_MEETING], LAST, Fake().steps())
    second = replace(COUNCIL_MEETING, reason="another video of this meeting runs (XXXXXXXXXXX)")
    report = run_week(settings, [second], LAST, Fake().steps())

    entry = json.loads((settings.work / STATE_NAME).read_text())["meetings"][COUNCIL_MEETING.key]
    assert entry["status"] == "done"
    assert f"{COUNCIL_MEETING.day} {COUNCIL_MEETING.title}: done in an earlier run" in report.lines


def test_publish_site_builds_the_site_from_the_desk_without_running_any_meeting(tmp_path):
    from civiccast_brief.weekly.run import publish_site

    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site)
    # The weekly run made the story; nothing is published yet, so no site.
    run_week(settings, [COUNCIL_MEETING], LAST, Fake().steps())
    assert not list(site.episodes.glob("stories/*.json"))

    # The editor publishes it on the desk; the publish run builds the site and runs no meeting.
    fake = Fake()
    fake.exported = {
        "0002-article": {"kind": "article", "status": "published", "meeting_id": "oWZpzjzjwnE"}
    }
    report = publish_site(settings, fake.steps(), published="2026-11-13T15:00:00-07:00")
    assert report.failed == 0, report.lines
    assert "oWZpzjzjwnE: built story owzpzjzjwne.json" in report.lines
    assert not any(step in ("meeting", "script", "audio", "article") for step, _ in fake.calls)
    assert fake.names()[0] == ("review", "export")
    assert fake.names()[-1] == ("site", "build")
    assert (site.episodes / "stories" / "owzpzjzjwne.json").is_file()


def test_the_site_build_reads_the_city_settings_from_the_episodes_folder(tmp_path):
    """The site build reads city.json from the episodes folder, so the run puts the city
    folder's copy there. Erie's 2026-11-16 run failed the site build without it."""
    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site)
    city = {"slug": "longmont", "site_title": "CivicCast Brief: Longmont"}
    (settings.city / "city.json").write_text(json.dumps(city), encoding="utf-8")
    fake = Fake()
    fake.exported = {
        "0002-article": {"kind": "article", "status": "published", "meeting_id": "oWZpzjzjwnE"}
    }

    report = run_week(
        settings, [COUNCIL_MEETING], LAST, fake.steps(), published="2026-11-10T09:00:00-07:00"
    )

    assert report.failed == 0, report.lines
    assert json.loads((site.episodes / "city.json").read_text(encoding="utf-8")) == city


def test_the_real_site_build_succeeds_with_the_city_settings_the_run_put_there(
    tmp_path, monkeypatch
):
    """The real site CLI builds from the episodes folder the run filled, with no network."""
    from civiccast_brief.site import cli as site_cli
    from civiccast_brief.site import stills
    from civiccast_brief.weekly.run import publish_site

    monkeypatch.setattr(stills, "download", lambda video_id: None)
    fixtures = Path(__file__).parent.parent / "site" / "fixtures" / "episodes"
    city = json.loads((fixtures / "city.json").read_text(encoding="utf-8"))
    site = Site(
        episodes=tmp_path / "site-in",
        media=tmp_path / "media",
        out=tmp_path / "site",
        base_url="https://example.civiccastbrief.org",
        media_base_url="https://media.example.org",
        slug=city["slug"],
    )
    settings = _settings(tmp_path, site=site)
    shutil.copytree(fixtures, site.episodes, ignore=shutil.ignore_patterns("city.json"))
    (settings.city / "city.json").write_text(json.dumps(city), encoding="utf-8")
    fake = Fake()
    steps = fake.steps()
    steps.site = site_cli.main

    report = publish_site(settings, steps, published="2026-11-10T09:00:00-07:00")

    assert report.failed == 0, report.lines
    assert (site.out / "index.html").is_file()


def test_the_roundup_gets_a_written_article_and_its_episode_is_built_with_it(tmp_path):
    site = Site(
        episodes=tmp_path / "site-in",
        media=tmp_path / "media",
        out=tmp_path / "site",
        base_url="https://longmont.civiccastbrief.org",
        media_base_url="https://media.example.org",
        slug="longmont",
    )
    settings = _settings(tmp_path, site=site, rosters=(COUNCIL, PZ))
    fake = Fake()
    run_week(settings, [PZ_MEETING, COUNCIL_MEETING], LAST, fake.steps())

    roundup_folder = settings.work / "2026-11-10-roundup"
    written = [
        argv
        for step, argv in fake.calls
        if step == "article"
        and argv[0] == "from-stories"
        and _opt(argv, "--out").startswith(str(roundup_folder))
    ]
    assert written and _opt(written[0], "--recap") == str(roundup_folder / "recap.json")
    staged = [
        argv
        for step, argv in fake.calls
        if step == "article"
        and argv[0] == "stage"
        and _opt(argv, "--db") == str(settings.db)
        and str(roundup_folder) in _opt(argv, "--article")
    ]
    assert staged

    roundup_id = "roundup November 3, 2026 and November 5, 2026"
    fake.exported = {
        "0001-article": {
            "kind": "article",
            "status": "published",
            "meeting_id": roundup_id,
        },
        "0002-episode": {"kind": "episode", "status": "published", "meeting_id": roundup_id},
    }
    report = run_week(
        settings,
        [PZ_MEETING, COUNCIL_MEETING],
        LAST,
        fake.steps(),
        published="2026-11-10T09:00:00-07:00",
    )
    assert report.failed == 0
    assemble = next(
        argv
        for step, argv in fake.calls
        if step == "episode"
        and argv[0] == "assemble"
        and _opt(argv, "--item") == str(settings.work / "exported" / "0002-episode")
    )
    assert _opt(assemble, "--article") == str(settings.work / "exported" / "0001-article")
    # The roundup has no stand-alone story file: its article renders on the roundup page.
    assert not any(
        step == "episode" and argv[0] == "story" and roundup_id in _opt(argv, "--article")
        for step, argv in fake.calls
    )


def test_a_recap_with_no_facts_makes_no_podcast_but_the_story_runs_and_the_recap_retries(
    tmp_path,
):
    # Boulder, Nov 15 2026: the recap failed in every window, and the podcast published was a
    # 24-second welcome and sign-off.
    settings = _settings(tmp_path)
    fake = Fake(claims=0)
    report = run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())
    assert report.failed == 1
    assert "the recap has no facts" in report.lines[0]
    assert ("script", "write") not in fake.names()
    assert ("episode", "stage") not in fake.names()
    assert ("article", "skill") in fake.names()

    rerun = Fake()
    report = run_week(settings, [COUNCIL_MEETING], LAST, rerun.steps())
    assert report.failed == 0
    names = rerun.names()
    assert names[0][0] == "meeting"
    assert ("script", "write") in names
    assert ("episode", "stage") in names
    assert ("article", "skill") not in names


def test_the_local_audio_step_gets_the_fallback_engine(tmp_path):
    site = Site(
        episodes=tmp_path / "site-in",
        media=tmp_path / "media",
        out=tmp_path / "site",
        base_url="https://longmont.civiccastbrief.org",
        media_base_url="https://media.example.org",
        slug="longmont",
        audio_engine="gemini",
        audio_fallback_engine="dia2",
    )
    settings = _settings(tmp_path, site=site)
    fake = Fake()
    fake.exported = {
        "0001-episode": {
            "kind": "episode",
            "status": "published",
            "meeting_id": "oWZpzjzjwnE",
            "content_hash": "a" * 64,
            "script": "[S1] hi\n",
        }
    }
    run_week(settings, [COUNCIL_MEETING], LAST, fake.steps(), published="2026-11-10T09:00:00-07:00")

    audio = next(argv for step, argv in fake.calls if step == "audio")
    assert _opt(audio, "--engine") == "gemini"
    assert _opt(audio, "--fallback-engine") == "dia2"


def test_a_documents_fetch_that_fails_is_not_marked_done_and_is_tried_again(tmp_path):
    """A portal failure must not be recorded as a finished step, and the recap must not be
    handed a documents.json that was never written."""
    from dataclasses import replace

    attempts = []

    def documents():
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("portal answered 503")
        return {"format": 1, "documents": []}, ["packet: 1 page"]

    settings = _settings(tmp_path)
    meeting = replace(COUNCIL_MEETING, documents=documents)
    fake = Fake(fail={"article": 1})
    run_week(settings, [meeting], LAST, fake.steps())

    entry = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))["meetings"][
        COUNCIL_MEETING.key
    ]
    assert "documents" not in entry["done"]
    run_argv = next(argv for step, argv in fake.calls if step == "meeting")
    assert "--documents" not in run_argv

    rerun = Fake()
    report = run_week(settings, [meeting], LAST, rerun.steps())
    folder = settings.work / "2026-11-03-city-council-owzpzjzjwne"
    assert attempts == [1, 1]
    assert (folder / "documents.json").is_file()
    article = next(argv for step, argv in rerun.calls if step == "article" and argv[0] == "skill")
    assert _opt(article, "--documents") == str(folder / "documents.json")
    assert report.failed == 0, report.lines


def test_a_partial_audio_folder_is_rendered_again_and_a_missing_file_is_one_items_failure(tmp_path):
    """A render that stopped with chapters.json but no transcript.vtt must be redone, and a
    file missing during the copy is one item's logged failure, not the end of the run."""
    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site)
    run_week(settings, [COUNCIL_MEETING], LAST, Fake().steps())
    audio = settings.work / "2026-11-03-city-council-owzpzjzjwne" / "audio"
    audio.mkdir(parents=True)
    (audio / "episode.mp3").write_text("half", encoding="utf-8")
    (audio / "chapters.json").write_text("[]", encoding="utf-8")
    # no transcript.vtt

    fake = Fake()
    fake.exported = {
        "0001-episode": {"kind": "episode", "status": "published", "meeting_id": "oWZpzjzjwnE"}
    }

    def mp3_only(argv):
        fake.calls.append(("audio", list(argv)))
        out = Path(_opt(argv, "--out"))
        out.mkdir(parents=True, exist_ok=True)
        (out / "episode.mp3").write_text("whole", encoding="utf-8")
        return 0

    fake.audio = mp3_only
    report = run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())

    assert "audio" in [step for step, _ in fake.calls]  # the partial folder was rendered again
    assert report.failed == 1
    assert any(
        line.startswith("oWZpzjzjwnE:") and "transcript.vtt" in line for line in report.lines
    ), report.lines
    # The missing file did not stop the run, and left no page without its audio: the site, which
    # would have had only that page, is not built.
    assert "site: not built: no episode is published yet" in report.lines[-1]
    assert not list(site.episodes.glob("*council*.json"))


def test_a_truncated_episode_mp3_is_rendered_again_not_reused(tmp_path, monkeypatch):
    """The MP3 header still reports the whole length after a half copy, so presence alone must
    not make a truncated episode count as done."""
    from civiccast_brief.weekly import run as run_module

    monkeypatch.setattr(run_module, "probe_duration", lambda path: 480.0)
    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site)
    item = {
        "kind": "episode",
        "status": "published",
        "meeting_id": "oWZpzjzjwnE",
        "content_hash": "a" * 64,
        "script": "[S1] hi\n",
    }
    first = Fake()
    first.exported = {"0001-episode": item}
    run_week(
        settings, [COUNCIL_MEETING], LAST, first.steps(), published="2026-11-10T09:00:00-07:00"
    )
    assert [step for step, _ in first.names()].count("audio") == 1

    folder = settings.work / "2026-11-03-city-council-owzpzjzjwne"
    (folder / "audio" / "episode.mp3").write_bytes(b"x" * 1000)  # half a copy

    again = Fake()
    again.exported = {"0001-episode": {**item, "content_hash": "b" * 64}}
    run_week(
        settings, [COUNCIL_MEETING], LAST, again.steps(), published="2026-11-11T09:00:00-07:00"
    )

    assert [step for step, _ in again.names()].count("audio") == 1  # rendered, not reused


#: The two videos of Superior's Oct. 26 Town Council meeting, as the real state has them. The
#: episode file on the site is the second one's, and its story is the one the site must keep.
_TWO_VIDEOS = {
    "civicclerk-superiorco-43": "https://cpmedia.azureedge.net/superiorco/clip.mp4",
    "If5njrlpf7M": "https://www.youtube.com/watch?v=If5njrlpf7M",
}


def _two_video_fake(exported):
    """A stand-in whose episode and story files carry the video each was built from, as the
    real ones do, and whose two meetings build the same episode id."""
    fake = Fake()
    fake.exported = exported
    episode = fake.episode

    def same_id(argv):
        code = episode(argv)
        if argv[0] in ("assemble", "story"):
            meeting_id = json.loads(
                (
                    Path(_opt(argv, "--item" if argv[0] == "assemble" else "--article"))
                    / "item.json"
                ).read_text(encoding="utf-8")
            )["meeting_id"]
            Path(_opt(argv, "--out")).write_text(
                json.dumps(
                    {"id": "2026-10-26-superior-town-council", "video_url": _TWO_VIDEOS[meeting_id]}
                ),
                encoding="utf-8",
            )
        return code

    fake.episode = same_id
    return fake


def _two_video_meetings():
    first = Found(
        COUNCIL,
        date(2026, 10, 26),
        "Town Council",
        "civicclerk",
        "civicclerk-superiorco-43",
        media_url=_TWO_VIDEOS["civicclerk-superiorco-43"],
    )
    # A name of its own: two videos with one name are one run.
    second = Found(COUNCIL, date(2026, 10, 26), "Town Council Recording", "p", "If5njrlpf7M")
    return first, second


def test_the_site_keeps_the_story_of_the_video_the_episode_was_built_from(tmp_path):
    """Two videos of one meeting give two stories with one id, and both build the same episode
    name. The episode file on the site is the second video's, so its story must be the one kept
    (the first video's sorts first, which is how the real site ended up with the wrong one)."""
    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site)
    first, second = _two_video_meetings()
    # The desk item order has the CivicClerk video first, so the second (YouTube) episode is
    # written last over the same file name, as in the real saved output.
    fake = _two_video_fake(
        {
            "0001-episode": {
                "kind": "episode",
                "status": "published",
                "meeting_id": "civicclerk-superiorco-43",
            },
            "0002-article": {
                "kind": "article",
                "status": "published",
                "meeting_id": "civicclerk-superiorco-43",
            },
            "0003-episode": {
                "kind": "episode",
                "status": "published",
                "meeting_id": "If5njrlpf7M",
            },
            "0004-article": {
                "kind": "article",
                "status": "published",
                "meeting_id": "If5njrlpf7M",
            },
        }
    )
    report = run_week(settings, [first, second], LAST, fake.steps())

    built = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))["built"]
    assert built == {
        "civicclerk-superiorco-43": "2026-10-26-superior-town-council",
        "If5njrlpf7M": "2026-10-26-superior-town-council",
    }
    stories = sorted(p.name for p in (site.episodes / "stories").glob("*.json"))
    assert stories == ["if5njrlpf7m.json"]
    assert report.failed == 1  # the duplicate is still reported for the editor


def test_the_site_keeps_the_story_of_a_non_youtube_episode(tmp_path):
    """The episode's video_url can be a CivicClerk MP4. The story of that same video is kept,
    even when its file name sorts after the YouTube video's (so first-by-name would lose it)."""
    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site)
    youtube = Found(COUNCIL, date(2026, 10, 26), "Town Council", "p", "If5njrlpf7M")
    mp4 = Found(
        COUNCIL,
        date(2026, 10, 26),
        "Town Council",
        "civicclerk",
        "zmcclip01",
        media_url="https://cpmedia.azureedge.net/superiorco/clip.mp4",
    )
    videos = {
        "If5njrlpf7M": "https://www.youtube.com/watch?v=If5njrlpf7M",
        "zmcclip01": "https://cpmedia.azureedge.net/superiorco/clip.mp4",
    }
    fake = Fake()
    fake.exported = {
        "0001-episode": {"kind": "episode", "status": "published", "meeting_id": "If5njrlpf7M"},
        "0002-article": {"kind": "article", "status": "published", "meeting_id": "If5njrlpf7M"},
        "0003-episode": {"kind": "episode", "status": "published", "meeting_id": "zmcclip01"},
        "0004-article": {"kind": "article", "status": "published", "meeting_id": "zmcclip01"},
    }
    episode = fake.episode

    def same_id(argv):
        code = episode(argv)
        if argv[0] in ("assemble", "story"):
            flag = "--item" if argv[0] == "assemble" else "--article"
            meeting_id = json.loads(
                (Path(_opt(argv, flag)) / "item.json").read_text(encoding="utf-8")
            )["meeting_id"]
            Path(_opt(argv, "--out")).write_text(
                json.dumps({"id": "2026-10-26-council", "video_url": videos[meeting_id]}),
                encoding="utf-8",
            )
        return code

    fake.episode = same_id
    run_week(settings, [youtube, mp4], LAST, fake.steps())

    stories = sorted(p.name for p in (site.episodes / "stories").glob("*.json"))
    assert stories == ["zmcclip01.json"]


def test_a_story_published_on_the_desk_reaches_the_site_when_its_meeting_failed(tmp_path):
    """The no-facts branch publishes the story and marks the meeting failed; that published
    story must still be built on the site."""
    from civiccast_brief.weekly.run import publish_site

    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site)
    report = run_week(settings, [COUNCIL_MEETING], LAST, Fake(claims=0).steps())
    assert report.failed == 1
    entry = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))["meetings"][
        COUNCIL_MEETING.key
    ]
    assert entry["status"] == "failed"
    assert "article" in entry["done"]

    published = Fake()
    published.exported = {
        "0001-article": {"kind": "article", "status": "published", "meeting_id": "oWZpzjzjwnE"}
    }
    report = publish_site(settings, published.steps(), published="2026-11-13T15:00:00-07:00")

    assert report.failed == 0, report.lines
    assert (site.episodes / "stories" / "owzpzjzjwne.json").is_file()


def test_a_broken_transcript_json_does_not_stop_the_publish(tmp_path):
    """A failed meeting can leave a half-written transcript.json. Reading the run folders must
    skip that entry, not raise and end the publish before the site is built."""
    from civiccast_brief.weekly.run import publish_site

    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site)
    run_week(settings, [COUNCIL_MEETING], LAST, Fake().steps())
    folder = next(settings.work.glob("2026-11-03-*"))
    (folder / "transcript.json").write_text('{"video_id": "oWZ', encoding="utf-8")  # truncated

    published = Fake()
    published.exported = {
        "0001-article": {"kind": "article", "status": "published", "meeting_id": "oWZpzjzjwnE"}
    }
    report = publish_site(settings, published.steps(), published="2026-11-13T15:00:00-07:00")

    assert report.failed == 0, report.lines
    assert any("no run of it is in this work folder" in line for line in report.lines)
    # The publish went on to the end: nothing published is left to build, so it says so.
    assert "site: not built: no episode is published yet; approve items on the desk" in report.lines


def test_no_fallback_engine_means_no_flag_on_the_audio_step(tmp_path):
    site = Site(
        episodes=tmp_path / "site-in",
        media=tmp_path / "media",
        out=tmp_path / "site",
        base_url="https://longmont.civiccastbrief.org",
        media_base_url="https://media.example.org",
        slug="longmont",
        audio_engine="gemini",
    )
    settings = _settings(tmp_path, site=site)
    fake = Fake()
    fake.exported = {
        "0001-episode": {
            "kind": "episode",
            "status": "published",
            "meeting_id": "oWZpzjzjwnE",
            "content_hash": "a" * 64,
            "script": "[S1] hi\n",
        }
    }
    run_week(settings, [COUNCIL_MEETING], LAST, fake.steps(), published="2026-11-10T09:00:00-07:00")

    audio = next(argv for step, argv in fake.calls if step == "audio")
    assert "--fallback-engine" not in audio


def test_limit_runs_only_the_newest_runnable_meeting_and_skips_the_roundup(tmp_path):
    fake = Fake()
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))
    cancelled = Found(
        PZ, date(2026, 11, 7), "Cancelled Meeting", "p", "CCCCCCCCCCC", reason="cancelled"
    )

    report = run_week(
        settings, [COUNCIL_MEETING, PZ_MEETING, cancelled], LAST, fake.steps(), limit=1
    )

    assert report.failed == 0
    assert [_positional(argv) for step, argv in fake.calls if step == "meeting"] == ["PZPZPZPZPZ1"]
    assert "roundup: skipped (--limit)" in report.lines
    assert not any(line.startswith("roundup: not made") for line in report.lines)
    state = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    assert "youtube:oWZpzjzjwnE" not in state["meetings"]
    assert "youtube:CCCCCCCCCCC" not in state["meetings"]


def test_limit_counts_only_meetings_not_done_and_without_a_reason(tmp_path):
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))
    run_week(settings, [PZ_MEETING], LAST, Fake().steps())
    cancelled = Found(
        PZ, date(2026, 11, 7), "Cancelled Meeting", "p", "CCCCCCCCCCC", reason="cancelled"
    )

    fake = Fake()
    report = run_week(
        settings,
        [COUNCIL_MEETING, PZ_MEETING, cancelled],
        LAST,
        fake.steps(),
        limit=1,
    )

    assert [_positional(argv) for step, argv in fake.calls if step == "meeting"] == ["oWZpzjzjwnE"]
    assert "2026-11-05 Planning and Zoning Commission: done in an earlier run" not in report.lines
    assert "roundup: skipped (--limit)" in report.lines


OLDER_MEETING = Found(
    COUNCIL, date(2026, 11, 1), "City Council Special Session", "p", "OLDEROLDER1"
)


class NewestNotYetFake(Fake):
    """The newest meeting's video has no captions yet; the others run normally."""

    def meeting(self, argv):
        if _positional(argv) == "PZPZPZPZPZ1":
            self.calls.append(("meeting", list(argv)))
            return 4
        return super().meeting(argv)


def test_limit_goes_on_to_the_next_newest_when_the_captions_are_not_posted_yet(tmp_path):
    fake = NewestNotYetFake()
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))
    report = run_week(
        settings,
        [COUNCIL_MEETING, OLDER_MEETING, PZ_MEETING],
        LAST,
        fake.steps(),
        limit=1,
    )

    assert report.failed == 0
    assert [_positional(argv) for step, argv in fake.calls if step == "meeting"] == [
        "PZPZPZPZPZ1",
        "oWZpzjzjwnE",
    ]
    state = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    assert state["meetings"]["youtube:PZPZPZPZPZ1"]["status"] == "waiting"
    assert state["meetings"]["youtube:oWZpzjzjwnE"]["status"] == "done"
    # The older meeting was never tried, so it is not recorded in the state.
    assert "youtube:OLDEROLDER1" not in state["meetings"]
    assert "roundup: skipped (--limit)" in report.lines


class NewestFailsFake(Fake):
    """The newest meeting's meeting step fails; nothing after it should be tried."""

    def meeting(self, argv):
        if _positional(argv) == "PZPZPZPZPZ1":
            self.calls.append(("meeting", list(argv)))
            return 1
        return super().meeting(argv)


def test_limit_stops_at_a_failure_because_a_failure_counts(tmp_path):
    fake = NewestFailsFake()
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))
    report = run_week(
        settings,
        [COUNCIL_MEETING, OLDER_MEETING, PZ_MEETING],
        LAST,
        fake.steps(),
        limit=1,
    )

    assert report.failed == 1
    assert [_positional(argv) for step, argv in fake.calls if step == "meeting"] == ["PZPZPZPZPZ1"]
    state = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    assert state["meetings"]["youtube:PZPZPZPZPZ1"]["status"] == "failed"
    assert "youtube:oWZpzjzjwnE" not in state["meetings"]
    assert "youtube:OLDEROLDER1" not in state["meetings"]


def test_without_limit_every_meeting_and_the_roundup_run_as_before(tmp_path):
    fake = Fake()
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))

    report = run_week(settings, [PZ_MEETING, COUNCIL_MEETING], LAST, fake.steps())

    assert [_positional(argv) for step, argv in fake.calls if step == "meeting"] == [
        "PZPZPZPZPZ1",
        "oWZpzjzjwnE",
    ]
    assert "roundup: skipped (--limit)" not in report.lines
    assert any(line.startswith("roundup:") and "skipped" not in line for line in report.lines)


def _published_episode(tmp_path, **site_kw):
    site = Site(
        episodes=tmp_path / "site-in",
        media=tmp_path / "media",
        out=tmp_path / "site",
        base_url="https://longmont.civiccastbrief.org",
        media_base_url="https://media.example.org",
        slug="longmont",
        **site_kw,
    )
    settings = _settings(tmp_path, site=site)
    fake = Fake()
    fake.exported = {
        "0001-episode": {
            "kind": "episode",
            "status": "published",
            "meeting_id": "oWZpzjzjwnE",
            "content_hash": "a" * 64,
            "script": "[S1] hi\n",
        }
    }
    run_week(settings, [COUNCIL_MEETING], LAST, fake.steps(), published="2026-11-10T09:00:00-07:00")
    audio = next(argv for step, argv in fake.calls if step == "audio")
    return settings, audio


def test_the_voices_file_fills_in_the_engine_and_writes_the_audio_config(tmp_path):
    spoken = tmp_path / "voices.json"
    spoken.write_text(
        json.dumps(
            {
                "engine": "gemini",
                "fallback_engine": "lfm3",
                "audio": {"gemini": {"voice_s2": "Puck"}},
            }
        ),
        encoding="utf-8",
    )
    settings, audio = _published_episode(tmp_path, voices=spoken)

    assert _opt(audio, "--engine") == "gemini"
    assert _opt(audio, "--fallback-engine") == "lfm3"
    config = Path(_opt(audio, "--config"))
    assert config == settings.work / "audio-config.json"
    assert json.loads(config.read_text(encoding="utf-8")) == {"gemini": {"voice_s2": "Puck"}}


def test_the_audio_engine_flags_win_over_the_voices_file(tmp_path):
    spoken = tmp_path / "voices.json"
    spoken.write_text(
        json.dumps({"engine": "gemini", "fallback_engine": "lfm3", "audio": {}}),
        encoding="utf-8",
    )
    _, audio = _published_episode(
        tmp_path,
        voices=spoken,
        audio_engine="dia2",
        audio_fallback_engine="chatterbox",
    )

    assert _opt(audio, "--engine") == "dia2"
    assert _opt(audio, "--fallback-engine") == "chatterbox"
    assert "--config" in audio  # the voices file's audio part still applies


def test_no_voices_file_means_the_audio_argv_is_unchanged(tmp_path):
    _, audio = _published_episode(tmp_path, audio_engine="gemini")
    assert audio == [
        audio[0],
        "--out",
        _opt(audio, "--out"),
        "--engine",
        "gemini",
    ]
    assert "--config" not in audio and "--fallback-engine" not in audio
    assert not (tmp_path / "work" / "audio-config.json").exists()


def test_a_broken_voices_file_fails_the_site_steps_instead_of_using_defaults(tmp_path):
    spoken = tmp_path / "voices.json"
    spoken.write_text(json.dumps({"engine": "fake"}), encoding="utf-8")
    site = Site(
        episodes=tmp_path / "site-in",
        media=tmp_path / "media",
        out=tmp_path / "site",
        base_url="https://longmont.civiccastbrief.org",
        media_base_url="https://media.example.org",
        slug="longmont",
        voices=spoken,
    )
    settings = _settings(tmp_path, site=site)
    fake = Fake()
    fake.exported = {
        "0001-episode": {
            "kind": "episode",
            "status": "published",
            "meeting_id": "oWZpzjzjwnE",
            "content_hash": "a" * 64,
            "script": "[S1] hi\n",
        }
    }
    report = run_week(
        settings, [COUNCIL_MEETING], LAST, fake.steps(), published="2026-11-10T09:00:00-07:00"
    )
    assert report.failed
    assert any("voices:" in line for line in report.lines)
    assert "audio" not in [step for step, _ in fake.calls]


OLD_MEDIA = "http://localhost:8800/x/media"


def _rebase_setup(tmp_path, names=("ep-1.mp3", "ep-1-chapters.json", "ep-1.vtt")):
    """An episode file pointing at the old media address, and the files its links name."""
    media = tmp_path / "media"
    media.mkdir()
    for name in names:
        (media / name).write_text("x", encoding="utf-8")
    data = {
        "id": "ep-1",
        "title": "A meeting",
        "audio": {"url": f"{OLD_MEDIA}/ep-1.mp3", "duration": 12},
        "chapters_url": f"{OLD_MEDIA}/ep-1-chapters.json",
        "vtt_url": f"{OLD_MEDIA}/ep-1.vtt",
    }
    site_file = tmp_path / "ep-1.json"
    site_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return site_file, media, data


def test_rebase_media_moves_every_link_to_the_current_address(tmp_path):
    site_file, media, before = _rebase_setup(tmp_path)

    log = _rebase_media(site_file, media, "https://media.example.org/x")

    after = json.loads(site_file.read_text(encoding="utf-8"))
    assert after["audio"]["url"] == "https://media.example.org/x/ep-1.mp3"
    assert after["chapters_url"] == "https://media.example.org/x/ep-1-chapters.json"
    assert after["vtt_url"] == "https://media.example.org/x/ep-1.vtt"
    assert after["audio"]["duration"] == before["audio"]["duration"]
    assert after["title"] == before["title"]
    assert log == [("ep-1: media links moved to https://media.example.org/x", False)]


def test_rebase_media_leaves_a_link_whose_file_is_not_in_the_media_folder(tmp_path):
    site_file, media, _ = _rebase_setup(tmp_path, names=("ep-1.mp3", "ep-1-chapters.json"))

    _rebase_media(site_file, media, "https://media.example.org/x")

    after = json.loads(site_file.read_text(encoding="utf-8"))
    assert after["audio"]["url"] == "https://media.example.org/x/ep-1.mp3"
    assert after["chapters_url"] == "https://media.example.org/x/ep-1-chapters.json"
    assert after["vtt_url"] == f"{OLD_MEDIA}/ep-1.vtt"


def test_rebase_media_leaves_a_file_already_on_the_current_address_alone(tmp_path):
    site_file, media, _ = _rebase_setup(tmp_path)
    data = json.loads(site_file.read_text(encoding="utf-8"))
    data["audio"]["url"] = "https://media.example.org/x/ep-1.mp3"
    data["chapters_url"] = "https://media.example.org/x/ep-1-chapters.json"
    data["vtt_url"] = "https://media.example.org/x/ep-1.vtt"
    text = json.dumps(data, indent=2) + "\n"
    site_file.write_text(text, encoding="utf-8", newline="\n")

    log = _rebase_media(site_file, media, "https://media.example.org/x")

    assert log == []
    assert site_file.read_bytes() == text.encode("utf-8")


def test_rebase_media_takes_a_trailing_slash_on_the_address_without_a_double_slash(tmp_path):
    site_file, media, _ = _rebase_setup(tmp_path, names=("ep-1.mp3",))

    _rebase_media(site_file, media, "https://media.example.org/x/")

    after = json.loads(site_file.read_text(encoding="utf-8"))
    assert after["audio"]["url"] == "https://media.example.org/x/ep-1.mp3"


def test_rebase_media_leaves_a_file_that_is_not_json_alone(tmp_path):
    site_file = tmp_path / "ep-1.json"
    site_file.write_text("not json", encoding="utf-8")
    media = tmp_path / "media"
    media.mkdir()
    (media / "ep-1.mp3").write_text("x", encoding="utf-8")

    assert _rebase_media(site_file, media, "https://media.example.org/x") == []
    assert site_file.read_text(encoding="utf-8") == "not json"


def test_publishing_again_moves_a_built_episodes_links_to_the_new_media_address(tmp_path):
    site = Site(
        episodes=tmp_path / "site-in",
        media=tmp_path / "media",
        out=tmp_path / "site",
        base_url="https://longmont.civiccastbrief.org",
        media_base_url=OLD_MEDIA,
        slug="longmont",
    )
    settings = _settings(tmp_path, site=site)
    fake = Fake()
    fake.exported = {
        "0001-episode": {"kind": "episode", "status": "published", "meeting_id": "oWZpzjzjwnE"},
    }
    run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())
    built_file = site.episodes / "ep-oWZpzjzjwnE.json"
    data = json.loads(built_file.read_text(encoding="utf-8"))
    data["audio"] = {"url": f"{OLD_MEDIA}/ep-oWZpzjzjwnE.mp3"}
    built_file.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    for name in ("ep-oWZpzjzjwnE.mp3", "ep-oWZpzjzjwnE-chapters.json", "ep-oWZpzjzjwnE.vtt"):
        (site.media / name).write_text("x", encoding="utf-8")

    # The Website step changes the city's media address, and the same desk is published again.
    moved = Site(
        episodes=site.episodes,
        media=site.media,
        out=site.out,
        base_url=site.base_url,
        media_base_url="https://media.example.org/test/longmont",
        slug="longmont",
    )
    rerun = Fake()
    rerun.exported = fake.exported
    run_week(replace(settings, site=moved), [COUNCIL_MEETING], LAST, rerun.steps())

    after = json.loads(built_file.read_text(encoding="utf-8"))
    assert after["audio"]["url"] == "https://media.example.org/test/longmont/ep-oWZpzjzjwnE.mp3"
    # Nothing was built again.
    assert "episode" not in [step for step, argv in rerun.calls if argv[0] != "names"]


class MovingClock:
    """A clock that moves on by a fixed step each time a meeting is run."""

    def __init__(self, minutes=240):
        self.now = 0.0
        self.step = minutes * 60

    def __call__(self):
        return self.now


class MeetingAdvancesClock(Fake):
    def __init__(self, clock):
        super().__init__()
        self.clock = clock

    def meeting(self, argv):
        result = super().meeting(argv)
        self.clock.now += self.clock.step
        return result


def test_a_run_starts_no_meeting_after_its_time_budget(tmp_path):
    clock = MovingClock(minutes=240)
    fake = MeetingAdvancesClock(clock)
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))

    report = run_week(
        settings,
        [COUNCIL_MEETING, PZ_MEETING, OLDER_MEETING],
        LAST,
        fake.steps(),
        time_budget_s=6 * 3600,
        clock=clock,
    )

    assert report.failed == 0
    assert [_positional(argv) for step, argv in fake.calls if step == "meeting"] == [
        "oWZpzjzjwnE",
        "PZPZPZPZPZ1",
    ]
    assert (
        "2026-11-01 City Council Special Session: not started: the run's 6-hour time budget "
        "is used; it runs next week" in report.lines
    )
    state = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    assert state["meetings"]["youtube:oWZpzjzjwnE"]["status"] == "done"
    assert state["meetings"]["youtube:PZPZPZPZPZ1"]["status"] == "done"
    # Still owed: it is tried again even when its date has left the next run's window.
    assert state["meetings"]["youtube:OLDEROLDER1"]["status"] == "waiting"
    assert any(line.startswith("roundup:") for line in report.lines)


def test_with_no_time_budget_every_meeting_runs(tmp_path):
    clock = MovingClock(minutes=240)
    fake = MeetingAdvancesClock(clock)
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))

    report = run_week(
        settings,
        [COUNCIL_MEETING, PZ_MEETING, OLDER_MEETING],
        LAST,
        fake.steps(),
        time_budget_s=None,
        clock=clock,
    )

    assert report.failed == 0
    assert [_positional(argv) for step, argv in fake.calls if step == "meeting"] == [
        "oWZpzjzjwnE",
        "PZPZPZPZPZ1",
        "OLDEROLDER1",
    ]
    assert not any("time budget" in line for line in report.lines)


class StepClock:
    """A clock that answers one fixed time per read."""

    def __init__(self, *values):
        self.values = iter(values)

    def __call__(self):
        return next(self.values)


def test_a_meeting_done_or_with_a_reason_is_reported_after_the_budget_is_used(tmp_path):
    clock = StepClock(0, 7 * 3600)
    fake = Fake()
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))
    run_week(settings, [COUNCIL_MEETING], LAST, Fake().steps())
    cancelled = Found(
        PZ, date(2026, 11, 7), "Cancelled Meeting", "p", "CCCCCCCCCCC", reason="cancelled"
    )

    report = run_week(
        settings,
        [COUNCIL_MEETING, cancelled, PZ_MEETING],
        LAST,
        fake.steps(),
        time_budget_s=6 * 3600,
        clock=clock,
    )

    assert "2026-11-03 City Council Regular Session: done in an earlier run" in report.lines
    assert "2026-11-07 Cancelled Meeting: not run: cancelled" in report.lines
    assert [_positional(argv) for step, argv in fake.calls if step == "meeting"] == []
    assert (
        "2026-11-05 Planning and Zoning Commission: not started: the run's 6-hour time budget "
        "is used; it runs next week" in report.lines
    )


def test_an_ended_task_stops_the_run_before_the_next_meeting(tmp_path):
    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site, rosters=(COUNCIL, PZ))
    fake = Fake()
    answers = iter([True, False])

    def parent_check():
        return next(answers)

    report = run_week(
        settings,
        [COUNCIL_MEETING, PZ_MEETING],
        LAST,
        fake.steps(),
        parent_check=parent_check,
    )

    assert report.failed == 1
    assert [_positional(argv) for step, argv in fake.calls if step == "meeting"] == ["oWZpzjzjwnE"]
    assert (
        "stopped: the task that started this run has ended (Windows may have stopped it at "
        "its time limit); nothing more was started" in report.lines
    )
    assert not any(line.startswith("roundup:") for line in report.lines)
    assert not any(step == "site" for step, _ in fake.calls)
    state = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    assert state["meetings"]["youtube:oWZpzjzjwnE"]["status"] == "done"
    assert state["meetings"]["youtube:PZPZPZPZPZ1"]["status"] == "waiting"


def test_an_ended_task_stops_the_run_before_the_publish(tmp_path):
    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site, rosters=(COUNCIL, PZ))
    fake = Fake()
    answers = iter([True, True, False])

    def parent_check():
        return next(answers)

    report = run_week(
        settings,
        [COUNCIL_MEETING, PZ_MEETING],
        LAST,
        fake.steps(),
        parent_check=parent_check,
    )

    assert report.failed == 1
    assert [_positional(argv) for step, argv in fake.calls if step == "meeting"] == [
        "oWZpzjzjwnE",
        "PZPZPZPZPZ1",
    ]
    assert not any(step == "site" for step, _ in fake.calls)
    assert "stopped: the task that started this run has ended" in " ".join(report.lines)


def test_parent_alive_sees_this_process(tmp_path):
    from civiccast_brief.speech.windows_process import parent_alive

    assert parent_alive(os.getpid()) is True


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process handles")
def test_parent_alive_sees_a_finished_child_as_gone():
    from civiccast_brief.speech.windows_process import parent_alive

    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    assert parent_alive(child.pid) is False


def test_weekly_vimeo_capture_receives_media_and_stable_watch_page(tmp_path):
    body = "Board of Education"
    settings = _settings(tmp_path, rosters=(COUNCIL, body))
    media = "https://vod-adaptive-ak.vimeocdn.com/exp=123/playlist.m3u8"
    watch = "https://vimeo.com/1251412192"
    meeting = Found(
        body,
        LAST,
        "Board of Education Study Session",
        "vimeo:svvsd",
        "vimeo-svvsd-1251412192",
        media_url=media,
        captions_url="https://captions.example.test/1251412192.vtt",
        video_url=watch,
    )
    fake = Fake()
    report = run_week(settings, [meeting], LAST, steps=fake.steps(), limit=1)
    assert report.failed == 0
    (argv,) = (argv for step, argv in fake.calls if step == "meeting")
    assert _opt(argv, "--media-url") == media
    assert _opt(argv, "--captions-url") == meeting.captions_url
    assert _opt(argv, "--video-url") == watch


class _RefusingFake(Fake):
    """``episode assemble`` refuses the story, or everything when ``broken``."""

    refuse = True
    broken = False

    def episode(self, argv):
        if argv[0] == "assemble" and (self.broken or (self.refuse and "--article" in argv)):
            self.calls.append(("episode", list(argv)))
            return 1
        return super().episode(argv)


def _assembles(fake):
    return [a for step, a in fake.calls if step == "episode" and a[0] == "assemble"]


def _refused_run(tmp_path, *, article=True, broken=False):
    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site)
    fake = _RefusingFake()
    fake.broken = broken
    meeting_id = "oWZpzjzjwnE"
    fake.exported = {
        "0001-episode": {"kind": "episode", "status": "published", "meeting_id": meeting_id},
    }
    if article:
        fake.exported["0002-article"] = {
            "kind": "article",
            "status": "published",
            "meeting_id": meeting_id,
            "content_hash": "refused",
        }
    report = run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())
    return site, settings, fake, report


MISSING_LINE = (
    "oWZpzjzjwnE: the episode is on the site without its story, "
    "because the step that adds the story failed"
)


def _refused_run(tmp_path, *, article=True, broken=False):
    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site)
    fake = _RefusingFake()
    fake.broken = broken
    meeting_id = "oWZpzjzjwnE"
    fake.exported = {
        "0001-episode": {"kind": "episode", "status": "published", "meeting_id": meeting_id},
    }
    if article:
        fake.exported["0002-article"] = {
            "kind": "article",
            "status": "published",
            "meeting_id": meeting_id,
            "content_hash": "refused",
        }
    report = run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())
    return site, settings, fake, report


def test_the_audio_reaches_the_site_when_its_story_is_refused(tmp_path):
    """Lafayette, Dec 24 2026: a refused story also kept the finished audio off the site."""
    site, _, fake, report = _refused_run(tmp_path)

    first, second = _assembles(fake)
    assert "--article" in first and "--article" not in second
    assert (site.episodes / "ep-oWZpzjzjwnE.json").is_file()
    assert (site.media / "ep-oWZpzjzjwnE.mp3").is_file()
    assert MISSING_LINE in report.lines
    assert report.failed >= 1


def test_an_episode_that_fails_with_and_without_its_story_is_not_built(tmp_path):
    site, _, fake, report = _refused_run(tmp_path, broken=True)

    assert len(_assembles(fake)) == 2
    assert not (site.episodes / "ep-oWZpzjzjwnE.json").exists()
    assert list(site.media.iterdir()) == []
    assert "oWZpzjzjwnE: episode assemble failed" in report.lines
    assert MISSING_LINE not in report.lines


def test_an_assemble_failure_with_no_story_is_tried_once(tmp_path):
    _, _, fake, report = _refused_run(tmp_path, article=False, broken=True)

    assert len(_assembles(fake)) == 1
    assert "oWZpzjzjwnE: episode assemble failed" in report.lines


def _next_run(settings, exported, *, refuse):
    fake = _RefusingFake()
    fake.refuse = refuse
    fake.exported = exported
    return fake, run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())


def test_a_story_that_failed_once_is_added_by_the_next_healthy_run(tmp_path):
    _, settings, first, _ = _refused_run(tmp_path)

    healthy, report = _next_run(settings, first.exported, refuse=False)

    (assemble,) = _assembles(healthy)
    assert "--article" in assemble
    assert MISSING_LINE not in report.lines
    after, _ = _next_run(settings, first.exported, refuse=False)
    assert _assembles(after) == []


def test_a_story_still_refused_is_reported_again_and_the_site_is_left_alone(tmp_path):
    site, settings, first, _ = _refused_run(tmp_path)
    built = site.episodes / "ep-oWZpzjzjwnE.json"
    built.write_text('{"id": "ep-oWZpzjzjwnE", "published": "first"}', encoding="utf-8")
    before = built.read_bytes()

    again, report = _next_run(settings, first.exported, refuse=True)

    (assemble,) = _assembles(again)
    assert "--article" in assemble
    assert built.read_bytes() == before
    assert ("episode", "names") in again.names()
    assert MISSING_LINE in report.lines
    assert report.failed >= 1


def test_a_rebuild_while_the_story_is_held_still_adds_it_once_published(tmp_path):
    _, settings, first, _ = _refused_run(tmp_path)
    exported = dict(first.exported)
    exported["0001-episode"] = {**exported["0001-episode"], "content_hash": "redrafted"}
    # The export lists only published items: a held story is not in it.
    held = {name: meta for name, meta in exported.items() if meta["kind"] != "article"}

    rebuild, _ = _next_run(settings, held, refuse=False)
    (assemble,) = _assembles(rebuild)
    assert "--article" not in assemble

    published, _ = _next_run(settings, exported, refuse=False)
    (assemble,) = _assembles(published)
    assert "--article" in assemble


class LeavesOut(Fake):
    """A site build that cannot use the story."""

    def site(self, argv):
        said = {"stories/owzpzjzjwne.json": "claim text is longer than 1000"}
        Path(_opt(argv, "--left-out")).write_text(json.dumps(said), encoding="utf-8")
        return super().site(argv)


def test_a_published_story_the_site_cannot_use_is_named_and_off_the_site(tmp_path):
    from civiccast_brief.weekly.run import State, in_build, publish_site

    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site)
    run_week(settings, [COUNCIL_MEETING], LAST, Fake().steps())
    fake = LeavesOut()
    fake.exported = {
        "0001-article": {"kind": "article", "status": "published", "meeting_id": "oWZpzjzjwnE"}
    }
    report = publish_site(settings, fake.steps(), published="2026-11-13T15:00:00-07:00")

    assert report.site_built
    assert report.problems == [
        "oWZpzjzjwnE: its story is not on the site: claim text is longer than 1000"
    ]
    state = State(settings.work / STATE_NAME, publishing=True)
    assert in_build(state, site, "article", "oWZpzjzjwnE") is None
    # A run that can use it puts it back.
    fixed = Fake()
    fixed.exported = fake.exported
    assert publish_site(settings, fixed.steps()).failed == 0
    assert (site.episodes / "stories" / "owzpzjzjwne.json").is_file()


def test_a_script_that_fails_does_not_hold_the_story_and_is_tried_again(tmp_path):
    settings = _settings(tmp_path)
    fake = Fake(fail={"write": 2, "repair": 1})
    report = run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())
    assert report.failed == 1
    assert report.lines[0].endswith("failed: script repair failed")
    assert ("article", "stage") in fake.names()
    assert ("episode", "stage") not in fake.names()

    rerun = Fake()
    assert run_week(settings, [COUNCIL_MEETING], LAST, rerun.steps()).failed == 0
    assert rerun.names() == [("script", "write"), ("episode", "stage")]


def test_a_roundup_whose_script_fails_still_has_its_story_and_says_where_it_is(tmp_path):
    site = _site(tmp_path)
    settings = _settings(tmp_path, site=site, rosters=(COUNCIL, PZ))

    class NoRoundupScript(Fake):
        def script(self, argv):
            code = super().script(argv)
            return (
                1
                if argv[0] != "roundup" and "2026-11-10-roundup" in _opt(argv, "--recap")
                else code
            )

    fake = NoRoundupScript()
    roundup_id = "roundup November 3, 2026 and November 5, 2026"
    fake.exported = {
        "0001-article": {"kind": "article", "status": "published", "meeting_id": roundup_id}
    }
    report = run_week(settings, [PZ_MEETING, COUNCIL_MEETING], LAST, fake.steps())
    assert "roundup: failed: script repair failed" in report.lines
    assert any(s == "article" and a[0] == "from-stories" for s, a in fake.calls)
    assert any(
        line.startswith(f"{roundup_id}: ") and "waits for its episode" in line
        for line in report.lines
    )


@pytest.mark.parametrize("code", [0, 1])
def test_a_recording_with_less_sound_than_its_length_is_in_the_report(tmp_path, code):
    from dataclasses import replace

    fake = Fake()
    short = "30 min of sound for a recording of 60 min; the source has no more"

    def meeting(argv):
        audio = Path(_opt(argv, "--out")) / "raw" / "audio"
        audio.mkdir(parents=True)
        (audio / "9.short.txt").write_text(short, encoding="utf-8")
        return code or fake.meeting(argv)

    steps = replace(fake.steps(), meeting=meeting)
    report = run_week(_settings(tmp_path), [COUNCIL_MEETING], LAST, steps)
    assert f"2026-11-03 City Council Regular Session: AUDIO PROBLEM: {short}" in report.lines
    assert report.failed == code


# ---- Roundups are off unless a run asks for them (Scott, Dec 26 2026).


def test_a_normal_run_makes_no_roundup_and_says_so_plainly(tmp_path):
    on = _settings(tmp_path, rosters=(COUNCIL, PZ))
    settings, fake = Settings(city=on.city, work=on.work, db=on.db), Fake()

    report = run_week(settings, [COUNCIL_MEETING, PZ_MEETING], LAST, fake.steps())

    assert report.failed == 0, report.lines
    assert [line for line in report.lines if "roundup" in line] == ["roundup: off"]
    assert not any(step == "script" and argv[0] == "roundup" for step, argv in fake.calls)
    state = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    assert state["roundups"] == {}


def test_an_old_failed_roundup_is_left_alone_and_fails_nothing(tmp_path):
    on, path, before = _failed_roundup(tmp_path)
    settings, fake = Settings(city=on.city, work=on.work, db=on.db), Fake()

    report = run_week(settings, [], date(2026, 11, 17), fake.steps())

    assert report.failed == 0, report.lines
    assert fake.calls == []
    assert "roundup: off" in report.lines
    state = json.loads(path.read_text(encoding="utf-8"))
    assert state["roundups"][LAST.isoformat()] == before


def test_the_weekly_run_lets_a_youtube_video_without_captions_be_transcribed(tmp_path):
    fake = Fake()
    run_week(_settings(tmp_path), [COUNCIL_MEETING], LAST, fake.steps())
    assert "--transcribe-uncaptioned" in fake.calls[0][1]


# ---- Podcasts are off unless a run asks for them (Scott, Dec 26 2026).

PODCAST_STEPS = {("script", "write"), ("script", "check"), ("script", "repair")}


def _no_audio(tmp_path, **kw):
    return replace(_settings(tmp_path, **kw), audio=False, roundups=False)


def _saved(settings):
    return json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))


def _podcast(fake):
    return [n for n in fake.names() if n in PODCAST_STEPS or n[0] == "episode"]


@pytest.mark.parametrize("claims", [1, 0])
def test_a_normal_run_makes_the_story_and_no_podcast(tmp_path, claims):
    settings, fake = _no_audio(tmp_path), Fake(claims=claims)

    report = run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())

    assert report.failed == 0, report.lines
    assert _podcast(fake) == []
    noted = f"2026-11-03 City Council Regular Session: {NO_FACTS_LINE}"
    assert (noted in report.lines) == (claims == 0)
    assert ("article", "stage") in fake.names()
    [entry] = _saved(settings)["meetings"].values()
    assert entry["status"] == "done"
    assert "article" in entry["done"] and not {"script", "episode"} & set(entry["done"])
    assert _saved(settings)["audio_on"] is False

    # Audio turned on later makes no podcast of a meeting that is done.
    later = Fake()
    report = run_week(replace(settings, audio=True), [COUNCIL_MEETING], LAST, later.steps())
    assert report.failed == 0 and later.calls == []
    assert _saved(settings)["audio_on"] is True


def test_a_story_that_failed_without_audio_is_tried_again_alone(tmp_path):
    settings, fake = _no_audio(tmp_path), Fake(fail={"article": 1})
    assert run_week(settings, [COUNCIL_MEETING], LAST, fake.steps()).failed == 1
    report = run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())
    assert report.failed == 0, report.lines
    assert _podcast(fake) == []
    assert fake.names().count(("article", "skill")) == 2


@pytest.mark.parametrize("listed", [True, False])
@pytest.mark.parametrize("claims", [1, 0])
def test_a_meeting_that_lacked_only_its_podcast_is_done(tmp_path, listed, claims):
    settings = _no_audio(tmp_path)
    first = Fake(fail={"write": 9, "repair": 9}, claims=claims)
    with_audio = replace(settings, audio=True)
    assert run_week(with_audio, [COUNCIL_MEETING], LAST, first.steps()).failed == 1
    [entry] = _saved(settings)["meetings"].values()
    assert entry["status"] == "failed" and "article" in entry["done"]

    fake = Fake()
    # A run of one meeting finds nothing to do, and settles nothing.
    assert run_week(settings, [COUNCIL_MEETING], LAST, fake.steps(), limit=1).failed == 0
    assert next(iter(_saved(settings)["meetings"].values()))["status"] == "failed"
    # Long after the days to retry it are over, it is not given up on either.
    last = LAST if listed else date(2027, 2, 1)
    report = run_week(settings, [COUNCIL_MEETING] if listed else [], last, fake.steps())
    assert report.failed == 0, report.lines
    assert fake.calls == []
    [entry] = _saved(settings)["meetings"].values()
    assert (entry["status"], entry["error"]) == ("done", "")
    assert not {"script", "episode"} & set(entry["done"])


@pytest.mark.parametrize("redo", [True, False])
def test_a_run_of_one_meeting_turns_podcasts_on_and_never_off(tmp_path, redo):
    settings = _no_audio(tmp_path)
    run_week(settings, [] if not redo else [COUNCIL_MEETING], LAST, Fake().steps())
    assert _saved(settings)["audio_on"] is False
    one = replace(settings, redo=(COUNCIL_MEETING.video,)) if redo else settings
    limit = None if redo else 1

    failing = Fake(fail={"episode": 9})
    with_audio = replace(one, audio=True)
    report = run_week(with_audio, [COUNCIL_MEETING], LAST, failing.steps(), limit=limit)
    assert report.failed == 1, report.lines
    assert _saved(settings)["audio_on"] is True

    run_week(one, [COUNCIL_MEETING], LAST, Fake().steps(), limit=limit)
    assert _saved(settings)["audio_on"] is True
    run_week(settings, [COUNCIL_MEETING], LAST, Fake().steps())
    assert _saved(settings)["audio_on"] is False


def test_a_roundup_without_audio_is_refused(tmp_path):
    with pytest.raises(ValueError, match="--roundups needs --audio"):
        run_week(replace(_settings(tmp_path), audio=False), [], LAST, Fake().steps())


# ---- The podcast is made from the published story.


class StoryIs(Fake):
    """The story step leaves the story on the desk as ``then`` does to it."""

    def __init__(self, then, **kw):
        super().__init__(**kw)
        self.then = then

    def _story_on_desk(self, argv):
        super()._story_on_desk(argv)
        with ReviewStore(_opt(argv, "--db")) as store:
            self.then(store, store.item_for(COUNCIL_MEETING.video, "article").id)


def _edit_story(settings, text):
    with ReviewStore(settings.db) as store:
        item = store.item_for(COUNCIL_MEETING.video, "article")
        store.update_content(item.id, article={**STORY, "headline": text}, republish=True)


@pytest.mark.parametrize("stop", ["hold", "kill"])
def test_a_story_that_is_not_published_gets_no_podcast_and_the_meeting_is_done(tmp_path, stop):
    settings = _settings(tmp_path)
    fake = StoryIs(lambda store, item: getattr(store, stop)(item))
    report = run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())
    assert report.failed == 0, report.lines
    assert _podcast(fake) == []
    status = {"hold": "held", "kill": "killed"}[stop]
    assert (
        f"2026-11-03 City Council Regular Session: {NO_PODCAST_LINE.format(status)}" in report.lines
    )
    [entry] = _saved(settings)["meetings"].values()
    assert entry["status"] == "done"


def test_a_story_killed_before_the_podcast_is_tried_again_ends_the_retries(tmp_path):
    settings = _settings(tmp_path)
    failing = Fake(fail={"write": 2, "repair": 1})
    assert run_week(settings, [COUNCIL_MEETING], LAST, failing.steps()).failed == 1
    with ReviewStore(settings.db) as store:
        store.kill(store.item_for(COUNCIL_MEETING.video, "article").id)
    rerun = Fake()
    report = run_week(settings, [COUNCIL_MEETING], LAST, rerun.steps())
    assert report.failed == 0 and rerun.calls == []


@pytest.mark.parametrize("old", ["the recap", "the story before an edit"])
def test_a_script_of_another_text_is_never_staged(tmp_path, old):
    settings = _settings(tmp_path)
    failing = Fake(fail={"episode": 1})
    assert run_week(settings, [COUNCIL_MEETING], LAST, failing.steps()).failed == 1
    state = _saved(settings)
    [entry] = state["meetings"].values()
    assert "script" in entry["done"]
    folder = Path(entry["folder"])
    (folder / "script-unchecked.txt").write_text("written", encoding="utf-8")
    if old == "the recap":
        del entry["script_story"]  # as an earlier version saved it
        (settings.work / STATE_NAME).write_text(json.dumps(state), encoding="utf-8")
    else:
        _edit_story(settings, "Edited")

    class NoAnswer(Fake):
        def script(self, argv):
            self.calls.append(("script", list(argv)))
            return 1  # the model gave no script

    report = run_week(settings, [COUNCIL_MEETING], LAST, NoAnswer().steps())
    assert "script write failed (no script was written)" in report.lines[0]
    rerun = Fake()
    assert run_week(settings, [COUNCIL_MEETING], LAST, rerun.steps()).failed == 0
    assert rerun.names() == [("script", "write"), ("episode", "stage")]


def test_a_story_edited_while_its_script_is_written_gets_no_episode_of_the_old_text(tmp_path):
    settings = _settings(tmp_path)

    class Edited(Fake):
        def script(self, argv):
            _edit_story(settings, "Edited")
            return super().script(argv)

    fake = Edited()
    report = run_week(settings, [COUNCIL_MEETING], LAST, fake.steps())
    assert "the story was changed on the desk after its script was written" in report.lines[0]
    assert ("episode", "stage") not in fake.names()
    rerun = Fake()
    assert run_week(settings, [COUNCIL_MEETING], LAST, rerun.steps()).failed == 0
    assert _podcast(rerun) == [("script", "write"), ("episode", "stage")]


def test_a_story_script_that_could_not_be_checked_is_kept_and_checked_with_the_story(tmp_path):
    settings = _settings(tmp_path)

    class NoReader(Fake):
        def script(self, argv):
            return super().script(argv) or 4

    assert run_week(settings, [COUNCIL_MEETING], LAST, NoReader().steps()).failed == 1

    class Reader(Fake):
        def script(self, argv):
            self.calls.append(("script", list(argv)))
            return 0

    rerun = Reader()
    assert run_week(settings, [COUNCIL_MEETING], LAST, rerun.steps()).failed == 0
    assert _podcast(rerun) == [("script", "check"), ("episode", "stage")]
    check = rerun.calls[0][1]
    assert "--ask-again" in check and _opt(check, "--db") == str(settings.db)
    assert _opt(check, "--story").endswith("article.json")


def test_every_script_call_of_a_meeting_has_the_story_and_none_of_a_roundup(tmp_path):
    settings = _settings(tmp_path, rosters=(COUNCIL, PZ))
    fake = Fake(fail={"write": 2})
    run_week(settings, [COUNCIL_MEETING, PZ_MEETING], LAST, fake.steps())
    made = [argv for step, argv in fake.calls if (step, argv[0]) in PODCAST_STEPS]
    made += [argv for step, argv in fake.calls if (step, argv[0]) == ("episode", "stage")]
    roundup = [argv for argv in made if any("-roundup" in part for part in argv)]
    assert len(roundup) == 2 and not any("--story" in argv for argv in roundup)
    assert {argv[0] for argv in made} == {"write", "check", "repair", "stage"}
    assert all("--story" in argv for argv in made if argv not in roundup)


@pytest.mark.parametrize("killed", [True, False])
def test_an_old_failed_episode_is_replaced_and_a_killed_one_is_left(tmp_path, killed):
    settings = _settings(tmp_path)
    with ReviewStore(settings.db) as store:
        old = store.add_item(
            meeting_id=COUNCIL_MEETING.video,
            title="t",
            meeting_date="2026-11-03",
            script="[S1] from the recap\n",
            checks_passed=False,
            auto_publish=True,
        )
        if killed:
            store.kill(old.id)
    fake = Fake()
    assert run_week(settings, [COUNCIL_MEETING], LAST, fake.steps()).failed == 0
    stages = [a for step, a in fake.calls if (step, a[0]) == ("episode", "stage")]
    if killed:
        assert stages == []
    else:
        [stage] = stages
        assert "--redo" in stage and "--recheck" not in stage


class EpisodeOnDesk(Fake):
    """Stages the episode on the real desk, as the real step does. ``after`` ends the run there."""

    def __init__(self, passed=True, after=None, **kw):
        super().__init__(**kw)
        self.passed, self.after = passed, after

    def episode(self, argv):
        if argv[0] != "stage" or "--story" not in argv:
            return super().episode(argv)
        self.calls.append(("episode", list(argv)))
        script = render_txt(load_script(Path(_opt(argv, "--script"))))
        with ReviewStore(_opt(argv, "--db")) as store:
            made = {
                "script": script,
                "story_hash": store.item_for(COUNCIL_MEETING.video, "article").content_hash,
            }
            key = COUNCIL_MEETING.video
            if "--recheck" in argv:
                store.recheck_staged(key, kind="episode", passed=self.passed, report="r", **made)
            elif "--redo" in argv:
                store.replace_staged(key, kind="episode", passed=self.passed, report="r", **made)
            else:
                store.add_item(
                    meeting_id=key, title="t", meeting_date="2026-11-03",
                    checks_passed=self.passed, auto_publish=True, **made,
                )  # fmt: skip
        if self.after:
            raise RuntimeError(self.after)
        return 0 if self.passed else 1


def _episode_and_story(settings):
    """The desk's episode, the story its script was made from, and the story there now."""
    with ReviewStore(settings.db) as store:
        episode = store.item_for(COUNCIL_MEETING.video, "episode")
        story = store.item_for(COUNCIL_MEETING.video, "article")
        return episode, store.script_story(episode.id), story.content_hash


def test_a_run_stopped_after_staging_makes_the_episode_again_when_the_story_was_edited(tmp_path):
    settings = _settings(tmp_path)
    stopped = EpisodeOnDesk(after="the run stopped here")
    assert run_week(settings, [COUNCIL_MEETING], LAST, stopped.steps()).failed == 1
    [entry] = _saved(settings)["meetings"].values()
    audio = Path(entry["folder"]) / "audio"
    audio.mkdir()  # the desk published the episode meanwhile
    _edit_story(settings, "Edited")
    _, made_from, story = _episode_and_story(settings)
    assert made_from != story

    rerun = EpisodeOnDesk()
    assert run_week(settings, [COUNCIL_MEETING], LAST, rerun.steps()).failed == 0
    assert _podcast(rerun) == [("script", "write"), ("episode", "stage")]
    episode, made_from, story = _episode_and_story(settings)
    assert (episode.status, made_from) == ("published", story)
    assert not audio.exists()  # it speaks the old script


@pytest.mark.parametrize("press", ["hold", "kill"])
def test_an_episode_a_person_stopped_is_not_made_again_after_a_story_edit(tmp_path, press):
    settings = _settings(tmp_path)
    stopped = EpisodeOnDesk(after="the run stopped here")
    run_week(settings, [COUNCIL_MEETING], LAST, stopped.steps())
    _edit_story(settings, "Edited")
    with ReviewStore(settings.db) as store:
        getattr(store, press)(store.item_for(COUNCIL_MEETING.video, "episode").id)
    before, _, _ = _episode_and_story(settings)
    rerun = EpisodeOnDesk()
    assert run_week(settings, [COUNCIL_MEETING], LAST, rerun.steps()).failed == 0
    assert ("episode", "stage") not in rerun.names()
    assert _episode_and_story(settings)[0] == before


def test_a_failed_draft_whose_replacement_failed_too_is_tried_again_and_not_called_done(tmp_path):
    settings = _settings(tmp_path)
    for text in ("First", "Edited"):  # the edit makes the second run replace the draft
        failing = EpisodeOnDesk(passed=False)
        assert run_week(settings, [COUNCIL_MEETING], LAST, failing.steps()).failed == 1, text
        _edit_story(settings, "Edited")
    assert "--redo" in failing.calls[-1][1]
    rerun = EpisodeOnDesk()
    assert run_week(settings, [COUNCIL_MEETING], LAST, rerun.steps()).failed == 0
    assert "--recheck" in rerun.calls[-1][1]
    assert _episode_and_story(settings)[0].status == "published"


@pytest.mark.parametrize("stop", ["hold", "kill"])
def test_a_stopped_story_ends_the_retries_of_a_recap_with_no_facts(tmp_path, stop):
    settings = _settings(tmp_path)
    assert run_week(settings, [COUNCIL_MEETING], LAST, Fake(claims=0).steps()).failed == 1
    with ReviewStore(settings.db) as store:
        getattr(store, stop)(store.item_for(COUNCIL_MEETING.video, "article").id)
    report = run_week(settings, [COUNCIL_MEETING], LAST, Fake(claims=0).steps())
    assert report.failed == 0, report.lines
    status = {"hold": "held", "kill": "killed"}[stop]
    assert any(NO_PODCAST_LINE.format(status) in line for line in report.lines)
    rerun = Fake(claims=0)
    assert run_week(settings, [COUNCIL_MEETING], LAST, rerun.steps()).failed == 0
    assert rerun.calls == []
