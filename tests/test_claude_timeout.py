"""A Claude call that hangs is stopped with everything it started, and costs one meeting only."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from civiccast_brief import claude_lock
from civiccast_brief import models as M
from civiccast_brief.article import skill
from civiccast_brief.file_lock import held
from civiccast_brief.meeting import cli as meeting_cli
from civiccast_brief.meeting import judge as J
from civiccast_brief.meeting import pipeline
from civiccast_brief.script.recap import Claim
from civiccast_brief.speech.windows_process import parent_alive, run_to_deadline

LIMIT_S = 3


def _hangs(pid) -> str:
    """A program that starts another one, which keeps the output open, and then hangs."""
    child = "import time; time.sleep(60)"
    return (
        "import pathlib, subprocess, sys, time;"
        f"p = subprocess.Popen([sys.executable, '-c', {child!r}]);"
        f"pathlib.Path({str(pid)!r}).write_text(str(p.pid));"
        "time.sleep(60)"
    )


@pytest.fixture
def stand_in(monkeypatch, tmp_path):
    """``claude`` is this Python, and the weekly run's turns are on with a lock of the test's own."""
    monkeypatch.setattr(M.shutil, "which", lambda name: sys.executable)
    monkeypatch.setenv(claude_lock.TURNS_ENV, "1")
    monkeypatch.setenv("CIVICCAST_CLAUDE_LOCK", str(tmp_path / "claude.lock"))
    return tmp_path


def _stopped_and_free(tmp_path, began: float) -> None:
    assert time.monotonic() - began < 30
    if sys.platform == "win32":
        assert not parent_alive(int((tmp_path / "pid").read_text()))
    waits: list[str] = []
    with held(tmp_path / "claude.lock", who="test", waiting="busy", say=waits.append, poll_s=0.1):
        assert waits == []


def test_a_plain_call_that_hangs_is_stopped_and_frees_the_lock(stand_in, monkeypatch):
    monkeypatch.setattr(M, "CLAUDE_TIMEOUT_S", LIMIT_S)
    began = time.monotonic()
    with pytest.raises(M.ModelCallTimeout, match="did not finish in 0.05 minutes"):
        M.run_process(["claude", "-c", _hangs(stand_in / "pid")], "PROMPT", M.child_env())
    _stopped_and_free(stand_in, began)


def test_a_writer_that_hangs_is_stopped_and_fails_that_story_only(stand_in, monkeypatch):
    M.reset_usage_limit()
    monkeypatch.setenv(M.COMMANDCODE_KEY_FILE_ENV, str(stand_in / "missing.key"))
    monkeypatch.setattr(skill, "_agent_command", lambda model: ["-c", _hangs(stand_in / "pid")])
    began = time.monotonic()
    run = skill.run_skill(
        folder=stand_in / "run", title="Council", date="November 12, 2026", media="",
        segments=(), documents="", minutes_votes="", roster="", today="today",
        model="claude-opus-5-6", timeout_s=LIMIT_S,
    )  # fmt: skip
    assert not run.ok
    assert "claude did not finish in 0.05 minutes and was stopped" in run.error
    assert "reason=timeout" in run.error
    assert "no model answered" in run.error
    _stopped_and_free(stand_in, began)
    M.reset_usage_limit()


def test_a_program_that_never_reads_a_long_prompt_is_stopped_too(tmp_path):
    began = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        run_to_deadline(
            [sys.executable, "-c", "import time; time.sleep(60)"], "x" * 5_000_000, 2, cwd=tmp_path
        )
    assert time.monotonic() - began < 30


def test_the_prompt_and_both_outputs_pass_through_as_utf_8(tmp_path):
    echo = (
        "import sys; data = sys.stdin.buffer.read(); sys.stdout.buffer.write(data);"
        "sys.stderr.buffer.write(data[:3]); sys.exit(4)"
    )
    done = run_to_deadline([sys.executable, "-c", echo], "abc é —\nsecond", 60, cwd=tmp_path)
    assert (done.returncode, done.stdout, done.stderr) == (4, "abc é —\nsecond", "abc")


def _gone(pid: int) -> bool:
    for _ in range(50):
        if not parent_alive(pid):
            return True
        time.sleep(0.1)
    return False


def _answers_and_leaves_one_running(pid) -> str:
    child = "import time; time.sleep(60)"
    return (
        "import pathlib, subprocess, sys;"
        f"p = subprocess.Popen([sys.executable, '-c', {child!r}]);"
        f"pathlib.Path({str(pid)!r}).write_text(str(p.pid));"
        "print('FULL ANSWER')"
    )


def test_a_finished_answer_is_not_lost_to_a_program_left_running(tmp_path):
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        began = time.monotonic()
        code = _answers_and_leaves_one_running(tmp_path / "pid")
        done = run_to_deadline([sys.executable, "-c", code], "", 40, cwd=tmp_path)
        assert (done.returncode, done.stdout) == (0, "FULL ANSWER\n")
        assert time.monotonic() - began < 30
        if sys.platform == "win32":
            assert _gone(int((tmp_path / "pid").read_text()))
        assert other.poll() is None, "a program that is not the child's is left alone"
    finally:
        other.kill()
        other.wait()


def test_it_works_when_the_caller_is_itself_run_this_way(tmp_path):
    inner = _answers_and_leaves_one_running(tmp_path / "pid")
    outer = (
        "import pathlib, sys;"
        "from civiccast_brief.speech.windows_process import run_to_deadline as run;"
        f"print(run([sys.executable, '-c', {inner!r}], '', 40, cwd=pathlib.Path('.')).stdout)"
    )
    env = {**os.environ, "PYTHONPATH": str(Path(M.__file__).parents[1])}
    done = run_to_deadline([sys.executable, "-c", outer], "", 60, cwd=tmp_path, env=env)
    assert done.stdout.strip() == "FULL ANSWER", done.stderr
    if sys.platform == "win32":
        assert _gone(int((tmp_path / "pid").read_text()))


def test_a_byte_that_is_not_utf_8_does_not_lose_the_answer(tmp_path):
    code = r"import sys; sys.stdout.buffer.write(b'caf\xe9 ok')"
    done = run_to_deadline([sys.executable, "-c", code], "", 60, cwd=tmp_path)
    assert done.stdout == "caf\ufffd ok"


@pytest.mark.skipif(sys.platform != "win32", reason="CREATE_NO_WINDOW exists only on Windows")
def test_it_opens_no_console(tmp_path):
    code = "import ctypes; print(ctypes.windll.kernel32.GetConsoleWindow())"
    done = run_to_deadline([sys.executable, "-c", code], "", 60, cwd=tmp_path)
    assert done.stdout == "0\n"


def _never(calls: list[str]):
    def complete(prompt: str):
        calls.append(prompt)
        raise M.ModelCallTimeout("claude did not finish in 30 minutes and was stopped")

    return complete


def test_a_hung_recap_call_ends_the_meeting_and_is_not_tried_for_every_window(tmp_path):
    from civiccast_brief.meeting import recap as R
    from civiccast_brief.meeting.roster import EXAMPLE_ROSTER, load_roster
    from civiccast_brief.meeting.transcript import Segment

    segments = [Segment(s, s + 5, "An item.", False) for s in (0, 1810, 3610)]
    calls: list[str] = []
    with pytest.raises(M.ModelCallTimeout):
        pipeline._drafts(
            out=tmp_path, cut=R.windows(segments), segments=segments, turns=[],
            roster=load_roster(EXAMPLE_ROSTER), agenda_text="", title="Meeting",
            meeting_date="2026-11-20", model="test", reuse=True, log=lambda line: None,
            video_id="meeting", complete=_never(calls),
        )  # fmt: skip
    assert len(calls) == 1


def test_a_hung_judge_ends_the_meeting_and_drops_no_claim():
    claims = [Claim(f"c{n:02d}", "t", "It passed.", "0:00:01", "it passes") for n in range(25)]
    calls: list[str] = []
    with pytest.raises(M.ModelCallTimeout):
        J.judge(claims, _never(calls))
    assert len(calls) == 1


def test_the_meeting_step_asks_to_keep_the_finished_windows_after_a_hang(monkeypatch, tmp_path):
    def hung(*args, **kwargs):
        raise M.ModelCallTimeout("claude did not finish in 30 minutes and was stopped")

    monkeypatch.setattr(meeting_cli, "run", hung)
    argv = ["run", "video", "--out", str(tmp_path)]
    assert meeting_cli.main(argv) == meeting_cli.INCOMPLETE_RECAP_EXIT


def test_an_all_timeout_recap_still_asks_to_keep_the_finished_windows(monkeypatch, tmp_path):
    from civiccast_brief import models as M

    failures = (
        M.RungFailure(M.Rung("ollama", "m"), "timeout", "timed out"),
        M.RungFailure(M.Rung("commandcode", "m"), "timeout", "timed out"),
        M.RungFailure(M.Rung("claude", "m"), "timeout", "timed out"),
    )

    def timed_out(*args, **kwargs):
        raise M.AllModelsOut("no model answered", failures)

    monkeypatch.setattr(meeting_cli, "run", timed_out)
    argv = ["run", "video", "--out", str(tmp_path)]
    assert meeting_cli.main(argv) == meeting_cli.INCOMPLETE_RECAP_EXIT


def test_all_models_out_that_is_not_all_timeout_fails_the_run(monkeypatch, tmp_path):
    from civiccast_brief import models as M

    failures = (
        M.RungFailure(M.Rung("ollama", "m"), "usage_limit", "limit"),
        M.RungFailure(M.Rung("commandcode", "m"), "no_key", "no key"),
        M.RungFailure(M.Rung("claude", "m"), "signed_out", "signed out"),
    )

    def out(*args, **kwargs):
        raise M.AllModelsOut("no model answered", failures)

    monkeypatch.setattr(meeting_cli, "run", out)
    argv = ["run", "video", "--out", str(tmp_path)]
    assert meeting_cli.main(argv) == 1
