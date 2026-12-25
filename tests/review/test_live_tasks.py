"""Is this folder the live one? Only if an enabled scheduled task here runs its own script."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from civiccast_brief.review import live_tasks, weekly_task

SCRIPT = Path("C:/dev/scratch/weekly-boulder/weekly-boulder.ps1")
ACTION = (
    r"C:\Python312\pythonw.exe C:\repo\ops\run-weekly-task.py C:\pwsh.exe -NoProfile "
    r"-ExecutionPolicy Bypass -File C:\dev\scratch\weekly-boulder\weekly-boulder.ps1"
)


def answers(*tasks: tuple[bool, str], code: int = 0, err: str = ""):
    """Task Scheduler with these (enabled, action) tasks."""
    calls = []

    def run(argv):
        calls.append(list(argv))
        rows = [{"enabled": enabled, "action": action} for enabled, action in tasks]
        return code, json.dumps({"tasks": rows}), err

    run.calls = calls
    return run


@pytest.mark.parametrize(
    "action",
    [
        ACTION,
        ACTION.upper(),
        ACTION.replace(r"C:\dev", "C:/dev"),
        r'pwsh.exe -File "C:\dev\scratch\weekly-boulder\weekly-boulder.ps1" -Days 14',
        r"pwsh.exe -File 'C:\dev\scratch\weekly-boulder\weekly-boulder.ps1'",
    ],
)
def test_an_enabled_task_that_runs_this_very_script_makes_the_folder_live(action):
    assert live_tasks.problem(SCRIPT, answers((True, "notepad.exe"), (True, action))) == ""


@pytest.mark.parametrize(
    "tasks",
    [
        [],
        [(False, ACTION)],  # the old computer: same tasks, same folders, disabled
        [(True, ACTION.replace("scratch", "scratch-copy"))],
        [(True, ACTION + ".bak")],
        [(True, "pwsh.exe -File weekly-boulder.ps1")],
        [(True, r"pwsh.exe -File D:\old\C:\dev\scratch\weekly-boulder\weekly-boulder.ps1x")],
    ],
)
def test_any_other_folder_is_a_copy_and_the_reason_says_so(tasks):
    said = live_tasks.problem(SCRIPT, answers(*tasks))
    assert "no enabled scheduled task" in said and "weekly-boulder.ps1" in said
    # Both ways this can happen, and what to do about each.
    assert "If the city's weekly task was turned off here, turn it on in Task Scheduler" in said
    assert "and press again" in said
    assert "use the desk on that computer" in said


@pytest.mark.parametrize(
    "runner",
    [
        answers(code=1, err="Access is denied"),
        lambda argv: (0, "", ""),
        lambda argv: (0, "not json", ""),
        lambda argv: (0, "{}", ""),
    ],
)
def test_a_question_that_fails_is_never_taken_for_an_answer(runner):
    said = live_tasks.problem(SCRIPT, runner)
    assert "could not read this computer's scheduled tasks" in said
    assert "copy" not in said


def test_the_desk_s_answer_is_shared_kept_and_asked_again_later():
    now = [0.0]
    run = answers((True, ACTION))
    tasks = live_tasks.LiveTasks(run, clock=lambda: now[0], start=lambda work: work())
    assert tasks.problem(SCRIPT) == ""
    assert "no enabled" in tasks.problem(SCRIPT.with_name("weekly-erie.ps1"))
    assert len(run.calls) == 1  # one question serves every city and page
    now[0] = live_tasks.ASK_AGAIN_S + 1
    tasks.problem(SCRIPT)
    assert len(run.calls) == 2


def test_a_page_never_waits_for_the_first_answer():
    waiting = []
    tasks = live_tasks.LiveTasks(answers((False, ACTION)), start=waiting.append)
    assert tasks.problem(SCRIPT) == ""  # not known yet; the publish itself asks before it starts
    tasks.problem(SCRIPT)
    assert len(waiting) == 1
    waiting[0]()
    assert "no enabled" in tasks.problem(SCRIPT)


def test_a_powershell_that_hangs_or_is_missing_is_an_error_not_a_wait(monkeypatch):
    monkeypatch.setattr(weekly_task, "TIMEOUT_S", 0.5)
    code, _, err = weekly_task.run_powershell([sys.executable, "-c", "import time; time.sleep(30)"])
    assert code != 0 and "did not answer" in err
    code, _, err = weekly_task.run_powershell(["no-such-program-here"])
    assert code != 0 and err


@pytest.mark.skipif(sys.platform != "win32", reason="asks Windows Task Scheduler")
def test_the_real_question_is_one_windows_answers():
    """Reads only. No task runs a script by this name, so the answer is a clean no."""
    said = live_tasks.problem(Path("C:/no-such-folder-4711/weekly-none.ps1"))
    assert "no enabled scheduled task" in said
