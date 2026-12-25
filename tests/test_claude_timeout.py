"""A Claude call that hangs is stopped with everything it started, and costs one meeting only."""

from __future__ import annotations

import subprocess
import sys
import time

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
    monkeypatch.setattr(skill, "_agent_command", lambda model: ["-c", _hangs(stand_in / "pid")])
    began = time.monotonic()
    run = skill.run_skill(
        folder=stand_in / "run", title="Council", date="November 12, 2026", media="",
        segments=(), documents="", minutes_votes="", roster="", today="today",
        model="claude-opus-5-5", timeout_s=LIMIT_S,
    )  # fmt: skip
    assert not run.ok
    assert run.error == ("the writer failed: claude did not finish in 0.05 minutes and was stopped")
    _stopped_and_free(stand_in, began)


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
