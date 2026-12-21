"""Rank the dashboard's current problems and pick the overall status light."""

from __future__ import annotations

from datetime import datetime
from typing import Any, cast

from civiccast_brief.status.cities import CityData
from civiccast_brief.status.models import (
    BACKUP_TASK,
    DESK_TASK,
    WEEKLY_TASK_PREFIX,
    Problem,
)
from civiccast_brief.status.tasks import TaskInfo

_SEVERITY_ORDER = {"red": 0, "amber": 1, "green": 2}


def _optional_dict(value: object) -> dict[str, Any] | None:
    return cast(dict[str, Any], value) if isinstance(value, dict) else None


def _dict(value: object) -> dict[str, Any]:
    return _optional_dict(value) or {}


def _number(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def rank_problems(problems: list[Problem]) -> list[Problem]:
    """Red first, then highest priority, then message; remove exact duplicates."""
    best: dict[tuple[str, str], Problem] = {}
    for problem in problems:
        key = (problem.severity, problem.message)
        current = best.get(key)
        if current is None or problem.priority > current.priority:
            best[key] = problem
    return sorted(
        best.values(),
        key=lambda problem: (
            _SEVERITY_ORDER.get(problem.severity, 9),
            -problem.priority,
            problem.message.lower(),
        ),
    )


def overall_status(problems: list[Problem]) -> dict[str, str]:
    """Green when empty, amber for an amber issue, red for a red issue."""
    ranked = rank_problems(problems)
    if not ranked:
        return {"level": "green", "reason": "All monitored systems normal"}
    top = ranked[0]
    level = "red" if top.severity == "red" else "amber"
    return {"level": level, "reason": top.message}


def _day_label(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return text[:10]
    return f"{moment.strftime('%b')} {moment.day}"


def _latest_day(city: CityData) -> str:
    candidates = [
        str(city.roundup.get("week") or ""),
        city.latest_week,
        str((city.last_run or {}).get("started_at") or ""),
    ]
    return next((_day_label(value) for value in candidates if str(value or "").strip()), "")


def _task_for_city(tasks: dict[str, TaskInfo], city: CityData) -> TaskInfo | None:
    wanted = f"{WEEKLY_TASK_PREFIX} ({city.name})".lower()
    for name, task in tasks.items():
        if name.lower() in (wanted, f"{WEEKLY_TASK_PREFIX} ({city.slug})".lower()):
            return task
    return None


def _named_task(tasks: dict[str, TaskInfo], name: str) -> TaskInfo | None:
    wanted = name.lower()
    for key, task in tasks.items():
        if key.lower() == wanted or task.name.lower() == wanted:
            return task
    return None


def build_problems(
    *,
    cities: list[CityData],
    tasks: dict[str, TaskInfo],
    backups: dict[str, Any],
    machine: dict[str, Any],
    desk: dict[str, Any],
    tasks_available: bool = True,
) -> list[Problem]:
    """Translate collector data into plain-English, ranked issues."""
    problems: list[Problem] = []

    if not desk.get("ok", False):
        problems.append(Problem("red", 100, "Desk not answering", "desk"))
    if not tasks_available:
        problems.append(Problem("amber", 75, "Scheduled task status unavailable", "tasks"))

    desk_task = _named_task(tasks, DESK_TASK) if tasks_available else None
    backup_task = _named_task(tasks, BACKUP_TASK) if tasks_available else None
    if tasks_available:
        if desk_task is None or not desk_task.installed:
            problems.append(Problem("red", 94, "Desk task not found", "task"))
        elif desk_task.state == "Disabled":
            problems.append(Problem("red", 95, "Desk task is disabled", "task"))
        if backup_task is None or not backup_task.installed:
            problems.append(Problem("red", 92, "Backup task not found", "task"))
        elif backup_task.state == "Disabled":
            problems.append(Problem("red", 93, "Backup task is disabled", "task"))

    for city in cities:
        site = city.site or {}
        if site.get("available") and not site.get("ok"):
            status = site.get("status_code")
            detail = f"HTTP {status}" if status else "unreachable"
            problems.append(
                Problem("red", 96, f"{city.name}: site down ({detail})", "site", city.slug)
            )
        if not city.available:
            problems.append(
                Problem("amber", 50, f"{city.name}: run data unavailable", "city", city.slug)
            )

    if backups:
        last = _optional_dict(backups.get("last_result"))
        age = _number(backups.get("age_hours"))
        if not backups.get("available"):
            problems.append(Problem("amber", 72, "Backup unavailable", "backup"))
        elif last is None:
            problems.append(Problem("amber", 74, "No backup result recorded", "backup"))
        elif str(last.get("status") or "").upper() == "FAIL":
            day = _day_label(last.get("at"))
            suffix = f" - {day}" if day else ""
            problems.append(Problem("red", 88, f"Backup failed{suffix}", "backup"))
        elif age is not None and age > 26:
            problems.append(
                Problem(
                    "amber",
                    70,
                    f"Backup older than 26 h ({round(age)} h)",
                    "backup",
                )
            )

    disk = _dict(machine.get("disk"))
    for letter in ("c", "f"):
        value = _dict(disk.get(letter))
        if not value.get("available"):
            continue
        free = _number(value.get("free_percent"))
        if free is not None and free < 10:
            label = letter.upper()
            problems.append(
                Problem(
                    "red",
                    92,
                    f"Disk {label}: < 10% free ({round(free, 1)}%)",
                    "disk",
                )
            )

    for city in cities:
        task = _task_for_city(tasks, city)
        if tasks_available:
            if task is None or not task.installed:
                problems.append(
                    Problem(
                        "red",
                        88,
                        f"{city.name}: weekly task not found",
                        "task",
                        city.slug,
                    )
                )
            elif task.state == "Disabled":
                problems.append(
                    Problem(
                        "red",
                        89,
                        f"{city.name}: weekly task is disabled",
                        "task",
                        city.slug,
                    )
                )
        last_run = city.last_run or {}
        run_status = str(last_run.get("status") or "")
        run_failed = run_status == "failed"
        if run_failed:
            code = last_run.get("exit_code")
            code_text = f"exit code {code}" if code is not None else "failed"
            day = _day_label(last_run.get("started_at") or city.latest_week)
            suffix = f" - {day}" if day else ""
            problems.append(
                Problem(
                    "red",
                    80,
                    f"{city.name}: last weekly run failed ({code_text}){suffix}",
                    "run",
                    city.slug,
                )
            )
        roundup = city.roundup
        last_roundup_status = str(last_run.get("roundup_status") or "")
        state_roundup_status = str(roundup.get("status") or "")
        roundup_status = last_roundup_status or state_roundup_status
        roundup_detail = str(
            last_run.get("roundup_detail") if last_roundup_status else roundup.get("error") or ""
        )
        if state_roundup_status == "failed" or last_roundup_status == "failed":
            # A later redo logs "roundup: skipped" but the durable state still records failure.
            roundup_status = "failed"
            roundup_detail = (
                str(last_run.get("roundup_detail") or "")
                if last_roundup_status == "failed"
                else str(roundup.get("error") or "")
            )
        if roundup_status == "failed":
            check_failed = str(last_run.get("check_result") or "").upper() == "FAIL"
            check_text = (
                "article check"
                if check_failed or "article" in roundup_detail.lower()
                else roundup_detail
            )
            why = f" ({check_text})" if check_text else ""
            day = _latest_day(city)
            suffix = f" - {day}" if day else ""
            problems.append(
                Problem(
                    "red",
                    84,
                    f"{city.name}: weekly roundup failed{why}{suffix}",
                    "roundup",
                    city.slug,
                )
            )
        elif city.failed_meetings and not run_failed:
            count = len(city.failed_meetings)
            plural = "meeting" if count == 1 else "meetings"
            day = _latest_day(city)
            suffix = f" - {day}" if day else ""
            problems.append(
                Problem(
                    "red",
                    78,
                    f"{city.name}: {count} {plural} failed in the weekly run{suffix}",
                    "run",
                    city.slug,
                )
            )
        roundup_item = city.roundup_item
        if roundup_item is not None:
            item_status = str(roundup_item.get("status") or "")
            if item_status == "held":
                problems.append(
                    Problem(
                        "amber",
                        56,
                        f"{city.name}: roundup held for review",
                        "desk",
                        city.slug,
                    )
                )
            elif item_status == "review":
                problems.append(
                    Problem(
                        "amber",
                        55,
                        f"{city.name}: roundup waiting in review",
                        "desk",
                        city.slug,
                    )
                )
        review = city.review_older_than_3d
        if isinstance(review, dict) and int(review.get("count") or 0) > 0:
            count = int(review["count"])
            plural = "item" if count == 1 else "items"
            problems.append(
                Problem(
                    "amber",
                    45,
                    f"{city.name}: {count} {plural} waiting in review > 3 days",
                    "review",
                    city.slug,
                )
            )
        if (
            tasks_available
            and task is not None
            and task.installed
            and not task.result.ok
            and not run_failed
        ):
            problems.append(
                Problem(
                    "red",
                    62,
                    f"{city.name}: scheduled task failed ({task.result.hex_code})",
                    "task",
                    city.slug,
                )
            )

    if (
        tasks_available
        and desk_task is not None
        and desk_task.installed
        and not desk_task.result.ok
    ):
        problems.append(
            Problem("amber", 42, f"Desk task failed ({desk_task.result.hex_code})", "task")
        )
    last_backup = _dict(backups.get("last_result"))
    if (
        tasks_available
        and backup_task is not None
        and backup_task.installed
        and not backup_task.result.ok
        and str(last_backup.get("status") or "").upper() != "FAIL"
    ):
        problems.append(
            Problem("amber", 58, f"Backup task failed ({backup_task.result.hex_code})", "task")
        )
    return rank_problems(problems)
