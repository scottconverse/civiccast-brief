"""The weekly run turns a documents-only meeting into a brief only with --document-briefs."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from civiccast_brief.weekly.find import NO_VIDEO, Found
from civiccast_brief.weekly.run import STATE_NAME, Settings, Steps, run_week

COUNCIL = "City Council"
LAST = date(2026, 11, 12)
DAY = date(2026, 11, 12)


def _opt(argv, name):
    return argv[argv.index(name) + 1]


AGENDA_TEXT = "1. Call to Order\n2. Approval of the November 12, 2026 minutes."
EMAIL_TEXT = (
    "From: JIM KNOPF\nTo: WRAB\nCc: peter.mayer@example.com\n"
    "Subject: Boulder Water Budgets\nDate: Friday, November 6, 2026\n\n"
    "Dear WRAB Members, I support the city's water budgets."
)


def _documents(kind: str, text: str = AGENDA_TEXT):
    def fetch():
        return (
            {
                "format": 1,
                "documents": [
                    {
                        "kind": kind,
                        "url": "https://www.lafayetteco.gov/doc.pdf",
                        "sha256": "x",
                        "pages": [{"page": 1, "text": text}],
                    }
                ],
            },
            [f"{kind}: 1 pages"],
        )

    return fetch


def _meeting(kind: str = "agenda", text: str = AGENDA_TEXT) -> Found:
    return Found(
        COUNCIL,
        DAY,
        "November 12, 2026 Agenda Packet",
        "civicplus:www.lafayetteco.gov",
        documents=_documents(kind, text),
        reason=NO_VIDEO,
    )


class Fake:
    def __init__(self):
        self.calls = []

    def steps(self):
        return Steps(
            meeting=self.meeting,
            script=self.anything,
            episode=self.anything,
            article=self.article,
            review=self.anything,
            audio=self.anything,
            site=self.anything,
        )

    def anything(self, argv):
        self.calls.append((argv[0], list(argv)))
        return 0

    def meeting(self, argv):
        raise AssertionError("a document brief runs no meeting step")

    def article(self, argv):
        self.calls.append((argv[0], list(argv)))
        if argv[0] == "skill":
            out = Path(_opt(argv, "--out"))
            out.with_suffix(".json").write_text(
                json.dumps({"headline": "Agenda", "sections": []}), encoding="utf-8"
            )
            Path(_opt(argv, "--recap")).with_name("story-recap.json").write_text(
                "{}", encoding="utf-8"
            )
        return 0


def _settings(tmp_path) -> Settings:
    city = tmp_path / "city"
    city.mkdir()
    (city / "city.json").write_text(json.dumps({"slug": "lafayette"}), encoding="utf-8")
    return Settings(
        city=city, work=tmp_path / "work", db=tmp_path / "desk.db", document_briefs=True
    )


def test_without_the_flag_a_documents_only_meeting_is_still_not_run(tmp_path):
    fake = Fake()
    settings = _settings(tmp_path)
    settings = Settings(city=settings.city, work=settings.work, db=settings.db)
    report = run_week(settings, [_meeting()], LAST, fake.steps())

    assert any("not run: only the meeting's documents" in line for line in report.lines)
    assert fake.calls == []
    state = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    assert state["meetings"][_meeting().key]["status"] == "not run"


def test_with_the_flag_an_agenda_meeting_is_written_as_a_brief(tmp_path):
    fake = Fake()
    settings = _settings(tmp_path)
    report = run_week(settings, [_meeting()], LAST, fake.steps())

    skill = next(argv for step, argv in fake.calls if step == "skill")
    assert _opt(skill, "--brief") == "agenda"
    assert _opt(skill, "--documents").endswith("documents.json")
    assert any(step == "stage" for step, _ in fake.calls)
    assert any("briefed (From the agenda)" in line for line in report.lines)

    folder = next(settings.work.glob("2026-11-12-city-council-*"))
    assert (folder / "documents.json").is_file()
    assert (folder / "recap.json").is_file()
    assert (folder / "transcript.json").is_file()
    state = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    entry = state["meetings"][_meeting().key]
    assert entry["status"] == "done"
    assert entry["brief"] == "agenda"


def test_a_correspondence_only_meeting_is_skipped_with_its_reason(tmp_path):
    fake = Fake()
    settings = _settings(tmp_path)
    report = run_week(settings, [_meeting("agenda", EMAIL_TEXT)], LAST, fake.steps())

    assert fake.calls == []
    assert any("not run: the only documents are correspondence" in line for line in report.lines), (
        report.lines
    )
    state = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    entry = state["meetings"][_meeting().key]
    assert entry["status"] == "not run"
    assert "correspondence" in entry["error"]


def test_a_document_with_no_agenda_items_is_skipped(tmp_path):
    fake = Fake()
    settings = _settings(tmp_path)
    prose = "The council discussed the budget at length and heard from residents."
    report = run_week(settings, [_meeting("agenda", prose)], LAST, fake.steps())

    assert fake.calls == []
    assert any("not run: the documents list no agenda items" in line for line in report.lines), (
        report.lines
    )
    state = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    assert state["meetings"][_meeting().key]["status"] == "not run"


def test_an_unreadable_meeting_is_noted_while_the_rest_of_the_run_succeeds(tmp_path):
    url = "https://www.townoflyons.com/AgendaCenter/ViewFile/Agenda/_12142026-2893"

    def documents():
        return (
            {"format": 1, "documents": []},
            [
                f"NOTE: agenda: not read: {url} is a legacy Office file (OLE .doc or .msg) that cannot be read"
            ],
        )

    unreadable = Found(
        COUNCIL,
        DAY,
        "December 14, 2026 Regular Meeting",
        "civicplus:www.townoflyons.com",
        documents=documents,
        reason=NO_VIDEO,
    )
    readable = _meeting()
    fake = Fake()
    settings = _settings(tmp_path)
    report = run_week(settings, [unreadable, readable], LAST, fake.steps())

    assert report.failed == 0, report.lines
    assert not any("brief failed" in line for line in report.lines), report.lines
    assert any(
        "NOTE: not run: the meeting lists documents but none could be read" in line
        for line in report.lines
    ), report.lines
    assert any("NOTE: agenda: not read:" in line for line in report.lines), report.lines
    assert any("briefed (From the agenda)" in line for line in report.lines), report.lines
    assert any(step == "skill" for step, _ in fake.calls)
    state = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    entry = state["meetings"][unreadable.key]
    assert entry["status"] == "not run"
    assert "none could be read" in entry["error"]
    assert state["meetings"][readable.key]["status"] == "done"


def test_a_meeting_with_minutes_is_a_from_the_minutes_brief(tmp_path):
    fake = Fake()
    settings = _settings(tmp_path)
    report = run_week(settings, [_meeting("minutes")], LAST, fake.steps())

    skill = next(argv for step, argv in fake.calls if step == "skill")
    assert _opt(skill, "--brief") == "minutes"
    assert any("briefed (From the minutes)" in line for line in report.lines)
