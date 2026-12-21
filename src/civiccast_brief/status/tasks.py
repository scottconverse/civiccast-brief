"""Read Windows scheduled-task state without ever opening a console window."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal, cast

from civiccast_brief.review import weekly_task
from civiccast_brief.status.models import (
    BACKUP_TASK,
    CITIES,
    DESK_TASK,
    TASK_ALREADY_RUNNING,
    TASK_NEVER_RUN,
    TASK_RUNNING,
    WEEKLY_TASK_PREFIX,
    city_name,
)

WEEKLY_TASK_NAMES: Final[tuple[str, ...]] = tuple(
    f"{WEEKLY_TASK_PREFIX} ({city_name(city)})" for city in CITIES
)
TASK_NAMES: Final[tuple[str, ...]] = WEEKLY_TASK_NAMES + (DESK_TASK, BACKUP_TASK)

TaskState = Literal["Ready", "Running", "Disabled", "Queued", "Unknown"]
_CANONICAL_TASK_STATES: Final[dict[str, TaskState]] = {
    "ready": "Ready",
    "running": "Running",
    "disabled": "Disabled",
    "queued": "Queued",
    "unknown": "Unknown",
}


def normalize_task_state(value: object) -> TaskState:
    """Map Task Scheduler states to the five canonical dashboard values."""
    return _CANONICAL_TASK_STATES.get(str(value or "").strip().lower(), "Unknown")


@dataclass(frozen=True)
class TaskResult:
    """A Task Scheduler LastTaskResult translated for people."""

    code: int | None
    ok: bool
    running: bool
    text: str

    @property
    def hex_code(self) -> str:
        if self.code is None:
            return ""
        return f"0x{self.code & 0xFFFFFFFF:08X}"


@dataclass(frozen=True)
class TaskInfo:
    """One scheduled task's last known state."""

    name: str
    installed: bool
    state: TaskState = "Unknown"
    last_run: datetime | None = None
    last_result: int | None = None
    next_run: datetime | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "state", normalize_task_state(self.state))
        if not self.installed or self.state == "Disabled":
            # Get-ScheduledTaskInfo can still report NextRunTime for a disabled task.
            object.__setattr__(self, "next_run", None)

    @property
    def result(self) -> TaskResult:
        return parse_task_result(self.last_result)

    def to_dict(self) -> dict[str, object]:
        result = self.result
        return {
            "name": self.name,
            "installed": self.installed,
            "state": self.state,
            "last_run": self.last_run.isoformat() if self.last_run else None,
            "last_result": self.last_result,
            "last_result_hex": result.hex_code,
            "last_result_text": result.text,
            "last_result_ok": result.ok,
            "running": result.running,
            "next_run": self.next_run.isoformat() if self.next_run else None,
        }


def _as_int(value: object) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text, 0)
    except ValueError:
        try:
            return int(text, 10)
        except ValueError:
            return None


def parse_task_result(value: object) -> TaskResult:
    """Translate 0, running, never-run and already-running codes as non-errors.

    Task Scheduler reports ``0x800710E0`` when the desk task is already running. It is
    displayed as "already running", not as a failure. ``0x41301`` is running too, and
    ``0x41303`` means a task has not run yet.
    """
    code = _as_int(value)
    if code is None:
        return TaskResult(None, True, False, "not run yet")
    unsigned = code & 0xFFFFFFFF
    if unsigned == 0:
        return TaskResult(code, True, False, "ok")
    if unsigned == TASK_RUNNING:
        return TaskResult(code, True, True, "running")
    if unsigned == TASK_ALREADY_RUNNING:
        return TaskResult(code, True, True, "already running")
    if unsigned == TASK_NEVER_RUN:
        return TaskResult(code, True, False, "not run yet")
    return TaskResult(code, False, False, f"failed (0x{unsigned:08X})")


def _moment(value: object) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return moment if moment.year >= 2000 else None


def _one_task(item: dict[str, Any]) -> TaskInfo:
    name = str(item.get("name") or "")
    installed = bool(item.get("installed"))
    state = normalize_task_state(item.get("state"))
    if not installed:
        return TaskInfo(name=name, installed=False, state=state)
    return TaskInfo(
        name=name,
        installed=True,
        state=state,
        last_run=_moment(item.get("last_run") or item.get("last")),
        last_result=_as_int(
            item.get("last_result") if "last_result" in item else item.get("result")
        ),
        next_run=None if state == "Disabled" else _moment(item.get("next_run") or item.get("next")),
    )


