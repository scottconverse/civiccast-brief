"""The agent writer falls back to DeepSeek at a Claude usage limit or when signed out."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from civiccast_brief import models
from civiccast_brief.article import skill
from civiccast_brief.script import llm

LIVE_LIMIT = "You've hit your 5-hour limit · resets 11:10am (America/Denver) · out of usage credits"
STORY = """The council adopts the fire code

The vote was 6-0.

The council adopted the fire code on second reading.

EDITOR FILE: NOT FOR PUBLICATION

CLAIM CHECK

Status: primary record.
"""


def limit_envelope():
    return json.dumps(
        {"type": "result", "subtype": "error", "is_error": True, "result": LIVE_LIMIT}
    )


def run(folder: Path, *, runner, fallback_runner):
    return skill.run_skill(
        folder=folder,
        title="Boulder City Council",
        date="November 12, 2026",
        media="https://example.test/meeting.mp4",
        segments=(),
        documents="",
        minutes_votes="",
        roster="",
        today="December 10, 2026",
        model="claude-opus-5-5",
        runner=runner,
        fallback_runner=fallback_runner,
    )


@pytest.fixture(autouse=True)
def _fresh_skip_window(monkeypatch):
    reset = getattr(models, "reset_usage_limit", None)
    if reset:
        reset()
    if hasattr(skill, "claude_skipped"):
        monkeypatch.setattr(skill, "claude_skipped", lambda: False)
    yield
    if reset:
        reset()


def test_usage_limit_runs_the_agent_once_more_on_deepseek(tmp_path):
    claude_calls = []

    def claude(prompt, folder, model, timeout_s):
        claude_calls.append(model)
        return 1, limit_envelope(), ""

    deepseek_calls = []

    def deepseek(prompt, folder, model, timeout_s):
        deepseek_calls.append(model)
        (folder / "story.txt").write_text(STORY, encoding="utf-8")
        return 0, json.dumps({"type": "result", "subtype": "success", "result": "done"}), ""

    result = run(tmp_path / "run", runner=claude, fallback_runner=deepseek)

    assert result.ok and result.story is not None
    assert result.story.headline == "The council adopts the fire code"
    assert claude_calls == ["claude-opus-5-5"]
    assert deepseek_calls == [llm.DEFAULT_MODEL]
    assert result.model == llm.DEFAULT_MODEL
    assert result.fallback_reason == "usage_limit"


SIGNED_OUT = "Failed to authenticate: OAuth session expired and could not be refreshed"


@pytest.mark.parametrize(
    "out",
    [json.dumps({"type": "result", "is_error": True, "result": SIGNED_OUT}), SIGNED_OUT],
)
def test_signed_out_runs_deepseek_and_tries_claude_again_next_time(tmp_path, capsys, out):
    claude_calls = []

    def claude(prompt, folder, model, timeout_s):
        claude_calls.append(model)
        return 1, out, ""

    def deepseek(prompt, folder, model, timeout_s):
        (folder / "story.txt").write_text(STORY, encoding="utf-8")
        return 0, json.dumps({"type": "result", "subtype": "success", "result": "done"}), ""

    result = run(tmp_path / "run", runner=claude, fallback_runner=deepseek)
    assert not models.claude_skipped()
    run(tmp_path / "again", runner=claude, fallback_runner=deepseek)

    assert result.ok
    assert result.model == llm.DEFAULT_MODEL
    assert result.fallback_reason == "signed_out"
    assert len(claude_calls) == 2
    assert "claude auth login" in capsys.readouterr().err


def test_a_failed_deepseek_fallback_keeps_the_signed_out_reason(tmp_path):
    def claude(prompt, folder, model, timeout_s):
        return 1, json.dumps({"is_error": True, "result": SIGNED_OUT}), ""

    def deepseek(prompt, folder, model, timeout_s):
        return 0, json.dumps({"result": "deepseek gave up"}), ""

    result = run(tmp_path / "run", runner=claude, fallback_runner=deepseek)

    assert not result.ok
    assert "reason=signed_out" in result.error
    assert "OAuth session expired" in result.error


def test_a_non_usage_limit_failure_does_not_run_deepseek(tmp_path):
    deepseek_calls = []

    def claude(prompt, folder, model, timeout_s):
        return 1, json.dumps({"is_error": True, "result": "server error 500"}), ""

    def deepseek(prompt, folder, model, timeout_s):
        deepseek_calls.append(model)
        (folder / "story.txt").write_text(STORY, encoding="utf-8")
        return 0, "{}", ""

    result = run(tmp_path / "run", runner=claude, fallback_runner=deepseek)

    assert not result.ok
    assert "server error 500" in result.error
    assert deepseek_calls == []


def test_a_429_millisecond_failure_does_not_run_deepseek(tmp_path):
    deepseek_calls = []

    def claude(prompt, folder, model, timeout_s):
        return (
            1,
            json.dumps(
                {
                    "type": "result",
                    "subtype": "error",
                    "is_error": True,
                    "result": "server error 500",
                    "duration_ms": 429,
                }
            ),
            "",
        )

    def deepseek(prompt, folder, model, timeout_s):
        deepseek_calls.append(model)
        (folder / "story.txt").write_text(STORY, encoding="utf-8")
        return 0, "{}", ""

    result = run(tmp_path / "run", runner=claude, fallback_runner=deepseek)

    assert not result.ok
    assert "server error 500" in result.error
    assert deepseek_calls == []


def test_a_failed_deepseek_fallback_keeps_the_usage_limit_reason(tmp_path):
    def claude(prompt, folder, model, timeout_s):
        return 1, limit_envelope(), ""

    def deepseek(prompt, folder, model, timeout_s):
        raise OSError("ollama is not running")

    result = run(tmp_path / "run", runner=claude, fallback_runner=deepseek)

    assert not result.ok
    assert "ollama is not running" in result.error
    assert "5-hour limit" in result.error


def test_a_deepseek_fallback_that_writes_no_story_keeps_the_usage_limit_reason(tmp_path):
    def claude(prompt, folder, model, timeout_s):
        return 1, limit_envelope(), ""

    def deepseek(prompt, folder, model, timeout_s):
        return 0, json.dumps({"result": "deepseek gave up"}), ""

    result = run(tmp_path / "run", runner=claude, fallback_runner=deepseek)

    assert not result.ok
    assert "deepseek gave up" in result.error
    assert "5-hour limit" in result.error


def test_a_seen_usage_limit_sends_the_next_agent_run_straight_to_deepseek(tmp_path, monkeypatch):
    models.note_usage_limit(LIVE_LIMIT)
    monkeypatch.setattr(skill, "claude_skipped", models.claude_skipped)
    claude_calls = []

    def claude(prompt, folder, model, timeout_s):
        claude_calls.append(model)
        return 0, "{}", ""

    def deepseek(prompt, folder, model, timeout_s):
        (folder / "story.txt").write_text(STORY, encoding="utf-8")
        return 0, json.dumps({"type": "result", "subtype": "success", "result": "done"}), ""

    result = run(tmp_path / "run", runner=claude, fallback_runner=deepseek)

    assert result.ok
    assert claude_calls == []
    assert result.model == llm.DEFAULT_MODEL
