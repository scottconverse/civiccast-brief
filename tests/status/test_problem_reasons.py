"""Problem reasons and evidence taken from the run's own records."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from civiccast_brief.review.store import ALWAYS, ReviewStore
from civiccast_brief.station.runner import Schedule, Station
from civiccast_brief.status.app import create_app
from civiccast_brief.status.audience import not_connected
from civiccast_brief.status.cities import CityData, _desk_summary, collect_cities
from civiccast_brief.status.collector import StatusCollector, StatusConfig
from civiccast_brief.status.log_parser import parse_log_lines
from civiccast_brief.status.models import BACKUP_TASK, DESK_TASK, WEEKLY_TASK_PREFIX
from civiccast_brief.status.problems import build_problems
from civiccast_brief.status.tasks import TaskInfo

FIXTURES = Path(__file__).parent / "fixtures" / "real-logs"
NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


class _StaticMachine:
    def collect(self, *, now: datetime | None = None) -> dict[str, Any]:
        del now
        return {"available": True, "disk": {}}


def _install_log(scratch: Path, city: str, filename: str, text: str) -> Path:
    logs = scratch / f"weekly-{city}" / "live" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / filename
    path.write_text(text, encoding="utf-8")
    # These logs are of runs that made roundups.
    state = scratch / f"weekly-{city}" / "runs" / "weekly" / "weekly-state.json"
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps({"meetings": {}, "roundups": {}, "roundups_on": True}), "utf-8")
    return path


def _city(name: str, slug: str, **kw: Any) -> CityData:
    return CityData(
        slug=slug,
        name=name,
        folder=f"C:/fixture/weekly-{slug}",
        folder_exists=True,
        site_url="",
        available=True,
        **kw,
    )


def _healthy_backups() -> dict[str, Any]:
    return {
        "available": True,
        "last_result": {"status": "OK", "at": "2026-12-20T23:01:00-07:00"},
        "age_hours": 1.0,
    }


def _ready_task(name: str) -> TaskInfo:
    return TaskInfo(name=name, installed=True, state="Ready")


def _healthy_tasks(*city_names: str) -> dict[str, TaskInfo]:
    tasks = {DESK_TASK: _ready_task(DESK_TASK), BACKUP_TASK: _ready_task(BACKUP_TASK)}
    for name in city_names:
        task_name = f"{WEEKLY_TASK_PREFIX} ({name})"
        tasks[task_name] = _ready_task(task_name)
    return tasks


def test_real_roundup_logs_explain_check_failure(tmp_path: Path) -> None:
    scratch = tmp_path / "scratch"
    cases = (
        (
            "superior",
            "superior-2026-12-16_0600.log",
            "2026-12-16_0600.log",
            1,
            "name 'Speaker' is not in the cited claims",
            "headline name: name 'Speaker' is not in the cited claims",
            "Still",
        ),
        (
            "lafayette",
            "lafayette-2026-12-17_1200.log",
            "2026-12-17_1200.log",
            2,
            "name 'April' is not in the cited claims",
            "headline name: name 'April' is not in the cited claims",
            "Termination",
        ),
    )
    for city, fixture_name, installed_name, _count, _first, _evidence, _repaired in cases:
        text = (FIXTURES / fixture_name).read_text(encoding="utf-8")
        _install_log(scratch, city, installed_name, text)
        summary = parse_log_lines(text.splitlines(), path=FIXTURES / fixture_name)
        assert summary.check_result == "FAIL"
        assert len(summary.check_failures) == _count
        assert summary.check_failures[0] == _first
        assert summary.check_evidence == _evidence
        assert _repaired not in " ".join(summary.check_failures)
        if _count > 1:
            assert summary.check_failures[1].startswith(
                "the headline, dek or first paragraph must state the meeting's biggest news"
            )

    collection = collect_cities(scratch, now=NOW, cities=("superior", "lafayette"))
    cities = {city.slug: city for city in collection.cities}
    assert cities["superior"].last_run is not None
    assert cities["superior"].last_run["check_result"] == "FAIL"
    assert cities["lafayette"].last_run is not None
    assert cities["lafayette"].last_run["check_result"] == "FAIL"

    problems = build_problems(
        cities=collection.cities,
        tasks=_healthy_tasks("Superior", "Lafayette"),
        backups=_healthy_backups(),
        machine={"disk": {}},
        desk={"ok": True},
        now=NOW,
    )

    for city, _fixture_name, installed_name, count, first, evidence, repaired in cases:
        roundup = next(
            problem for problem in problems if problem.city == city and problem.source == "roundup"
        )
        more = f" and {count - 1} more" if count > 1 else ""
        assert roundup.severity == "red"
        assert roundup.reason == f"article check failed: {first}{more}"
        assert roundup.evidence == evidence
        assert repaired not in roundup.reason
        assert repaired not in roundup.evidence
        assert roundup.log == str(scratch / f"weekly-{city}" / "live" / "logs" / installed_name)
        run = next(
            problem for problem in problems if problem.city == city and problem.source == "run"
        )
        assert run.severity == "red"
        assert run.reason == roundup.reason


def test_louisville_source_problems_are_grouped_by_host_without_changing_severity(
    tmp_path: Path,
) -> None:
    scratch = tmp_path / "scratch"
    louisville = (FIXTURES / "louisville-2026-12-17_1000.log").read_text(encoding="utf-8")
    log_path = _install_log(scratch, "louisville", "2026-12-17_1000.log", louisville)

    collection = collect_cities(scratch, now=NOW, cities=("louisville",))
    city = collection.cities[0]
    assert city.last_run is not None
    assert city.last_run["check_result"] == "PASS"
    assert city.last_run["roundup_status"] == "done"
    assert len(city.last_run["source_problems"]) == 7
    assert all(
        "laserfiche.louisvilleco.gov" in problem for problem in city.last_run["source_problems"]
    )

    failed_city = _city(
        "Louisville",
        "louisville",
        last_run={**city.last_run, "status": "failed", "exit_code": 1},
    )
    problems = build_problems(
        cities=[failed_city],
        tasks=_healthy_tasks("Louisville"),
        backups=_healthy_backups(),
        machine={"disk": {}},
        desk={"ok": True},
        now=NOW,
    )
    run = next(
        problem for problem in problems if problem.city == "louisville" and problem.source == "run"
    )
    assert run.severity == "red"
    assert "laserfiche.louisvilleco.gov" in run.reason
    assert "records site blocked downloads with a bot check: 7 documents" in run.reason
    assert run.evidence.startswith("source problem: laserfiche:https://laserfiche.louisvilleco.gov")
    assert len(run.evidence) <= 160
    assert run.log == str(log_path)
    assert not any(problem.source == "roundup" for problem in problems)


def test_failure_without_a_recognisable_line_names_the_log(tmp_path: Path) -> None:
    scratch = tmp_path / "scratch"
    text = (
        "2026-12-16T07:05:40 weekly run started\n"
        "2026-12-14 Town Council Meeting: minutes: not published yet "
        "(the clerk's portal lists none for this meeting)\n"
        "2026-12-16T07:05:41 finished with an unexplained status\n"
        "2026-12-16T07:05:42 weekly run exit code 1\n"
    )
    log_path = _install_log(scratch, "superior", "2026-12-16_0705.log", text)
    collection = collect_cities(scratch, now=NOW, cities=("superior",))
    problems = build_problems(
        cities=collection.cities,
        tasks=_healthy_tasks("Superior"),
        backups=_healthy_backups(),
        machine={"disk": {}},
        desk={"ok": True},
        now=NOW,
    )

    run = next(problem for problem in problems if problem.source == "run")
    assert run.severity == "red"
    assert run.reason == "no reason in the log (2026-12-16_0705.log)"
    assert "minutes" not in run.reason.lower()
    assert run.evidence == ""
    assert run.log == str(log_path)


def test_review_problems_list_titles_and_waiting_time() -> None:
    longmont = _city(
        "Longmont",
        "longmont",
        roundup_item={
            "status": "review",
            "title": "Longmont weekly roundup",
            "updated_at": "2026-12-19T12:00:00+00:00",
        },
        review_older_than_3d={
            "count": 2,
            "oldest_title": "Budget story",
            "oldest_since": "2026-12-16T12:00:00+00:00",
        },
        review_items=[
            {"title": "Budget story", "updated_at": "2026-12-16T12:00:00+00:00"},
            {"title": "Council story", "updated_at": "2026-12-17T12:00:00+00:00"},
        ],
    )
    problems = build_problems(
        cities=[longmont],
        tasks=_healthy_tasks("Longmont"),
        backups=_healthy_backups(),
        machine={"disk": {}},
        desk={"ok": True},
        now=NOW,
    )

    roundup = next(problem for problem in problems if problem.source == "desk")
    assert roundup.message == "Longmont: roundup waiting in review"
    assert roundup.reason == 'Waiting in review: "Longmont weekly roundup" (2 days)'
    assert roundup.evidence == "updated_at: 2026-12-19T12:00:00+00:00"

    old = next(problem for problem in problems if problem.source == "review")
    assert old.message == "Longmont: 2 items waiting in review > 3 days"
    assert old.reason.startswith("Waiting in review:")
    assert '"Budget story" (5 days)' in old.reason
    assert '"Council story" (4 days)' in old.reason


def test_other_log_causes_cover_more_issues_meeting_failures_and_tracebacks() -> None:
    lafayette = (FIXTURES / "lafayette-2026-12-17_1200.log").read_text(encoding="utf-8")
    check = parse_log_lines(lafayette.splitlines(), path=FIXTURES / "lafayette.log")
    assert check.check_result == "FAIL"
    assert len(check.check_failures) == 2
    assert check.check_failures[0] == "name 'April' is not in the cited claims"
    assert check.check_failures[1].startswith(
        "the headline, dek or first paragraph must state the meeting's biggest news"
    )
    assert check.check_evidence == "headline name: name 'April' is not in the cited claims"
    assert "Termination" not in " ".join(check.check_failures)

    city = _city(
        "Lafayette",
        "lafayette",
        last_run={
            "status": "failed",
            "exit_code": 1,
            "check_result": check.check_result,
            "check_failures": check.check_failures,
            "check_evidence": check.check_evidence,
            "meeting_failures": [],
            "source_problems": [],
            "traceback": "",
            "log": "C:/logs/lafayette.log",
        },
    )
    problems = build_problems(
        cities=[city],
        tasks=_healthy_tasks("Lafayette"),
        backups=_healthy_backups(),
        machine={"disk": {}},
        desk={"ok": True},
        now=NOW,
    )
    run = next(problem for problem in problems if problem.source == "run")
    assert run.reason == (
        "article check failed: name 'April' is not in the cited claims and 1 more"
    )

    meeting = parse_log_lines(
        [
            "2026-12-15 Town Council: failed: meeting run failed: recap coverage incomplete",
            "2026-12-16T07:05:40 weekly run exit code 1",
        ]
    )
    assert meeting.meeting_failures == [
        "2026-12-15 Town Council failed: meeting run failed: recap coverage incomplete"
    ]

    trace = parse_log_lines(
        [
            "Traceback (most recent call last):",
            '  File "weekly.py", line 12, in <module>',
            "RuntimeError: network down",
            "2026-12-16T07:05:40 weekly run exit code 1",
        ]
    )
    assert trace.traceback == "RuntimeError: network down"


def test_api_problems_carry_reason_evidence_and_log(tmp_path: Path) -> None:
    scratch = tmp_path / "scratch"
    log_path = _install_log(
        scratch,
        "superior",
        "2026-12-16_0600.log",
        (FIXTURES / "superior-2026-12-16_0600.log").read_text(encoding="utf-8"),
    )
    config = StatusConfig(
        scratch=scratch,
        backups=tmp_path / "backups",
        machine_name="fixture-box",
        cities=("superior",),
    )
    collector = StatusCollector(
        config,
        site_probe=lambda url: {
            "available": True,
            "ok": True,
            "status_code": 200,
            "ms": 1.0,
            "url": url,
        },
        desk_probe=lambda url: {"ok": True, "status_code": 200, "ms": 1.0, "url": url},
        task_reader=lambda: _healthy_tasks("Superior"),
        backup_reader=_healthy_backups,
        audience_reader=lambda sites: not_connected(),
        machine_collector=_StaticMachine(),
        clock=lambda: NOW,
    )
    app = create_app(config, start_collector=False, collector=collector)
    with TestClient(app, base_url="http://127.0.0.1:8770") as client:
        response = client.get("/api/status")

    assert response.status_code == 200
    data = cast(dict[str, Any], response.json())
    assert data["ready"] is True
    problems = cast(list[dict[str, Any]], data["problems"])
    assert problems
    for problem in problems:
        assert isinstance(problem["reason"], str) and problem["reason"]
        assert isinstance(problem["evidence"], str)
        assert isinstance(problem["log"], str)
    roundup = next(problem for problem in problems if problem["source"] == "roundup")
    assert "Speaker" in cast(str, roundup["reason"])
    assert "headline name:" in cast(str, roundup["evidence"])
    assert "Still" not in cast(str, roundup["reason"])
    assert roundup["log"] == str(log_path)


def test_a_story_that_did_not_run_is_a_problem_until_it_is_repaired(tmp_path: Path) -> None:
    story = {
        "headline": "Longmont adopts the code",
        "sections": [{"paragraphs": [{"text": "x", "cites": []}]}],
    }
    db = tmp_path / "desk.db"
    with ReviewStore(db) as store:
        item = store.add_item(
            kind="article",
            meeting_id="roundup November 3, 2026",
            title=story["headline"],
            meeting_date="November 3, 2026",
            article=story,
            checks_passed=False,
            auto_publish=True,
        )
        store.hold_did_not_run(item.id, "paragraph 1 number: number 400 is not in the cited claims")

    def desk_problems() -> list[Any]:
        desk = _desk_summary(db, NOW)
        city = _city(
            "Longmont",
            "longmont",
            roundup_item=desk["roundup_item"],
            did_not_run=desk["did_not_run"],
        )
        problems = build_problems(
            cities=[city],
            tasks=_healthy_tasks("Longmont"),
            backups=_healthy_backups(),
            machine={"disk": {}},
            desk={"ok": True},
            now=NOW,
        )
        return [problem for problem in problems if problem.source == "desk"]

    (problem,) = desk_problems()
    assert problem.message == "Longmont: Longmont adopts the code did not run"
    assert problem.reason == "paragraph 1 number: number 400 is not in the cited claims"

    with ReviewStore(db) as store:
        store.recheck_staged(
            "roundup November 3, 2026",
            kind="article",
            passed=True,
            report="CHECK RESULT: PASS",
            article=story,
        )
    assert desk_problems() == []


def test_did_not_run_is_shown_for_two_weeks_from_the_first_hold(tmp_path: Path) -> None:
    db = tmp_path / "desk.db"
    with ReviewStore(db) as store:
        item = store.add_item(
            kind="article",
            meeting_id="roundup November 3, 2026",
            title="Roundup",
            meeting_date="November 3, 2026",
            article={"headline": "Roundup", "sections": [{"paragraphs": [{"text": "x"}]}]},
            checks_passed=False,
            auto_publish=True,
        )
        store.hold_did_not_run(item.id, "first")
        store.hold_did_not_run(item.id, "again")  # a later retry does not restart the clock
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE history SET at = ? WHERE note LIKE '%first'", ("2026-12-01T12:00:00+00:00",)
        )
        conn.execute(
            "UPDATE history SET at = ? WHERE note LIKE '%again'", ("2026-12-14T12:00:00+00:00",)
        )

    def desk_problems(now: datetime) -> list[str]:
        desk = _desk_summary(db, now)
        city = _city(
            "Longmont",
            "longmont",
            roundup_item=desk["roundup_item"],
            did_not_run=desk["did_not_run"],
        )
        problems = build_problems(
            cities=[city],
            tasks=_healthy_tasks("Longmont"),
            backups=_healthy_backups(),
            machine={"disk": {}},
            desk={"ok": True},
            now=now,
        )
        return [problem.message for problem in problems if problem.source == "desk"]

    assert desk_problems(datetime(2026, 12, 15, 11, tzinfo=UTC)) == [
        "Longmont: Roundup did not run"
    ]
    assert desk_problems(datetime(2026, 12, 16, 12, tzinfo=UTC)) == []


def _problems(collection: Any) -> list[Any]:
    names = [city.name for city in collection.cities]
    return build_problems(
        cities=collection.cities,
        tasks=_healthy_tasks(*names),
        backups=_healthy_backups(),
        machine={"disk": {}},
        desk={"ok": True},
        now=NOW,
    )


def test_a_document_that_could_not_be_fetched_is_an_amber_problem_and_the_run_stays_ok(
    tmp_path: Path,
) -> None:
    line = (
        "2026-12-15 City Council: DOCUMENT PROBLEM: packet could not be fetched: "
        "https://x.test/p.pdf: failed: HTTP 500"
    )
    note = "2026-12-15 City Council: NOTE: agenda: not read: https://x.test/a is not a document"
    text = f"2026-12-15 City Council: done\n{line}\n{note}\n2026-12-20T06:10:00 weekly run exit code 0\n"
    _install_log(tmp_path, "erie", "2026-12-20_0600.log", text)

    collection = collect_cities(tmp_path, now=NOW, cities=("erie",))
    [problem] = _problems(collection)

    last_run = collection.cities[0].last_run
    assert last_run is not None and last_run["status"] == "ok"
    assert last_run["meeting_failures"] == []
    assert (problem.severity, problem.city) == ("amber", "erie")
    assert problem.message == "Erie: 1 meeting document could not be fetched - Dec 20"
    assert problem.reason.startswith("2026-12-15 City Council: packet could not be fetched")
    assert problem.log.endswith("2026-12-20_0600.log")


def test_a_failed_deploy_is_a_red_problem_until_a_later_deploy_works(tmp_path: Path) -> None:
    run = "2026-12-19T06:10:00 weekly run exit code 0\n"
    for day, line in (
        ("2026-12-19_0600", "2026-12-19T06:12:00 deploy exit code 1"),
        ("2026-12-20_0600", "2026-12-20T06:12:00 site not built in this run; nothing deployed"),
    ):
        _install_log(tmp_path, "erie", f"{day}.log", f"{run}{line}\n")
    [problem] = _problems(collect_cities(tmp_path, now=NOW, cities=("erie",)))
    assert (problem.severity, problem.source, problem.city) == ("red", "deploy", "erie")
    assert problem.message == "Erie: the website update failed (exit code 1) - Dec 19"
    assert "still shows the pages from before" in problem.reason
    assert problem.log.endswith("2026-12-19_0600.log")

    text = f"{run}2026-12-20T09:00:00 deploy exit code 0\n"
    _install_log(tmp_path, "erie", "publish-2026-12-20_0859.log", text)
    assert _problems(collect_cities(tmp_path, now=NOW, cities=("erie",))) == []


def test_a_media_upload_that_stops_the_deploy_is_a_failed_deploy(tmp_path: Path) -> None:
    text = (
        "2026-12-20T06:10:00 weekly run exit code 0\n"
        "2026-12-20T06:11:00 upload failed for erie/a.mp3: no answer\n"
    )
    _install_log(tmp_path, "erie", "2026-12-20_0600.log", text)
    [problem] = _problems(collect_cities(tmp_path, now=NOW, cities=("erie",)))
    assert problem.message == "Erie: the website update failed (exit code 1) - Dec 20"


def test_a_run_that_never_said_how_it_ended_is_a_problem_once_it_cannot_be_running(
    tmp_path: Path,
) -> None:
    _install_log(tmp_path, "erie", "2026-12-20_0600.log", "2026-12-20T06:00:00 run started\n")
    collection = collect_cities(tmp_path, now=NOW, cities=("erie",))
    [problem] = _problems(collection)
    assert (problem.severity, problem.source) == ("amber", "run")
    assert problem.message == "Erie: the last weekly run did not finish - Dec 20"

    early = datetime(2026, 12, 20, 16, 0, tzinfo=UTC)
    assert _problems(collect_cities(tmp_path, now=early, cities=("erie",))) == []


def test_logs_that_cannot_be_read_are_a_problem(tmp_path: Path, monkeypatch: Any) -> None:
    from civiccast_brief.status import cities as cities_mod

    def unreadable(*_: object) -> None:
        raise PermissionError("access denied")

    _install_log(tmp_path, "erie", "2026-12-20_0600.log", "")
    monkeypatch.setattr(cities_mod, "_log_summary", unreadable)
    [problem] = _problems(collect_cities(tmp_path, now=NOW, cities=("erie",)))
    assert problem.message == "Erie: the run logs could not be read"
    assert "access denied" in problem.reason


def test_a_desk_database_that_cannot_be_read_is_a_problem(tmp_path: Path) -> None:
    folder = tmp_path / "weekly-erie"
    folder.mkdir()
    (folder / "desk.db").write_bytes(b"this is not a database at all, not even nearly" * 20)
    [problem] = _problems(collect_cities(tmp_path, now=NOW, cities=("erie",)))
    assert (problem.severity, problem.source) == ("amber", "desk")
    assert problem.message == "Erie: the desk database could not be read"
    assert "DatabaseError" in problem.reason

    (folder / "desk.db").unlink()  # a city whose desk has nothing yet
    assert _problems(collect_cities(tmp_path, now=NOW, cities=("erie",))) == []


def test_a_part_of_a_source_that_was_not_read_is_amber_and_the_run_stays_ok(tmp_path: Path) -> None:
    text = (
        "partial source problem: civicplus:x: /Archive.aspx answered HTTP 403\n"
        "2026-12-20T06:10:00 weekly run exit code 0\n"
    )
    _install_log(tmp_path, "erie", "2026-12-20_0600.log", text)
    collection = collect_cities(tmp_path, now=NOW, cities=("erie",))
    [problem] = _problems(collection)
    last_run = collection.cities[0].last_run
    assert last_run is not None and last_run["status"] == "ok" and not last_run["source_problems"]
    assert (problem.severity, problem.source) == ("amber", "run")
    assert problem.message == "Erie: 1 part of its sources could not be read - Dec 20"
    assert problem.reason == "civicplus:x: /Archive.aspx answered HTTP 403"


def _desk_with_change(folder: Path, *, state: str, reason: str) -> str:
    """A desk whose one published story had its last press recorded so. Returns the text's hash."""
    sections = [{"paragraphs": [{"text": "x", "cites": []}]}]
    with ReviewStore(folder / "desk.db") as store:
        item = store.add_item(
            kind="article",
            meeting_id="m1",
            title="Council story",
            meeting_date="December 15, 2026",
            article={"headline": "Council story", "sections": sections},
        )
        store.publish(item.id, site=ALWAYS)
        [change] = store.site_changes().values()
        store.settle_site_change(change, state, reason)
        return item.content_hash