def parse_task_info(raw: str | dict[str, Any] | list[dict[str, Any]]) -> dict[str, TaskInfo]:
    """Parse the JSON PowerShell emits for the dashboard's task list."""
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return {}
        try:
            data: object = json.loads(text)
        except ValueError:
            # Be tolerant of a leading warning before the JSON line.
            data = None
            for line in reversed(text.splitlines()):
                try:
                    data = json.loads(line)
                    break
                except ValueError:
                    continue
            if data is None:
                return {}
    else:
        data = raw
    items: list[object]
    data_dict = cast(dict[str, Any], data) if isinstance(data, dict) else None
    if data_dict is not None:
        value = data_dict.get("value")
        if isinstance(value, list):
            items = cast(list[object], value)
        else:
            items = [data_dict]
    elif isinstance(data, list):
        items = cast(list[object], data)
    else:
        return {}
    result: dict[str, TaskInfo] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        info = _one_task(cast(dict[str, Any], item))
        if info.name:
            result[info.name] = info
    return result


def status_script(names: tuple[str, ...] = TASK_NAMES) -> str:
    """PowerShell that emits one JSON object for all monitored scheduled tasks."""
    quoted = ",".join("'" + name.replace("'", "''") + "'" for name in names)
    return "\n".join(
        [
            "$ErrorActionPreference = 'Stop'",
            f"$names = @({quoted})",
            "$rows = foreach ($name in $names) {",
            "  $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue",
            "  if ($null -eq $task) {",
            (
                "    [pscustomobject]@{ name = $name; installed = $false; state = '';"
                " last_run = ''; last_result = $null; next_run = '' }"
            ),
            "    continue",
            "  }",
            "  $info = $task | Get-ScheduledTaskInfo",
            "  $next = ''; if ($info.NextRunTime) { $next = $info.NextRunTime.ToString('o') }",
            "  $last = ''; if ($info.LastRunTime) { $last = $info.LastRunTime.ToString('o') }",
            (
                "  $result = $null; if ($null -ne $info.LastTaskResult) {"
                " $result = [long][uint32]$info.LastTaskResult }"
            ),
            (
                "  [pscustomobject]@{ name = $name; installed = $true;"
                " state = [string]$task.State; last_run = $last; last_result = $result;"
                " next_run = $next }"
            ),
            "}",
            "ConvertTo-Json -InputObject @($rows) -Compress",
        ]
    )


def read_tasks(runner: weekly_task.TaskRunner = weekly_task.run_powershell) -> dict[str, TaskInfo]:
    """Read all task states through one hidden PowerShell call.

    ``weekly_task.run_powershell`` starts PowerShell with the shared ``CREATE_NO_WINDOW`` flags,
    so this never opens a console window.
    """
    argv = [
        weekly_task.POWERSHELL,
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        status_script(),
    ]
    code, out, err = runner(argv)
    if code != 0:
        raise RuntimeError(
            f"Task Scheduler returned code {code}: {' '.join((err or out).split())[:240]}"
        )
    return parse_task_info(out)


def _named_task(tasks: dict[str, TaskInfo], name: str) -> TaskInfo | None:
    wanted = name.lower()
    for key, task in tasks.items():
        if key.lower() == wanted or task.name.lower() == wanted:
            return task
    return None


def _all_weekly_tasks_disabled(tasks: dict[str, TaskInfo]) -> bool:
    for name in WEEKLY_TASK_NAMES:
        task = _named_task(tasks, name)
        if task is None or not task.installed or task.state != "Disabled":
            return False
    return True


def next_scheduled_run(tasks: dict[str, TaskInfo], now: datetime) -> dict[str, object] | None:
    """The soonest future run, preferring a city's weekly task for the header."""
    if _all_weekly_tasks_disabled(tasks):
        return None
    current = now.astimezone() if now.tzinfo is None else now
    candidates: list[tuple[datetime, TaskInfo, str, str]] = []
    for task in tasks.values():
        if not task.installed or task.state == "Disabled" or task.next_run is None:
            continue
        next_run = task.next_run
        if next_run.tzinfo is None:
            next_run = next_run.astimezone()
        if next_run <= current:
            continue
        if task.name.startswith(WEEKLY_TASK_PREFIX + " ("):
            city = task.name.removeprefix(WEEKLY_TASK_PREFIX + " (").removesuffix(")")
            kind = "weekly"
        elif task.name == BACKUP_TASK:
            city, kind = "Backup", "backup"
        elif task.name == DESK_TASK:
            city, kind = "Desk", "desk"
        else:
            city, kind = task.name, "task"
        candidates.append((next_run, task, city, kind))
    if not candidates:
        return None
    city_candidates = [entry for entry in candidates if entry[3] == "weekly"]
    chosen = min(city_candidates or candidates, key=lambda entry: entry[0])
    when, task, city, kind = chosen
    return {
        "at": when.isoformat(),
        "task": task.name,
        "city": city,
        "kind": kind,
    }


def next_scheduled_run_note(tasks: dict[str, TaskInfo]) -> str | None:
    """Distinguish a fully disabled weekly schedule from generic no-upcoming-run."""
    return "No enabled weekly runs" if _all_weekly_tasks_disabled(tasks) else None
