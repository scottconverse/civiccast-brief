"""The agent writer tries Ollama, then Command Code, then Claude, and stops when a rung is out."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from civiccast_brief import models
from civiccast_brief.article import skill
from civiccast_brief.script import llm

LIVE_LIMIT = "You've hit your 5-hour limit · resets 11:10am (America/Denver) · out of usage credits"
SIGNED_OUT = "Failed to authenticate: OAuth session expired and could not be refreshed"
STORY = """The council adopts the fire code

The vote was 6-0.

The council adopted the fire code on second reading.

EDITOR FILE: NOT FOR PUBLICATION

CLAIM CHECK

Status: primary record.
"""

OK_ENVELOPE = json.dumps({"type": "result", "subtype": "success", "result": "done"})


def failure_envelope(text=LIVE_LIMIT):
    return json.dumps({"type": "result", "subtype": "error", "is_error": True, "result": text})


def with_key(tmp_path: Path, monkeypatch, key="test-commandcode-key"):
    path = tmp_path / "commandcode.key"
    path.write_text(key + "\n", encoding="utf-8")
    monkeypatch.setenv(models.COMMANDCODE_KEY_FILE_ENV, str(path))
    return key


def with_opencode_key(tmp_path: Path, monkeypatch, key="test-opencode-key"):
    path = tmp_path / "opencodego.key"
    path.write_text(key + "\n", encoding="utf-8")
    monkeypatch.setenv(models.OPENCODE_KEY_FILE_ENV, str(path))
    return key


def run(
    folder: Path,
    *,
    runner=None,
    fallback_runner=None,
    commandcode_runner=None,
    opencode_runner=None,
    ollama_runner=None,
    model="",
):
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
        model=model,
        runner=runner,
        fallback_runner=fallback_runner,
        commandcode_runner=commandcode_runner,
        opencode_runner=opencode_runner,
        ollama_runner=ollama_runner,
    )


@pytest.fixture(autouse=True)
def _fresh_ladder(tmp_path, monkeypatch):
    models.reset_usage_limit()
    monkeypatch.setenv(models.COMMANDCODE_KEY_FILE_ENV, str(tmp_path / "missing.key"))
    monkeypatch.setenv(models.OPENCODE_KEY_FILE_ENV, str(tmp_path / "missing-opencode.key"))
    yield
    models.reset_usage_limit()


def writes_story(calls):
    def agent(prompt, folder, model, timeout_s):
        calls.append(model)
        (folder / "story.txt").write_text(STORY, encoding="utf-8")
        return 0, OK_ENVELOPE, ""

    return agent


def returns_failure(calls, out):
    def agent(prompt, folder, model, timeout_s):
        calls.append(model)
        return 1, out, ""

    return agent


def test_the_ollama_cli_runs_first_and_claude_is_not_asked(tmp_path):
    ollama_calls, command_calls, claude_calls = [], [], []
    result = run(
        tmp_path / "run",
        ollama_runner=writes_story(ollama_calls),
        commandcode_runner=returns_failure(command_calls, failure_envelope()),
        runner=returns_failure(claude_calls, failure_envelope()),
    )

    assert result.ok and result.story is not None
    assert result.story.headline == "The council adopts the fire code"
    assert ollama_calls == [llm.DEFAULT_MODEL]
    assert command_calls == [] and claude_calls == []
    assert (result.provider, result.model) == ("ollama", llm.DEFAULT_MODEL)
    assert result.fallback_reason == "" and result.fallback_from == ""


def test_ollama_out_runs_the_agent_on_commandcode(tmp_path, monkeypatch, capsys):
    with_key(tmp_path, monkeypatch, "test-key")
    ollama_calls, command_calls, claude_calls = [], [], []
    result = run(
        tmp_path / "run",
        ollama_runner=returns_failure(ollama_calls, failure_envelope()),
        commandcode_runner=writes_story(command_calls),
        runner=returns_failure(claude_calls, failure_envelope()),
    )

    assert result.ok and result.story is not None
    assert ollama_calls == [llm.DEFAULT_MODEL]
    assert command_calls == [models.COMMANDCODE_MODEL]
    assert claude_calls == []
    assert (result.provider, result.model) == ("commandcode", models.COMMANDCODE_MODEL)
    assert result.fallback_reason == "usage_limit"
    assert result.fallback_from == f"ollama:{llm.DEFAULT_MODEL}"
    assert "reason=usage_limit" in capsys.readouterr().err


def test_commandcode_out_goes_to_claude_with_opus(tmp_path, monkeypatch):
    with_key(tmp_path, monkeypatch, "test-key")
    ollama_calls, command_calls, claude_calls = [], [], []
    result = run(
        tmp_path / "run",
        ollama_runner=returns_failure(ollama_calls, failure_envelope()),
        commandcode_runner=returns_failure(command_calls, failure_envelope(SIGNED_OUT)),
        runner=writes_story(claude_calls),
    )

    assert result.ok and result.story is not None
    assert claude_calls == ["claude-opus-5-6"]
    assert (result.provider, result.model) == ("claude", "claude-opus-5-6")
    assert result.fallback_reason == "no_key"
    assert result.fallback_from == f"opencode:{models.OPENCODE_MODEL}"


@pytest.mark.parametrize(
    "out",
    [failure_envelope(SIGNED_OUT), SIGNED_OUT],
)
def test_signed_out_runs_the_next_rung_and_tries_ollama_again_next_time(
    tmp_path, monkeypatch, capsys, out
):
    with_key(tmp_path, monkeypatch, "test-key")
    ollama_calls, command_calls = [], []
    result = run(
        tmp_path / "run",
        ollama_runner=returns_failure(ollama_calls, out),
        commandcode_runner=writes_story(command_calls),
    )
    assert not models.claude_skipped()
    run(
        tmp_path / "again",
        ollama_runner=returns_failure(ollama_calls, out),
        commandcode_runner=writes_story(command_calls),
    )

    assert result.ok
    assert result.provider == "commandcode"
    assert result.model == models.COMMANDCODE_MODEL
    assert result.fallback_reason == "signed_out"
    assert len(ollama_calls) == 2
    assert len(command_calls) == 2


def test_a_missing_commandcode_key_goes_straight_to_claude(tmp_path, capsys):
    ollama_calls, command_calls, claude_calls = [], [], []
    result = run(
        tmp_path / "run",
        ollama_runner=returns_failure(ollama_calls, failure_envelope()),
        commandcode_runner=writes_story(command_calls),
        runner=writes_story(claude_calls),
    )

    assert result.ok
    assert command_calls == []
    assert claude_calls == ["claude-opus-5-6"]
    assert (result.provider, result.model) == ("claude", "claude-opus-5-6")
    assert result.fallback_reason == "no_key"
    assert result.fallback_from == f"opencode:{models.OPENCODE_MODEL}"
    assert "no key file" in capsys.readouterr().err


def test_all_out_names_every_rung_and_reason(tmp_path, monkeypatch):
    with_key(tmp_path, monkeypatch, "test-key")
    ollama_calls, command_calls, claude_calls = [], [], []
    result = run(
        tmp_path / "run",
        ollama_runner=returns_failure(ollama_calls, failure_envelope()),
        commandcode_runner=returns_failure(command_calls, failure_envelope("HTTP 500 error")),
        runner=returns_failure(claude_calls, failure_envelope(SIGNED_OUT)),
    )

    assert not result.ok
    assert "ollama:" in result.error and "reason=usage_limit" in result.error
    assert "5-hour limit" in result.error
    assert f"commandcode:{models.COMMANDCODE_MODEL}" in result.error
    assert "reason=server_error" in result.error
    assert "claude:claude-opus-5-6" in result.error
    assert "reason=signed_out" in result.error
    assert "OAuth session expired" in result.error
    assert command_calls == [models.COMMANDCODE_MODEL]
    assert claude_calls == ["claude-opus-5-6"]


def test_a_failed_call_with_a_plain_message_steps_down_to_the_next_rung(tmp_path, monkeypatch):
    with_key(tmp_path, monkeypatch, "test-key")
    ollama_calls, command_calls, claude_calls = [], [], []
    result = run(
        tmp_path / "run",
        ollama_runner=returns_failure(ollama_calls, failure_envelope("bad request 400")),
        commandcode_runner=writes_story(command_calls),
        runner=writes_story(claude_calls),
    )

    assert result.ok
    assert result.provider == "commandcode"
    assert result.fallback_reason == "error"
    assert command_calls == [models.COMMANDCODE_MODEL]
    assert claude_calls == []


def test_a_429_millisecond_failure_steps_down_without_a_usage_skip(tmp_path, monkeypatch):
    with_key(tmp_path, monkeypatch, "test-key")
    out = json.dumps(
        {
            "type": "result",
            "subtype": "error",
            "is_error": True,
            "result": "bad request 400",
            "duration_ms": 429,
        }
    )
    ollama_calls, command_calls = [], []
    result = run(
        tmp_path / "run",
        ollama_runner=returns_failure(ollama_calls, out),
        commandcode_runner=writes_story(command_calls),
    )

    assert result.ok
    assert result.provider == "commandcode"
    assert result.fallback_reason == "error"
    assert command_calls == [models.COMMANDCODE_MODEL]
    assert models.skipped_reason("ollama") == ""


def test_a_deepseek_story_that_writes_no_story_keeps_its_reason(tmp_path, monkeypatch):
    with_key(tmp_path, monkeypatch, "test-key")
    ollama_calls, command_calls = [], []

    def gave_up(prompt, folder, model, timeout_s):
        command_calls.append(model)
        return 0, json.dumps({"result": "deepseek gave up"}), ""

    result = run(
        tmp_path / "run",
        ollama_runner=returns_failure(ollama_calls, failure_envelope()),
        commandcode_runner=gave_up,
    )

    assert not result.ok
    assert "deepseek gave up" in result.error
    assert "5-hour limit" in result.error
    assert command_calls == [models.COMMANDCODE_MODEL]


def test_a_failed_all_out_names_the_last_fallback_reason(tmp_path):
    ollama_calls, claude_calls = [], []
    result = run(
        tmp_path / "run",
        ollama_runner=returns_failure(ollama_calls, failure_envelope(SIGNED_OUT)),
        runner=returns_failure(claude_calls, failure_envelope(SIGNED_OUT)),
    )

    assert not result.ok
    assert "reason=signed_out" in result.error
    assert "reason=no_key" in result.error
    assert "OAuth session expired" in result.error
    assert claude_calls == ["claude-opus-5-6"]


def test_a_seen_usage_limit_skips_ollama_on_the_next_agent_run(tmp_path, monkeypatch):
    with_key(tmp_path, monkeypatch, "test-key")
    models.note_usage_limit(LIVE_LIMIT, provider="ollama")
    ollama_calls, command_calls = [], []
    result = run(
        tmp_path / "run",
        ollama_runner=writes_story(ollama_calls),
        commandcode_runner=writes_story(command_calls),
    )

    assert result.ok
    assert ollama_calls == []
    assert command_calls == [models.COMMANDCODE_MODEL]
    assert result.provider == "commandcode"
    assert result.fallback_reason == "usage_limit"


@pytest.mark.parametrize(
    ("code", "out"),
    [
        (1, OK_ENVELOPE),
        (0, failure_envelope(LIVE_LIMIT)),
    ],
)
def test_a_failed_cli_call_that_left_a_story_deletes_it_and_steps_down(
    tmp_path, monkeypatch, code, out
):
    with_key(tmp_path, monkeypatch, "test-key")
    ollama_calls, command_calls = [], []

    def partial(prompt, folder, model, timeout_s):
        ollama_calls.append(model)
        (folder / "story.txt").write_text("a partial story", encoding="utf-8")
        return code, out, ""

    def good(prompt, folder, model, timeout_s):
        command_calls.append(model)
        assert not (folder / "story.txt").exists()
        (folder / "story.txt").write_text(STORY, encoding="utf-8")
        return 0, OK_ENVELOPE, ""

    result = run(
        tmp_path / "run",
        ollama_runner=partial,
        commandcode_runner=good,
    )

    assert result.ok and result.story is not None
    assert result.story.headline == "The council adopts the fire code"
    assert ollama_calls == [llm.DEFAULT_MODEL]
    assert command_calls == [models.COMMANDCODE_MODEL]
    assert result.provider == "commandcode"
    assert result.fallback_reason in ("usage_limit", "error")


def test_an_explicit_model_is_tried_first_then_the_rest_of_the_ladder(tmp_path):
    ollama_calls, command_calls, claude_calls = [], [], []
    result = run(
        tmp_path / "run",
        model="claude-opus-5-5",
        ollama_runner=writes_story(ollama_calls),
        commandcode_runner=writes_story(command_calls),
        runner=writes_story(claude_calls),
    )

    assert result.ok and result.story is not None
    assert ollama_calls == [] and command_calls == []
    assert claude_calls == ["claude-opus-5-6"]
    assert (result.provider, result.model) == ("claude", "claude-opus-5-6")


def test_the_claude_sign_in_token_never_appears_in_a_failed_writer_error(
    tmp_path, monkeypatch, capsys
):
    sign_in = "oauth-sign-in-fake-0123456789"
    shaped = "sk-ant-api03-fake-key-9876543210"
    monkeypatch.setenv(models.SIGN_IN_TOKEN, sign_in)
    ollama_calls, claude_calls = [], []

    def failing_claude(prompt, folder, model, timeout_s):
        claude_calls.append(model)
        return (
            1,
            failure_envelope(f"failed with {sign_in} and {shaped}"),
            f"stderr carried {sign_in} and {shaped}",
        )

    result = run(
        tmp_path / "run",
        ollama_runner=returns_failure(ollama_calls, failure_envelope()),
        runner=failing_claude,
    )

    assert not result.ok
    assert claude_calls == ["claude-opus-5-6"]
    assert sign_in not in result.error and shaped not in result.error
    assert "***" in result.error
    log = capsys.readouterr().err
    assert sign_in not in log and shaped not in log


def test_opencode_answers_when_ollama_and_commandcode_are_out(tmp_path, monkeypatch):
    with_key(tmp_path, monkeypatch, "test-key")
    with_opencode_key(tmp_path, monkeypatch, "opencode-key")
    ollama_calls, command_calls, opencode_calls, claude_calls = [], [], [], []
    result = run(
        tmp_path / "run",
        ollama_runner=returns_failure(ollama_calls, failure_envelope()),
        commandcode_runner=returns_failure(command_calls, failure_envelope()),
        opencode_runner=writes_story(opencode_calls),
        runner=returns_failure(claude_calls, failure_envelope()),
    )

    assert result.ok and result.story is not None
    assert ollama_calls == [llm.DEFAULT_MODEL]
    assert command_calls == [models.COMMANDCODE_MODEL]
    assert opencode_calls == [models.OPENCODE_MODEL]
    assert claude_calls == []
    assert (result.provider, result.model) == ("opencode", models.OPENCODE_MODEL)
    assert result.fallback_reason == "usage_limit"
    assert result.fallback_from == f"commandcode:{models.COMMANDCODE_MODEL}"


def test_all_three_deepseek_rungs_are_tried_before_claude(tmp_path, monkeypatch, capsys):
    with_key(tmp_path, monkeypatch, "test-key")
    with_opencode_key(tmp_path, monkeypatch, "opencode-key")
    order = []

    def runner_for(name, out):
        def agent(prompt, folder, model, timeout_s):
            order.append((name, model))
            if name == "claude":
                (folder / "story.txt").write_text(STORY, encoding="utf-8")
                return 0, OK_ENVELOPE, ""
            return 1, out, ""

        return agent

    result = run(
        tmp_path / "run",
        ollama_runner=runner_for("ollama", failure_envelope()),
        commandcode_runner=runner_for("commandcode", failure_envelope()),
        opencode_runner=runner_for("opencode", failure_envelope("HTTP 500 error")),
        runner=runner_for("claude", failure_envelope()),
    )

    assert result.ok and result.provider == "claude"
    assert order == [
        ("ollama", llm.DEFAULT_MODEL),
        ("commandcode", models.COMMANDCODE_MODEL),
        ("opencode", models.OPENCODE_MODEL),
        ("claude", "claude-opus-5-6"),
    ]
    assert result.fallback_from == f"opencode:{models.OPENCODE_MODEL}"
    assert result.fallback_reason == "server_error"
    assert "reason=server_error" in capsys.readouterr().err


def test_a_missing_opencode_key_skips_that_rung_and_goes_to_claude(tmp_path, monkeypatch, capsys):
    with_key(tmp_path, monkeypatch, "test-key")
    ollama_calls, command_calls, opencode_calls, claude_calls = [], [], [], []
    result = run(
        tmp_path / "run",
        ollama_runner=returns_failure(ollama_calls, failure_envelope()),
        commandcode_runner=returns_failure(command_calls, failure_envelope()),
        opencode_runner=writes_story(opencode_calls),
        runner=writes_story(claude_calls),
    )

    assert result.ok
    assert opencode_calls == []
    assert claude_calls == ["claude-opus-5-6"]
    assert (result.provider, result.model) == ("claude", "claude-opus-5-6")
    assert result.fallback_reason == "no_key"
    assert result.fallback_from == f"opencode:{models.OPENCODE_MODEL}"
    log = capsys.readouterr().err
    assert "opencode has no key file" in log
    assert f"fallback_from=opencode:{models.OPENCODE_MODEL} reason=no_key" in log


def test_the_opencode_key_never_appears_in_a_story_log_or_error(tmp_path, monkeypatch, capsys):
    key = with_opencode_key(tmp_path, monkeypatch, "opencode-secret-key-0123456789")
    ollama_calls, command_calls, opencode_calls, claude_calls = [], [], [], []
    result = run(
        tmp_path / "run",
        ollama_runner=returns_failure(ollama_calls, failure_envelope()),
        commandcode_runner=returns_failure(command_calls, failure_envelope()),
        opencode_runner=returns_failure(
            opencode_calls, failure_envelope(f"bad request 400 with {key}")
        ),
        runner=returns_failure(claude_calls, failure_envelope(SIGNED_OUT)),
    )

    assert not result.ok
    assert key not in result.error
    assert key not in capsys.readouterr().err
    assert opencode_calls == [models.OPENCODE_MODEL]


def test_an_explicit_model_that_fails_goes_to_the_rest_of_the_ladder(tmp_path, monkeypatch):
    with_key(tmp_path, monkeypatch, "test-key")
    ollama_calls, command_calls, claude_calls = [], [], []
    result = run(
        tmp_path / "run",
        model="claude-opus-5-6",
        runner=returns_failure(claude_calls, failure_envelope("bad request 400")),
        ollama_runner=writes_story(ollama_calls),
        commandcode_runner=writes_story(command_calls),
    )

    assert result.ok and result.story is not None
    assert claude_calls == ["claude-opus-5-6"]
    assert ollama_calls == [llm.DEFAULT_MODEL]
    assert command_calls == []
    assert result.provider == "ollama"
    assert result.fallback_reason == "error"