def _write_state(folder: Path, **data: Any) -> None:
    path = folder / "runs" / "weekly" / "weekly-state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"meetings": {}, **data}), encoding="utf-8")


def test_a_deploy_by_the_desk_clears_an_earlier_failed_one(tmp_path: Path) -> None:
    folder = tmp_path / "weekly-erie"
    text = "2026-12-19T06:10:00 weekly run exit code 0\n2026-12-19T06:12:00 deploy exit code 1\n"
    _install_log(tmp_path, "erie", "2026-12-19_0600.log", text)
    _write_state(folder, on_site={"at": "2026-12-18T10:00:00+00:00", "items": {}})
    [problem] = _problems(collect_cities(tmp_path, now=NOW, cities=("erie",)))
    assert "the website update failed" in problem.message

    _write_state(folder, on_site={"at": "2026-12-20T10:00:00+00:00", "items": {}})
    collection = collect_cities(tmp_path, now=NOW, cities=("erie",))
    assert _problems(collection) == []
    deploy = collection.cities[0].last_deploy
    assert deploy is not None and deploy["ok"] is True
    assert datetime.fromisoformat(deploy["at"]) == datetime(2026, 12, 20, 10, 0, tzinfo=UTC)


def test_a_failed_deploy_by_the_desk_is_a_problem_until_the_site_has_the_change(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "weekly-erie"
    folder.mkdir()
    why = "the Pages deploy failed (exit code 1)"
    text = _desk_with_change(folder, state="failed", reason=why)
    _write_state(folder, on_site={"at": "2026-12-20T10:00:00+00:00", "items": {}})

    [problem] = _problems(collect_cities(tmp_path, now=NOW, cities=("erie",)))
    assert (problem.severity, problem.source) == ("red", "deploy")
    assert problem.message == "Erie: a change made on the desk is not on the website"
    assert why in problem.reason
    assert "Council story" in problem.evidence

    # The weekly run has put it on since; the old press proves nothing then.
    items = {"article:m1": text}
    _write_state(folder, on_site={"at": "2026-12-20T12:00:00+00:00", "items": items})
    assert _problems(collect_cities(tmp_path, now=NOW, cities=("erie",))) == []


def test_a_change_from_the_desk_that_worked_is_no_problem(tmp_path: Path) -> None:
    folder = tmp_path / "weekly-erie"
    folder.mkdir()
    _desk_with_change(folder, state="done", reason="")
    assert _problems(collect_cities(tmp_path, now=NOW, cities=("erie",))) == []


def test_a_killed_weekly_run_is_over_once_a_later_publish_worked(tmp_path: Path) -> None:
    _install_log(tmp_path, "erie", "2026-12-19_0600.log", "2026-12-19T06:00:00 run started\n")
    name = "publish-2026-12-20_0900.log"
    _install_log(tmp_path, "erie", name, "2026-12-20T09:05:00 publish exit code 1\n")
    messages = [p.message for p in _problems(collect_cities(tmp_path, now=NOW, cities=("erie",)))]
    assert "Erie: the last weekly run did not finish - Dec 19" in messages
    _install_log(tmp_path, "erie", name, "2026-12-20T09:05:30 publish exit code 0\n\n")
    assert _problems(collect_cities(tmp_path, now=NOW, cities=("erie",))) == []


def _kill_on_a_live_site(folder: Path, state: str, *, minutes_ago: float) -> None:
    """A story that is on the site and was killed on the desk; its change is in ``state``."""
    folder.mkdir()
    text = _desk_with_change(folder, state="done", reason="")
    _write_state(folder, on_site={"at": "2026-12-10T10:00:00+00:00", "items": {"article:m1": text}})
    pressed = (NOW - timedelta(minutes=minutes_ago)).isoformat()
    with closing(sqlite3.connect(folder / "desk.db")) as conn, conn:
        conn.execute("UPDATE items SET status = 'killed', updated_at = ?", (pressed,))
        conn.execute("UPDATE site_changes SET wanted = 'off', state = ?", (state,))


def _station(folder: Path, *, pid: int | None = None, queued: bool = False) -> None:
    """The desk's record of its runs: one ``running`` in process ``pid``, or a queued publish."""
    steps = [["x"]]
    Station(folder / "desk.db", steps, Schedule.parse("monday", "06:00", "America/Denver"))
    with closing(sqlite3.connect(folder / "desk.db")) as conn, conn:
        if pid is not None:
            conn.execute(
                "INSERT INTO station_runs (trigger, started_at, status, pid)"
                " VALUES ('manual', ?, 'running', ?)",
                ((NOW - timedelta(hours=1)).isoformat(), pid),
            )
        if queued:
            conn.execute(
                "INSERT INTO station_meta (key, value) VALUES ('publish_requested', ?)",
                (NOW.isoformat(),),
            )


def _ended_pid() -> int:
    process = subprocess.Popen([sys.executable, "-c", ""])
    process.wait()
    return process.pid


@pytest.mark.parametrize("state", ["updating", "waiting"])
@pytest.mark.parametrize("station", ["none", "idle", "its process died"])
def test_a_kill_that_nothing_works_on_any_more_is_a_problem(
    tmp_path: Path, state: str, station: str
) -> None:
    folder = tmp_path / "weekly-erie"
    _kill_on_a_live_site(folder, state, minutes_ago=60)
    if station != "none":
        _station(folder, pid=_ended_pid() if station == "its process died" else None)
    [problem] = _problems(collect_cities(tmp_path, now=NOW, cities=("erie",)))
    assert problem.severity == "red"
    assert problem.message == "Erie: a change made on the desk is not on the website"
    assert problem.reason.startswith("NOT off the site")


@pytest.mark.parametrize("state", ["updating", "waiting"])
@pytest.mark.parametrize("station", ["running", "queued", "just pressed"])
def test_a_kill_that_is_being_worked_on_is_no_problem(
    tmp_path: Path, state: str, station: str
) -> None:
    folder = tmp_path / "weekly-erie"
    _kill_on_a_live_site(folder, state, minutes_ago=0.5 if station == "just pressed" else 60)
    _station(folder, pid=os.getpid() if station == "running" else None, queued=station == "queued")
    assert _problems(collect_cities(tmp_path, now=NOW, cities=("erie",))) == []


def test_a_recording_with_less_sound_than_its_length_is_amber_and_the_run_stays_ok(
    tmp_path: Path,
) -> None:
    text = (
        "[m] audio: the source states no length, so it could not be checked that the recording "
        "is whole\n"
        "2026-12-15 City Council: AUDIO PROBLEM: 30 min of sound for a recording of 60 min\n"
        "2026-12-20T06:10:00 weekly run exit code 0\n"
    )
    _install_log(tmp_path, "erie", "2026-12-20_0600.log", text)
    collection = collect_cities(tmp_path, now=NOW, cities=("erie",))
    [problem] = _problems(collection)
    last_run = collection.cities[0].last_run
    assert last_run is not None and last_run["status"] == "ok"
    assert (problem.severity, problem.source) == ("amber", "run")
    assert problem.message == "Erie: 1 recording has less sound than its length - Dec 20"
    assert problem.reason == "2026-12-15 City Council: 30 min of sound for a recording of 60 min"


def _roundup_left_over(scratch: Path, **state: object) -> list[Any]:
    """The problems of a city with a failed roundup in its state, its log and on its desk."""
    folder = scratch / "weekly-superior"
    _install_log(
        scratch,
        "superior",
        "2026-12-16_0600.log",
        "2026-12-16T06:00:00 weekly run started\n"
        "2026-12-16T07:00:00 roundup: failed: roundup article stage failed\n"
        "2026-12-16T07:00:01 weekly run exit code 0\n",
    )
    work = folder / "runs" / "weekly"
    entry = {"week": "2026-12-16", "status": "done"}
    failed = {"status": "failed", "error": "roundup article stage failed", "meetings": ["a", "b"]}
    data = {"meetings": {"a": entry, "b": entry}, "roundups": {"2026-12-16": failed}, **state}
    (work / "weekly-state.json").write_text(json.dumps(data), encoding="utf-8")
    story = {"headline": "The week", "sections": [{"paragraphs": [{"text": "x"}]}]}
    with ReviewStore(folder / "desk.db") as store:
        for day, passed in (("November 3, 2026", False), ("December 16, 2026", True)):
            item = store.add_item(
                kind="article",
                meeting_id=f"roundup {day}",
                title=f"The week of {day}",
                meeting_date=day,
                article=story,
                checks_passed=passed,
                auto_publish=not passed,
            )
            if not passed:
                store.hold_did_not_run(item.id, "a number is wrong")
    with sqlite3.connect(folder / "desk.db") as conn:
        conn.execute("UPDATE items SET updated_at = ?", ("2026-12-16T12:00:00+00:00",))
        conn.execute("UPDATE history SET at = ?", ("2026-12-16T12:00:00+00:00",))
    collection = collect_cities(scratch, now=NOW, cities=("superior",))
    return [
        collection.cities[0],
        build_problems(
            cities=collection.cities,
            tasks=_healthy_tasks("Superior"),
            backups=_healthy_backups(),
            machine={"disk": {}},
            desk={"ok": True},
            now=NOW,
        ),
    ]


def test_an_old_roundup_is_no_problem_while_roundups_are_off(tmp_path: Path) -> None:
    city, problems = _roundup_left_over(tmp_path)
    assert problems == []
    assert city.roundup["status"] == "off"
    assert city.public_dict()["roundup_item"] is None
    # The items stay on the desk, and are counted there.
    assert city.items["held"] == 1 and city.items["review"] == 1


def test_a_failed_roundup_is_a_problem_while_roundups_are_on(tmp_path: Path) -> None:
    _city_data, problems = _roundup_left_over(tmp_path, roundups_on=True)
    messages = " | ".join(problem.message for problem in problems)
    assert "weekly roundup failed" in messages
    assert "did not run" in messages
    assert "waiting in review" in messages


def test_a_site_that_blocks_the_reader_is_an_amber_problem_with_its_reason(
    tmp_path: Path,
) -> None:
    scratch = tmp_path / "scratch"
    folder = "laserfiche:https://laserfiche.louisvilleco.gov/WebLink/Browse.aspx?id={}&repo=L"
    blocked = "".join(
        f"partial source problem: {folder.format(n)}: https://laserfiche.louisvilleco.gov/x: "
        "the site stopped Chrome with a challenge page "
        "(blocked 2 weeks in a row; the run fails from week 3)\n"
        for n in range(7)
    )
    _install_log(
        scratch,
        "louisville",
        "2026-12-17_1000.log",
        "2026-12-17T10:00:00 weekly run started\n"
        + blocked
        + "partial source problem: civicplus:x: /Archive.aspx answered HTTP 403\n"
        "2026-12-17T11:00:00 weekly run exit code 0\n",
    )
    collection = collect_cities(scratch, now=NOW, cities=("louisville",))
    problems = build_problems(
        cities=collection.cities,
        tasks=_healthy_tasks("Louisville"),
        backups=_healthy_backups(),
        machine={"disk": {}},
        desk={"ok": True},
        now=NOW,
    )
    assert [problem.severity for problem in problems] == ["amber", "amber"]
    [site] = [problem for problem in problems if "blocked" in problem.message]
    assert site.message == "Louisville: 7 sources blocked the reader with a challenge page - Dec 17"
    assert site.reason == (
        "laserfiche.louisvilleco.gov, 2 weeks in a row; the run fails from week 3"
    )
    [other] = [problem for problem in problems if problem is not site]
    assert "part of its sources could not be read" in other.message


@pytest.mark.parametrize("on", [False, True])
def test_an_old_podcast_is_a_problem_only_while_podcasts_are_on(tmp_path: Path, on: bool) -> None:
    folder = tmp_path / "weekly-superior"
    log = "2026-12-16T06:00:00 weekly run started\n2026-12-16T07:00:01 weekly run exit code 0\n"
    _install_log(tmp_path, "superior", "2026-12-16_0600.log", log)
    entry = {"week": "2026-12-16", "status": "failed", "error": "script repair failed"}
    told = {**entry, "done": ["recap", "article"]}
    data = {"meetings": {"a": told}, "roundups": {}, "audio_on": on}
    state = folder / "runs" / "weekly" / "weekly-state.json"
    state.write_text(json.dumps(data), encoding="utf-8")
    with ReviewStore(folder / "desk.db") as store:
        for name in ("waits", "held"):
            item = store.add_item(
                meeting_id=name,
                title=f"Podcast that {name}",
                meeting_date="December 15, 2026",
                checks_passed=False,
                auto_publish=True,
            )
        store.hold_did_not_run(item.id, "a number is wrong")
    with sqlite3.connect(folder / "desk.db") as conn:
        conn.execute("UPDATE items SET updated_at = ?", ("2026-12-10T12:00:00+00:00",))
    collection = collect_cities(tmp_path, now=NOW, cities=("superior",))
    problems = build_problems(
        cities=collection.cities,
        tasks=_healthy_tasks("Superior"),
        backups=_healthy_backups(),
        machine={"disk": {}},
        desk={"ok": True},
        now=NOW,
    )
    assert len(problems) == (3 if on else 0), [problem.message for problem in problems]
    # The items stay on the desk, and are counted there.
    city = collection.cities[0]
    assert city.items["held"] == 1 and city.items["review"] == 1
