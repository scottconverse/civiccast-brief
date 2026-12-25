"""Is this folder the live one? The answer is in this computer's Task Scheduler.

A live city's weekly script also holds its Cloudflare settings. When a city moves to another
computer, the old folder stays behind with the same script and the same settings, and a desk
opened there would put the old state over the live site. Only the computer that runs a city has
an enabled scheduled task whose action runs that very script; the old one has it disabled. When
Task Scheduler cannot be read, that is said, and nothing is published on a guess.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Final

from civiccast_brief.review import weekly_task

#: How long the desk keeps an answer before it asks again.
ASK_AGAIN_S: Final = 5 * 60.0

_SCRIPT: Final = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$tasks = @(Get-ScheduledTask | ForEach-Object {
  $task = $_
  foreach ($action in $task.Actions) {
    $line = "$($action.Execute) $($action.Arguments)"
    if ($line -like '*.ps1*') {
      @{ enabled = "$($task.State)" -ne 'Disabled'
         action = [Environment]::ExpandEnvironmentVariables($line) }
    }
  }
})
ConvertTo-Json -Compress -Depth 4 @{ tasks = $tasks }
"""


def _enabled_actions(runner: weekly_task.TaskRunner) -> list[str]:
    """The command line of every enabled task here that runs a PowerShell script."""
    text = weekly_task.call(runner, _SCRIPT).strip()
    try:
        rows = json.loads(text.splitlines()[-1])["tasks"]
        return [str(row["action"]) for row in rows if row["enabled"]]
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        raise weekly_task.WeeklyTaskError("Task Scheduler's answer was not readable") from exc


def _plain(path: str) -> str:
    return path.replace("/", "\\").casefold()


def _verdict(script: Path, actions: list[str]) -> str:
    whole_path = re.compile(rf"(?<![^\s\"'=]){re.escape(_plain(str(script)))}(?![^\s\"'])")
    if any(whole_path.search(_plain(action)) for action in actions):
        return ""
    return (
        f"this computer has no enabled scheduled task that runs {script}. If the city's weekly "
        "task was turned off here, turn it on in Task Scheduler and press again. If this folder "
        "is an old copy of a city that now runs on another computer, use the desk on that computer"
    )


def _unknown(exc: Exception) -> str:
    return f"could not read this computer's scheduled tasks ({str(exc).rstrip('.')})"


def problem(script: Path, runner: weekly_task.TaskRunner = weekly_task.run_powershell) -> str:
    """Why this folder must not update the live site, or "" when it is the live one."""
    try:
        return _verdict(script, _enabled_actions(runner))
    except weekly_task.WeeklyTaskError as exc:
        return _unknown(exc)


class LiveTasks:
    """The desk's shared answer, so a page never waits for PowerShell and cities do not each
    ask. Until the first answer comes it reports no problem: the publish asks for itself."""

    def __init__(
        self,
        runner: weekly_task.TaskRunner = weekly_task.run_powershell,
        *,
        clock: Callable[[], float] = time.monotonic,
        start: Callable[[Callable[[], None]], object] | None = None,
    ) -> None:
        self._runner = runner
        self._clock = clock
        self._start = start or (lambda work: threading.Thread(target=work, daemon=True).start())
        self._lock = threading.Lock()
        self._answer: list[str] | Exception | None = None
        self._asked: float | None = None

    def problem(self, script: Path) -> str:
        now = self._clock()
        with self._lock:
            due = self._asked is None or now - self._asked > ASK_AGAIN_S
            if due:
                self._asked = now
        if due:
            self._start(self._ask)
        answer = self._answer
        if answer is None:
            return ""
        return _unknown(answer) if isinstance(answer, Exception) else _verdict(script, answer)

    def forget(self) -> None:
        """Ask again at the next look."""
        self._asked = None

    def _ask(self) -> None:
        try:
            self._answer = _enabled_actions(self._runner)
        except weekly_task.WeeklyTaskError as exc:
            self._answer = exc
