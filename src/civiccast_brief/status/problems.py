"""Rank the dashboard's current problems and pick the overall status light."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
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
_EVIDENCE_LIMIT = 160
#: What the weekly run adds to the line of a source that is still a warning.
_BLOCKED_NOTE = re.compile(r"\(blocked (\d+ weeks? in a row; [^)]*)\)$")
_URL_HOST = re.compile(r"https?://([^/\s:?#]+)", re.IGNORECASE)


def _string_list(value: object) -> list[str]:
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _clip(text: object, limit: int = _EVIDENCE_LIMIT) -> str:
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


def _source_host(problem: str) -> str:
    match = _URL_HOST.search(problem)
    if match is not None:
        return match.group(1).lower()
    prefix = problem.split(":", 1)[0].strip().lower()
    return prefix or "unknown source"


def _source_problem_cause(problems: list[str]) -> tuple[str, str] | None:
    if not problems:
        return None
    grouped: dict[str, list[str]] = {}
    for problem in problems:
        grouped.setdefault(_source_host(problem), []).append(problem)
    ordered = sorted(grouped.items(), key=lambda entry: (-len(entry[1]), entry[0]))

    def phrase(host: str, items: list[str], *, leading_the: bool) -> str:
        count = len(items)
        noun = "document" if count == 1 else "documents"
        bot_check = any(
            "challenge page" in item.lower() or "stopped chrome" in item.lower() for item in items
        )
        if host == "unknown source":
            subject = "records site"
        else:
            subject = f"{host} records site"
        if leading_the:
            subject = f"The {subject}" if host != "unknown source" else "The records site"
        if bot_check:
            return f"{subject} blocked downloads with a bot check: {count} {noun}"
        return f"{subject} reported {count} source problem" + ("" if count == 1 else "s")

    if len(ordered) == 1:
        host, items = ordered[0]
        reason = phrase(host, items, leading_the=True)
    else:
        reason = "; ".join(phrase(host, items, leading_the=False) for host, items in ordered)
    evidence = _clip(f"source problem: {ordered[0][1][0]}")
    return _clip(reason), evidence


def _blocked_reason(problems: list[str]) -> str:
    """The sites that answered with a challenge page, and how long the run still lets them."""
    hosts = ", ".join(sorted({_source_host(problem) for problem in problems}))
    note = _BLOCKED_NOTE.search(problems[0])
    return f"{hosts}, {note[1]}" if note else hosts


def _check_failure_cause(last_run: dict[str, Any]) -> tuple[str, str] | None:
    issues = _string_list(last_run.get("check_failures"))
    if str(last_run.get("check_result") or "").upper() != "FAIL" or not issues:
        return None
    first = issues[0].rstrip(" .")
    reason = f"article check failed: {first}"
    if len(issues) > 1:
        reason += f" and {len(issues) - 1} more"
    evidence = str(last_run.get("check_evidence") or issues[0])
    return _clip(reason), _clip(evidence)


def _meeting_failure_cause(last_run: dict[str, Any]) -> tuple[str, str] | None:
    failures = _string_list(last_run.get("meeting_failures"))
    if not failures:
        return None
    first = failures[0].rstrip(" .")
    if "failed" not in first.lower():
        first = f"meeting failed: {first}"
    reason = first
    if len(failures) > 1:
        reason += f" and {len(failures) - 1} more"
    evidence = str(last_run.get("meeting_evidence") or failures[0])
    return _clip(reason), _clip(evidence)


def _traceback_cause(last_run: dict[str, Any]) -> tuple[str, str] | None:
    line = str(last_run.get("traceback") or "").strip()
    if not line:
        return None
    return _clip(line), _clip(line)


def _log_cause(last_run: dict[str, Any]) -> tuple[str, str] | None:
    for cause in (
        _check_failure_cause(last_run),
        _meeting_failure_cause(last_run),
        _source_problem_cause(_string_list(last_run.get("source_problems"))),
        _traceback_cause(last_run),
    ):
        if cause is not None:
            return cause
    return None


def _no_reason_cause(log_path: object) -> tuple[str, str]:
    path = str(log_path or "").strip()
    if not path:
        return "no reason in the log", ""
    return f"no reason in the log ({Path(path).name})", ""


def _waiting_label(since: object, now: datetime) -> str:
    text = str(since or "").strip()
    if not text:
        return ""
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return ""
    if moment.tzinfo is None:
        moment = moment.astimezone()
    current = now.astimezone() if now.tzinfo is None else now
    seconds = max(0, int((current - moment).total_seconds()))
    if seconds < 3600:
        return "less than an hour"
    if seconds < 86400:
        hours = seconds // 3600
        return f"{hours} hour" + ("" if hours == 1 else "s")
    days = seconds // 86400
    return f"{days} day" + ("" if days == 1 else "s")


def _roundup_review_reason(item: dict[str, Any], now: datetime) -> tuple[str, str]:
    title = str(item.get("title") or "Roundup").strip()
    updated = str(item.get("updated_at") or "").strip()
    waited = _waiting_label(updated, now)
    if waited:
        reason = f'Waiting in review: "{title}" ({waited})'
    else:
        reason = f'"{title}" is waiting in review'
    evidence = f"updated_at: {updated}" if updated else ""
    return _clip(reason), _clip(evidence)


def _roundup_held_reason(item: dict[str, Any]) -> tuple[str, str]:
    title = str(item.get("title") or "Roundup").strip()
    updated = str(item.get("updated_at") or "").strip()
    reason = f'"{title}" is held for review'
    evidence = f"updated_at: {updated}" if updated else ""
    return _clip(reason), _clip(evidence)


def _old_review_reason(city: CityData, now: datetime) -> tuple[str, str]:
    review = city.review_older_than_3d or {}
    count = int(review.get("count") or len(city.review_items) or 0)
    items = city.review_items
    parts: list[str] = []
    for item in items[:3]:
        title = str(item.get("title") or "").strip()
        waited = _waiting_label(item.get("updated_at") or item.get("since"), now)
        if title and waited:
            parts.append(f'"{title}" ({waited})')
        elif title:
            parts.append(f'"{title}"')
    if parts:
        remaining = max(0, count - len(parts))
        detail = ", ".join(parts)
        if remaining:
            detail += f", and {remaining} more"
        evidence = "; ".join(
            f"{item.get('title') or 'item'} since {item.get('updated_at') or item.get('since') or ''}"
            for item in items[:3]
        )
        return _clip(f"Waiting in review: {detail}"), _clip(evidence)

    title = str(review.get("oldest_title") or "").strip()
    waited = _waiting_label(review.get("oldest_since"), now)
    if title and waited:
        detail = f'"{title}" ({waited})'
    elif title:
        detail = f'"{title}"'
    elif waited:
        detail = waited
    else:
        plural = "item" if count == 1 else "items"
        detail = f"{count} {plural}" if count else "items"
    if count > 1 and (title or waited):
        detail += f", and {count - 1} more"
    evidence = f"{title} since {review.get('oldest_since') or ''}".strip() if title else ""
    return _clip(f"Waiting in review: {detail}"), _clip(evidence)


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
    now: datetime | None = None,
    unread: Sequence[str] = (),
    stale: Sequence[str] = (),
) -> list[Problem]:
    """Translate collector data into plain-English, ranked issues.

    ``unread`` names the panels that have no value yet: they are one problem, and nothing is said
    about what they hold. ``stale`` names those whose shown value is old."""
    problems: list[Problem] = []
    if unread:
        problems.append(
            Problem(
                "amber",
                76,
                f"Still being read: {', '.join(unread)}",
                "status",
                reason="The first look after a start can take some minutes; the rest is up to date",
            )
        )
    if stale:
        problems.append(
            Problem(
                "amber",
                76,
                f"No new reading for a while: {', '.join(stale)}",
                "status",
                reason="The page shows the last known values for these",
            )
        )
    if "cities" in unread:
        cities = []
    if "backups" in unread:
        backups = {}
    current = now or datetime.now().astimezone()
    if current.tzinfo is None:
        current = current.astimezone()

    if not desk.get("ok", False):
        desk_error = str(desk.get("error") or "").strip()
        desk_status = desk.get("status_code")
        if desk_error:
            desk_evidence = f"desk probe error: {desk_error}"
        elif desk_status:
            desk_evidence = f"desk probe returned HTTP {desk_status}"
        else:
            desk_evidence = ""
        problems.append(
            Problem(
                "red",
                100,
                "Desk not answering",
                "desk",
                reason="The desk health check did not answer",
                evidence=_clip(desk_evidence),
            )
        )
    if not tasks_available and "scheduled tasks" not in unread:
        problems.append(
            Problem(
                "amber",
                75,
                "Scheduled task status unavailable",
                "tasks",
                reason="Windows Task Scheduler status could not be read",
            )
        )

    desk_task = _named_task(tasks, DESK_TASK) if tasks_available else None
    backup_task = _named_task(tasks, BACKUP_TASK) if tasks_available else None
    if tasks_available:
        if desk_task is None or not desk_task.installed:
            problems.append(
                Problem(
                    "red",
                    94,
                    "Desk task not found",
                    "task",
                    reason="No installed scheduled task matches the desk task name",
                )
            )
        elif desk_task.state == "Disabled":
            problems.append(
                Problem(
                    "red",
                    95,
                    "Desk task is disabled",
                    "task",
                    reason="Windows Task Scheduler reports the desk task as Disabled",
                )
            )
        if backup_task is None or not backup_task.installed:
            problems.append(
                Problem(
                    "red",
                    92,
                    "Backup task not found",
                    "task",
                    reason="No installed scheduled task matches the backup task name",
                )
            )
        elif backup_task.state == "Disabled":
            problems.append(
                Problem(
                    "red",
                    93,
                    "Backup task is disabled",
                    "task",
                    reason="Windows Task Scheduler reports the backup task as Disabled",
                )
            )

    for city in cities:
        site = city.site or {}
        if site.get("available") and not site.get("ok"):
            status = site.get("status_code")
            detail = f"HTTP {status}" if status else "unreachable"
            reason = (
                f"The city site probe got HTTP {status}"
                if status
                else "The city site probe could not reach the site"
            )
            evidence = str(site.get("url") or site.get("error") or "")
            problems.append(
                Problem(
                    "red",
                    96,
                    f"{city.name}: site down ({detail})",
                    "site",
                    city.slug,
                    reason=_clip(reason),
                    evidence=_clip(evidence),
                )
            )
        if not city.available:
            city_error = str(city.error or "").strip()
            reason = city_error or "The city's run records could not be read"
            problems.append(
                Problem(
                    "amber",
                    50,
                    f"{city.name}: run data unavailable",
                    "city",
                    city.slug,
                    reason=_clip(reason),
                    evidence=_clip(city.folder),
                )
            )

    if backups:
        last = _optional_dict(backups.get("last_result"))
        age = _number(backups.get("age_hours"))
        if not backups.get("available"):
            error = str(backups.get("error") or "").strip()
            reason = "The backup records could not be read"
            if error:
                reason += f": {error}"
            problems.append(
                Problem(
                    "amber",
                    72,
                    "Backup unavailable",
                    "backup",
                    reason=_clip(reason),
                    evidence=_clip(backups.get("path")),
                )
            )
        elif last is None:
            problems.append(
                Problem(
                    "amber",
                    74,
                    "No backup result recorded",
                    "backup",
                    reason="No backup result has been recorded yet",
                    evidence=_clip(backups.get("path")),
                )
            )
        elif str(last.get("status") or "").upper() == "FAIL":
            day = _day_label(last.get("at"))
            suffix = f" - {day}" if day else ""
            raw_reason = str(last.get("reason") or "").strip()
            reason = (
                f"Backup failed: {raw_reason}" if raw_reason else "The last backup reported FAIL"
            )
            problems.append(
                Problem(
                    "red",
                    88,
                    f"Backup failed{suffix}",
                    "backup",
                    reason=_clip(reason),
                    evidence=_clip(last.get("raw") or raw_reason),
                )
            )
        elif age is not None and age > 26:
            problems.append(
                Problem(
                    "amber",
                    70,
                    f"Backup older than 26 h ({round(age)} h)",
                    "backup",
                    reason="The last backup is older than 26 hours",
                    evidence=_clip(f"age_hours={round(age, 1)}"),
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
                    reason="The drive has less than 10% free space",
                    evidence=_clip(f"{round(free, 1)}% free"),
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
                        reason="No installed scheduled task matches this city's weekly task",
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
                        reason="Windows Task Scheduler reports the weekly task as Disabled",
                    )
                )
        last_run = city.last_run or {}
        run_status = str(last_run.get("status") or "")
        run_failed = run_status == "failed"
        run_log = str(last_run.get("log") or "")
        if run_failed:
            code = last_run.get("exit_code")
            code_text = f"exit code {code}" if code is not None else "failed"
            day = _day_label(last_run.get("started_at") or city.latest_week)
            suffix = f" - {day}" if day else ""
            cause = _log_cause(last_run) or _no_reason_cause(run_log)
            reason, evidence = cause
            problems.append(
                Problem(
                    "red",
                    80,
                    f"{city.name}: last weekly run failed ({code_text}){suffix}",
                    "run",
                    city.slug,
                    reason=reason,
                    evidence=evidence,
                    log=run_log,
                )
            )
        elif run_status == "unknown":
            run_day = _day_label(last_run.get("started_at"))
            problems.append(
                Problem(
                    "amber",
                    79,
                    f"{city.name}: the last weekly run did not finish"
                    + (f" - {run_day}" if run_day else ""),
                    "run",
                    city.slug,
                    reason="Its log does not say how it ended; the run was most likely stopped",
                    log=run_log,
                )
            )
        if city.logs_error:
            problems.append(
                Problem(
                    "amber",
                    79,
                    f"{city.name}: the run logs could not be read",
                    "run",
                    city.slug,
                    reason=_clip(city.logs_error),
                    evidence=_clip(city.folder),
                )
            )
        deploy = city.last_deploy or {}
        if deploy and not deploy.get("ok"):
            deploy_day = _day_label(deploy.get("at"))
            problems.append(
                Problem(
                    "red",
                    83,
                    f"{city.name}: the website update failed (exit code {deploy.get('exit_code')})"
                    + (f" - {deploy_day}" if deploy_day else ""),
                    "deploy",
                    city.slug,
                    reason="The public site still shows the pages from before",
                    log=str(deploy.get("log") or ""),
                )
            )
        if city.off_site:
            count = len(city.off_site)
            what = "a change" if count == 1 else f"{count} changes"
            problems.append(
                Problem(
                    "red",
                    82,
                    f"{city.name}: {what} made on the desk {'is' if count == 1 else 'are'}"
                    " not on the website",
                    "deploy",
                    city.slug,
                    reason=_clip(city.off_site[0]["reason"]),
                    evidence=_clip("; ".join(change["title"] for change in city.off_site)),
                )
            )
        if city.desk_error:
            problems.append(
                Problem(
                    "amber",
                    60,
                    f"{city.name}: the desk database could not be read",
                    "desk",
                    city.slug,
                    reason=_clip(city.desk_error),
                    evidence=_clip(city.folder),
                )
            )
        partial = _string_list(last_run.get("partial_problems"))
        blocked = [line for line in partial if _BLOCKED_NOTE.search(line)]
        if blocked:
            day = _day_label(last_run.get("started_at"))
            count = f"{len(blocked)} source" + ("" if len(blocked) == 1 else "s")
            problems.append(
                Problem(
                    "amber",
                    55,
                    f"{city.name}: {count} blocked the reader with a challenge page"
                    + (f" - {day}" if day else ""),
                    "run",
                    city.slug,
                    reason=_clip(_blocked_reason(blocked)),
                    evidence=_clip(blocked[0]),
                    log=run_log,
                )
            )
        for field, one, many in (
            (
                "partial_problems",
                "part of its sources could not be read",
                "parts of its sources could not be read",
            ),
            (
                "document_problems",
                "meeting document could not be fetched",
                "meeting documents could not be fetched",
            ),
            (
                "audio_problems",
                "recording has less sound than its length",
                "recordings have less sound than their length",
            ),
        ):
            missed = [m for m in _string_list(last_run.get(field)) if m not in blocked]
            if not missed:
                continue
            day = _day_label(last_run.get("started_at"))
            problems.append(
                Problem(
                    "amber",
                    54,
                    f"{city.name}: {len(missed)} {one if len(missed) == 1 else many}"
                    + (f" - {day}" if day else ""),
                    "run",
                    city.slug,
                    reason=_clip(missed[0]),
                    evidence=_clip("; ".join(missed[1:])),
                    log=run_log,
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
            use_log = last_roundup_status == "failed"
            cause = _log_cause(last_run) if use_log else None
            if cause is None:
                state_error = str(roundup.get("error") or roundup_detail or "").strip()
                if state_error:
                    cause = (_clip(state_error), "")
            if cause is None:
                cause = _no_reason_cause(run_log if use_log else "")
            reason, evidence = cause
            problems.append(
                Problem(
                    "red",
                    84,
                    f"{city.name}: weekly roundup failed{why}{suffix}",
                    "roundup",
                    city.slug,
                    reason=reason,
                    evidence=evidence,
                    log=run_log if use_log else "",
                )
            )
        elif city.failed_meetings and not run_failed:
            count = len(city.failed_meetings)
            plural = "meeting" if count == 1 else "meetings"
            day = _latest_day(city)
            suffix = f" - {day}" if day else ""
            first = city.failed_meetings[0]
            title = str(first.get("title") or "Meeting").strip()
            error = str(first.get("error") or "").strip()
            reason = f"{title} failed"
            if error:
                reason += f": {error}"
            if count > 1:
                reason += f" and {count - 1} more"
            evidence = " ".join(
                part for part in (str(first.get("day") or "").strip(), title, error) if part
            )
            problems.append(
                Problem(
                    "red",
                    78,
                    f"{city.name}: {count} {plural} failed in the weekly run{suffix}",
                    "run",
                    city.slug,
                    reason=_clip(reason),
                    evidence=_clip(evidence),
                    log=run_log,
                )
            )
        for story in city.did_not_run:
            problems.append(
                Problem(
                    "amber",
                    57,
                    f"{city.name}: {story.get('title') or 'a story'} did not run",
                    "desk",
                    city.slug,
                    reason=_clip(story.get("reason") or "it failed an automated check"),
                    evidence=_clip(f"updated_at: {story.get('updated_at') or ''}"),
                )
            )
        roundup_item = city.roundup_item
        # A system hold is reported above, for as long as it is news, never as "held for review".
        if roundup_item is not None and not roundup_item.get("system_held"):
            item_status = str(roundup_item.get("status") or "")
            if item_status == "held":
                reason, evidence = _roundup_held_reason(roundup_item)
                problems.append(
                    Problem(
                        "amber",
                        56,
                        f"{city.name}: roundup held for review",
                        "desk",
                        city.slug,
                        reason=reason,
                        evidence=evidence,
                    )
                )
            elif item_status == "review":
                reason, evidence = _roundup_review_reason(roundup_item, current)
                problems.append(
                    Problem(
                        "amber",
                        55,
                        f"{city.name}: roundup waiting in review",
                        "desk",
                        city.slug,
                        reason=reason,
                        evidence=evidence,
                    )
                )
        review = city.review_older_than_3d
        if isinstance(review, dict) and int(review.get("count") or 0) > 0:
            count = int(review["count"])
            plural = "item" if count == 1 else "items"
            reason, evidence = _old_review_reason(city, current)
            problems.append(
                Problem(
                    "amber",
                    45,
                    f"{city.name}: {count} {plural} waiting in review > 3 days",
                    "review",
                    city.slug,
                    reason=reason,
                    evidence=evidence,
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
                    reason=(
                        "Windows Task Scheduler reports the last run failed "
                        f"({task.result.hex_code}: {task.result.text})"
                    ),
                    evidence=_clip(f"last result {task.result.hex_code} ({task.result.text})"),
                )
            )

    if (
        tasks_available
        and desk_task is not None
        and desk_task.installed
        and not desk_task.result.ok
    ):
        problems.append(
            Problem(
                "amber",
                42,
                f"Desk task failed ({desk_task.result.hex_code})",
                "task",
                reason=(
                    "Windows Task Scheduler reports the desk task's last run failed "
                    f"({desk_task.result.hex_code}: {desk_task.result.text})"
                ),
                evidence=_clip(
                    f"last result {desk_task.result.hex_code} ({desk_task.result.text})"
                ),
            )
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
            Problem(
                "amber",
                58,
                f"Backup task failed ({backup_task.result.hex_code})",
                "task",
                reason=(
                    "Windows Task Scheduler reports the backup task's last run failed "
                    f"({backup_task.result.hex_code}: {backup_task.result.text})"
                ),
                evidence=_clip(
                    f"last result {backup_task.result.hex_code} ({backup_task.result.text})"
                ),
            )
        )
    return rank_problems(problems)
