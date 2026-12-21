"""Scheduled-task states and the ranked Problems panel."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from civiccast_brief.status.cities import CityData
from civiccast_brief.status.models import (
    BACKUP_TASK,
    DESK_TASK,
    WEEKLY_TASK_PREFIX,
    Problem,
)
from civiccast_brief.status.problems import build_problems, overall_status, rank_problems
from civiccast_brief.status.summary import build_timeline
from civiccast_brief.status.tasks import (
    WEEKLY_TASK_NAMES,
    TaskInfo,
    next_scheduled_run,
    next_scheduled_run_note,
    parse_task_info,
    parse_task_result,
)


def test_task_result_codes_keep_running_and_already_running_as_non_errors() -> None:
    assert parse_task_result(0).ok is True
    assert parse_task_result(0).text == "ok"

    running = parse_task_result(0x41301)
    assert running.ok is True and running.running is True
    assert running.text == "running"

    already = parse_task_result(0x800710E0)
    assert already.ok is True and already.running is True
    assert already.text == "already running"
    assert already.hex_code == "0x800710E0"

    signed_already = parse_task_result(0x800710E0 - (1 << 32))
    assert signed_already.ok is True and signed_already.text == "already running"
    assert parse_task_result("0x800710E0").text == "already running"

    never = parse_task_result(0x41303)
    assert never.ok is True and never.running is False
    assert never.text == "not run yet"

    failed = parse_task_result(1)
    assert failed.ok is False and failed.running is False
    assert "failed" in failed.text and "0x00000001" in failed.text


def test_task_json_parsing_handles_warnings_signed_codes_and_missing_tasks() -> None:
    raw = (
        "WARNING: a harmless PowerShell warning\n"
        '[{"name": "CivicCast Brief desk", "installed": true, "state": "Running", '
        '"last_run": "2026-12-21T10:00:00-07:00", '
        '"last_result": -2147020576, '
        '"next_run": "2026-12-22T03:00:00-07:00"}, '
        '{"name": "CivicCast Brief backup", "installed": false}]'
    )

    tasks = parse_task_info(raw)

    desk = tasks["CivicCast Brief desk"]
    assert desk.installed is True
    assert desk.state == "Running"
    assert desk.last_run is not None and desk.last_run.hour == 10
    assert desk.next_run is not None and desk.next_run.hour == 3
    assert desk.result.ok is True and desk.result.text == "already running"
    assert tasks["CivicCast Brief backup"].installed is False


def test_task_json_parsing_keeps_canonical_scheduler_state() -> None:
    tasks = parse_task_info(
        [
            {"name": "ready", "installed": True, "state": "ready"},
            {"name": "running", "installed": True, "state": "Running"},
            {"name": "queued", "installed": True, "state": "Queued"},
            {
                "name": "disabled",
                "installed": True,
                "state": "Disabled",
                "next_run": "2026-12-22T03:00:00-07:00",
            },
            {"name": "blank", "installed": True, "state": " "},
            {"name": "mystery", "installed": True, "state": "Paused"},
            {"name": "missing", "installed": False, "state": ""},
        ]
    )

    assert tasks["ready"].state == "Ready"
    assert tasks["running"].state == "Running"
    assert tasks["queued"].state == "Queued"
    assert tasks["disabled"].state == "Disabled"
    assert tasks["disabled"].next_run is None
    assert tasks["blank"].state == "Unknown"
    assert tasks["mystery"].state == "Unknown"
    assert tasks["missing"].state == "Unknown"


def test_next_scheduled_run_prefers_the_soonest_weekly_city() -> None:
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    tasks = {
        "CivicCast Brief desk": TaskInfo(
            name="CivicCast Brief desk", installed=True, next_run=now + timedelta(hours=1)
        ),
        "CivicCast Brief weekly (Longmont)": TaskInfo(
            name="CivicCast Brief weekly (Longmont)",
            installed=True,
            next_run=now + timedelta(hours=2),
        ),
        "CivicCast Brief weekly (Boulder)": TaskInfo(
            name="CivicCast Brief weekly (Boulder)",
            installed=True,
            next_run=now + timedelta(hours=3),
        ),
    }

    chosen = next_scheduled_run(tasks, now)

    assert chosen is not None
    assert chosen["city"] == "Longmont"
    assert chosen["kind"] == "weekly"
    assert chosen["at"] == (now + timedelta(hours=2)).isoformat()


def test_next_scheduled_run_skips_disabled_and_notes_all_weekly_disabled() -> None:
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    disabled_weekly = TaskInfo(
        name="CivicCast Brief weekly (Boulder)",
        installed=True,
        state="Disabled",
        next_run=now + timedelta(minutes=30),
    )
    enabled_weekly = TaskInfo(
        name="CivicCast Brief weekly (Longmont)",
        installed=True,
        state="Ready",
        next_run=now + timedelta(hours=2),
    )
    tasks = {
        disabled_weekly.name: disabled_weekly,
        enabled_weekly.name: enabled_weekly,
        DESK_TASK: TaskInfo(
            name=DESK_TASK,
            installed=True,
            state="Disabled",
            next_run=now + timedelta(minutes=15),
        ),
        BACKUP_TASK: TaskInfo(
            name=BACKUP_TASK,
            installed=True,
            state="Disabled",
            next_run=now + timedelta(minutes=20),
        ),
    }

    chosen = next_scheduled_run(tasks, now)

    assert disabled_weekly.next_run is None
    assert chosen is not None
    assert chosen["task"] == enabled_weekly.name
    assert next_scheduled_run_note(tasks) is None

    all_disabled = {
        name: TaskInfo(name=name, installed=True, state="Disabled") for name in WEEKLY_TASK_NAMES
    }
    all_disabled[DESK_TASK] = TaskInfo(
        name=DESK_TASK, installed=True, state="Ready", next_run=now + timedelta(minutes=15)
    )
    all_disabled[BACKUP_TASK] = TaskInfo(
        name=BACKUP_TASK, installed=True, state="Ready", next_run=now + timedelta(minutes=20)
    )

    # Once every weekly task is disabled, the header must not fall back to desk/backup.
    assert next_scheduled_run(all_disabled, now) is None
    assert next_scheduled_run_note(all_disabled) == "No enabled weekly runs"

    missing_one = {key: value for key, value in all_disabled.items() if key != WEEKLY_TASK_NAMES[0]}
    assert next_scheduled_run_note(missing_one) is None

    enabled_one = dict(all_disabled)
    enabled_name = WEEKLY_TASK_NAMES[0]
    enabled_one[enabled_name] = TaskInfo(name=enabled_name, installed=True, state="Ready")
    assert next_scheduled_run_note(enabled_one) is None


def test_timeline_excludes_disabled_tasks() -> None:
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    enabled_weekly = TaskInfo(
        name="CivicCast Brief weekly (Longmont)",
        installed=True,
        state="Ready",
        next_run=now + timedelta(hours=2),
    )
    tasks = {
        "CivicCast Brief weekly (Boulder)": TaskInfo(
            name="CivicCast Brief weekly (Boulder)",
            installed=True,
            state="Disabled",
            next_run=now + timedelta(minutes=30),
        ),
        DESK_TASK: TaskInfo(
            name=DESK_TASK,
            installed=True,
            state="Disabled",
            next_run=now + timedelta(minutes=15),
        ),
        BACKUP_TASK: TaskInfo(
            name=BACKUP_TASK,
            installed=True,
            state="Disabled",
            next_run=now + timedelta(minutes=45),
        ),
        enabled_weekly.name: enabled_weekly,
    }

    timeline = build_timeline(
        city_events=[],
        tasks=tasks,
        backups={"available": True, "last_result": None, "folders": []},
        now=now,
    )

    assert tasks["CivicCast Brief weekly (Boulder)"].next_run is None
    assert [event["task"] for event in timeline["future"]] == [enabled_weekly.name]


def test_problem_ranking_puts_red_first_and_deduplicates_exact_messages() -> None:
    ranked = rank_problems(
        [
            Problem("amber", 90, "Same problem", "one"),
            Problem("red", 10, "Low red", "one"),
            Problem("red", 20, "High red", "one"),
            Problem("amber", 95, "Same problem", "two"),
        ]
    )

    assert [problem.message for problem in ranked] == [
        "High red",
        "Low red",
        "Same problem",
    ]
    assert ranked[2].priority == 95
    assert overall_status(ranked) == {"level": "red", "reason": "High red"}
    assert overall_status([Problem("amber", 1, "Amber issue", "x")]) == {
        "level": "amber",
        "reason": "Amber issue",
    }
    assert overall_status([]) == {"level": "green", "reason": "All monitored systems normal"}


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
    tasks = {
        DESK_TASK: _ready_task(DESK_TASK),
        BACKUP_TASK: _ready_task(BACKUP_TASK),
    }
    for name in city_names:
        task_name = f"{WEEKLY_TASK_PREFIX} ({name})"
        tasks[task_name] = _ready_task(task_name)
    return tasks


def test_disabled_tasks_are_red_problems_with_exact_messages() -> None:
    superior = _city("Superior", "superior")
    weekly_name = f"{WEEKLY_TASK_PREFIX} (Superior)"
    tasks = {
        weekly_name: TaskInfo(
            name=weekly_name,
            installed=True,
            state="Disabled",
            next_run=datetime(2026, 12, 22, 3, 0, tzinfo=UTC),
        ),
        DESK_TASK: TaskInfo(name=DESK_TASK, installed=True, state="Disabled"),
        BACKUP_TASK: TaskInfo(name=BACKUP_TASK, installed=True, state="Disabled"),
    }

    problems = build_problems(
        cities=[superior],
        tasks=tasks,
        backups=_healthy_backups(),
        machine={"disk": {}},
        desk={"ok": True},
    )

    disabled = [problem for problem in problems if "disabled" in problem.message]
    assert [problem.message for problem in disabled] == [
        "Desk task is disabled",
        "Backup task is disabled",
        "Superior: weekly task is disabled",
    ]
    assert all(problem.severity == "red" for problem in disabled)
    assert tasks[weekly_name].next_run is None


def test_missing_tasks_are_red_not_found_problems() -> None:
    superior = _city("Superior", "superior")
    boulder = _city("Boulder", "boulder")
    superior_task = f"{WEEKLY_TASK_PREFIX} (Superior)"
    tasks = {
        superior_task: TaskInfo(name=superior_task, installed=False),
    }

    problems = build_problems(
        cities=[superior, boulder],
        tasks=tasks,
        backups=_healthy_backups(),
        machine={"disk": {}},
        desk={"ok": True},
    )

    not_found = [problem for problem in problems if problem.message.endswith("not found")]
    assert {problem.message for problem in not_found} == {
        "Desk task not found",
        "Backup task not found",
        "Superior: weekly task not found",
        "Boulder: weekly task not found",
    }
    assert all(problem.severity == "red" for problem in not_found)


def test_unavailable_task_scheduler_does_not_claim_tasks_are_missing() -> None:
    problems = build_problems(
        cities=[_city("Superior", "superior")],
        tasks={},
        backups=_healthy_backups(),
        machine={"disk": {}},
        desk={"ok": True},
        tasks_available=False,
    )

    assert [(problem.severity, problem.message) for problem in problems] == [
        ("amber", "Scheduled task status unavailable")
    ]
    assert not any("not found" in problem.message for problem in problems)


def test_problems_cover_the_required_plain_english_cases() -> None:
    superior = _city(
        "Superior",
        "superior",
        latest_week="2026-12-16",
        roundup={"week": "2026-12-16", "status": "failed", "error": ""},
        last_run={
            "started_at": "2026-12-16T07:05:40-07:00",
            "status": "failed",
            "exit_code": 1,
            "roundup_status": "failed",
            "roundup_detail": "roundup article stage failed",
            "check_result": "FAIL",
        },
        site={"available": True, "ok": True, "status_code": 200},
    )
    boulder = _city(
        "Boulder",
        "boulder",
        site={"available": True, "ok": False, "status_code": 503},
    )
    lafayette = _city(
        "Lafayette",
        "lafayette",
        roundup_item={"status": "held", "title": "Weekly roundup"},
    )
    longmont = _city(
        "Longmont",
        "longmont",
        review_older_than_3d={"count": 2, "oldest_title": "Story"},
    )

    tasks = _healthy_tasks("Superior", "Boulder", "Lafayette", "Longmont")
    tasks[DESK_TASK] = TaskInfo(
        name=DESK_TASK, installed=True, state="Running", last_result=0x800710E0
    )
    problems = build_problems(
        cities=[superior, boulder, lafayette, longmont],
        tasks=tasks,
        backups={
            "available": True,
            "last_result": {
                "status": "OK",
                "at": "2026-12-20T00:00:00-07:00",
            },
            "age_hours": 30.0,
        },
        machine={
            "disk": {
                "c": {"available": True, "free_percent": 8.2},
                "f": {"available": True, "free_percent": 50.0},
            }
        },
        desk={"ok": False},
    )
    messages = [problem.message for problem in problems]

    assert messages[0] == "Desk not answering"
    assert "Boulder: site down (HTTP 503)" in messages
    assert "Disk C: < 10% free (8.2%)" in messages
    assert "Superior: weekly roundup failed (article check) - Dec 16" in messages
    assert "Superior: last weekly run failed (exit code 1) - Dec 16" in messages
    assert "Backup older than 26 h (30 h)" in messages
    assert "Lafayette: roundup held for review" in messages
    assert "Longmont: 2 items waiting in review > 3 days" in messages
    assert not any("Desk task failed" in message for message in messages)
    assert overall_status(problems)["level"] == "red"


def test_recorded_roundup_failure_survives_a_later_skipped_redo() -> None:
    superior = _city(
        "Superior",
        "superior",
        latest_week="2026-12-16",
        roundup={
            "week": "2026-12-16",
            "status": "failed",
            "error": "roundup article stage failed",
        },
        last_run={
            "started_at": "2026-12-17T09:00:00-07:00",
            "status": "ok",
            "exit_code": 0,
            "roundup_status": "skipped",
            "roundup_detail": "redo",
            "check_result": "",
        },
    )

    problems = build_problems(
        cities=[superior],
        tasks=_healthy_tasks("Superior"),
        backups=_healthy_backups(),
        machine={"disk": {}},
        desk={"ok": True},
    )

    assert [problem.message for problem in problems] == [
        "Superior: weekly roundup failed (article check) - Dec 16"
    ]


def test_already_running_desk_task_is_not_a_problem() -> None:
    tasks = _healthy_tasks()
    tasks[DESK_TASK] = TaskInfo(
        name=DESK_TASK, installed=True, state="Running", last_result=0x800710E0
    )
    problems = build_problems(
        cities=[],
        tasks=tasks,
        backups=_healthy_backups(),
        machine={"disk": {}},
        desk={"ok": True},
    )

    assert problems == []
    assert overall_status(problems)["level"] == "green"
