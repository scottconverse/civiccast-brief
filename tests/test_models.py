import json
import os
from datetime import datetime

import pytest

from civiccast_brief import models as M
from civiccast_brief.script import llm

LIVE_LIMIT = "You've hit your 5-hour limit · resets 11:10am (America/Denver) · out of usage credits"


@pytest.fixture(autouse=True)
def _fresh_skip_window():
    # getattr so the whole file still runs against the code before the fallback existed.
    reset = getattr(M, "reset_usage_limit", None)
    if reset:
        reset()
    yield
    if reset:
        reset()


class InnerReceipt:
    def line(self):
        return "[receipt] in=1 out=2"


def deepseek_chat(seen):
    def chat(prompt, *, model):
        seen.append((prompt, model))
        return "deepseek text", InnerReceipt()

    return chat


def limit_json(text=LIVE_LIMIT, model="claude-opus-5-5"):
    return json.dumps({"type": "result", "subtype": "error", "is_error": True, "result": text})


class FakeRunner:
    def __init__(self, out, code=0, err=""):
        self.out, self.code, self.err = out, code, err
        self.calls = []

    def __call__(self, cmd, stdin, env):
        self.calls.append((cmd, stdin, dict(env)))
        return self.code, self.out, self.err


def ok_json(text="hello", model="claude-opus-5-5"):
    return json.dumps(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": text,
            "duration_ms": 1200,
            "modelUsage": {model: {"inputTokens": 3}},
        }
    )


def test_defaults_without_a_file_are_claude_for_council_and_deepseek_elsewhere(tmp_path):
    settings = M.load_settings(tmp_path)
    for task in M.TASKS:
        assert settings.pick(task, "City Council") == M.CLAUDE
        assert settings.pick(task, "Planning and Zoning Commission") == M.DEEPSEEK


def test_body_override_beats_task_default_and_file_round_trips(tmp_path):
    settings = M.load_settings(tmp_path)
    settings.tasks["recap"] = M.TaskPicks(
        default="claude:claude-sonnet-5-5", bodies={"City Council": M.DEEPSEEK}
    )
    path = M.save_settings(tmp_path, settings)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["format"] == 1
    assert set(data["tasks"]) == set(M.TASKS)
    again = M.load_settings(tmp_path)
    assert again.pick("recap", "City Council") == M.DEEPSEEK
    assert again.pick("recap", "Library Board") == "claude:claude-sonnet-5-5"
    # Untouched tasks were written with the built-in picks.
    assert again.pick("script", "City Council") == M.CLAUDE


@pytest.mark.parametrize("pick", ["gpt:4", "claude:", "claude", "ollama:two words", ""])
def test_bad_picks_are_refused_with_the_format(tmp_path, pick):
    (tmp_path / "models.json").write_text(json.dumps({"tasks": {"recap": {"default": pick}}}))
    with pytest.raises(M.ModelSettingsError, match="provider:model|not a model pick"):
        M.load_settings(tmp_path)


def test_unknown_task_and_bad_json_are_refused(tmp_path):
    (tmp_path / "models.json").write_text(json.dumps({"tasks": {"poem": {}}}))
    with pytest.raises(M.ModelSettingsError, match="unknown task"):
        M.load_settings(tmp_path)
    (tmp_path / "models.json").write_text("{nope")
    with pytest.raises(M.ModelSettingsError, match="not readable JSON"):
        M.load_settings(tmp_path)
    with pytest.raises(M.ModelSettingsError, match="unknown task"):
        M.ModelSettings().pick("poem", "City Council")


def test_claude_runs_on_stdin_without_api_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-not-real")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "not-real")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "kept")
    runner = FakeRunner(ok_json("the recap"))
    complete = M.complete_for(tmp_path, "recap", "City Council", runner=runner)
    text, receipt = complete("PROMPT TEXT")
    assert text == "the recap"
    cmd, stdin, env = runner.calls[0]
    assert cmd[:2] == ["claude", "-p"]
    assert cmd[cmd.index("--output-format") + 1] == "json"
    assert cmd[cmd.index("--model") + 1] == "claude-opus-5-5"
    assert "PROMPT TEXT" not in " ".join(cmd)
    assert stdin == "PROMPT TEXT"
    assert "ANTHROPIC_API_KEY" not in env and "ANTHROPIC_AUTH_TOKEN" not in env
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "kept"
    assert (receipt.provider, receipt.model, receipt.task, receipt.body) == (
        "claude",
        "claude-opus-5-5",
        "recap",
        "City Council",
    )
    assert receipt.seconds >= 0
    assert "used=claude-opus-5-5" in receipt.line()


@pytest.mark.parametrize(
    "out,code,match",
    [
        ("not json", 1, "without JSON"),
        (json.dumps({"is_error": True, "result": "server error 500"}), 1, "server error 500"),
        (json.dumps({"subtype": "success", "result": "  "}), 0, "empty answer"),
    ],
)
def test_claude_failures_raise(tmp_path, out, code, match):
    complete = M.complete_for(tmp_path, "judge", "City Council", runner=FakeRunner(out, code))
    with pytest.raises(M.ModelCallError, match=match):
        complete("p")


def test_other_bodies_go_to_ollama_deepseek(tmp_path):
    seen = {}

    class Inner:
        def line(self):
            return "[receipt] in=1 out=2"

    def chat(prompt, *, model):
        seen.update(prompt=prompt, model=model)
        return "deepseek text", Inner()

    complete = M.complete_for(tmp_path, "article", "Library Board", chat=chat)
    text, receipt = complete("hi")
    assert text == "deepseek text"
    assert seen == {"prompt": "hi", "model": "deepseek-v4.1-flash:1214-cloud"}
    assert receipt.provider == "ollama" and receipt.model == "deepseek-v4.1-flash:1214-cloud"
    assert "in=1 out=2" in receipt.detail


@pytest.mark.parametrize(
    "text",
    [
        LIVE_LIMIT,
        "usage limit reached",
        "HTTP 429 Too Many Requests",
        "429 Too Many Requests",
        "quota exceeded",
        "rate limit exceeded",
    ],
)
def test_is_usage_limit_reads_the_live_line(text):
    assert M.is_usage_limit(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not logged in",
        "claude -p returned an empty answer",
        "server error 500",
        json.dumps({"result": "server error 500", "duration_ms": 429}),
        "Ordinance 429",
        "the water quota",
        "a rate limit on permits",
    ],
)
def test_is_usage_limit_leaves_other_failures_alone(text):
    assert not M.is_usage_limit(text)


def test_a_429_millisecond_error_envelope_is_not_a_usage_limit(tmp_path):
    out = json.dumps(
        {
            "type": "result",
            "subtype": "error",
            "is_error": True,
            "result": "server error 500",
            "duration_ms": 429,
        }
    )
    runner = FakeRunner(out, code=1)
    seen = []
    complete = M.complete_for(
        tmp_path, "judge", "City Council", runner=runner, chat=deepseek_chat(seen)
    )
    with pytest.raises(M.ModelCallError, match="server error 500"):
        complete("p")
    assert seen == []


def test_deepseek_child_env_points_at_ollama_and_leaves_environ_alone(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-not-real")
    before = dict(os.environ)
    env = M.deepseek_child_env()
    assert env["ANTHROPIC_API_KEY"] == ""
    assert env["ANTHROPIC_BASE_URL"] == llm.DEFAULT_BASE_URL
    assert env["ANTHROPIC_MODEL"] == llm.DEFAULT_MODEL
    assert env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == str(M.DEEPSEEK_CONTEXT_WINDOW)
    assert dict(os.environ) == before


def _local(y, mo, d, h, mi, s=0):
    return datetime(y, mo, d, h, mi, s).timestamp()


def test_reset_deadline_accepts_a_whole_hour():
    now = _local(2026, 12, 10, 10, 0)
    assert M._reset_deadline("resets 3pm", now=now) == _local(2026, 12, 10, 15, 0)


def test_reset_deadline_reads_hour_and_minute():
    now = _local(2026, 12, 10, 10, 0)
    assert M._reset_deadline("resets 11:10am", now=now) == _local(2026, 12, 10, 11, 10)


@pytest.mark.parametrize("text", ["resets 11:99am", "no reset time here", "resets 99pm"])
def test_reset_deadline_falls_back_an_hour_for_bad_text(text):
    now = _local(2026, 12, 10, 10, 0)
    assert M._reset_deadline(text, now=now) == now + 3600


def test_reset_deadline_just_reset_means_try_again_soon():
    now = _local(2026, 12, 10, 15, 0, 30)
    assert M._reset_deadline("resets 3pm", now=now) == now + 60


def test_reset_deadline_caps_the_skip_window_at_six_hours():
    now = _local(2026, 12, 10, 10, 0)
    assert M._reset_deadline("resets 11:59pm", now=now) == now + 6 * 3600


def test_a_usage_limit_falls_back_to_deepseek_with_a_named_receipt(tmp_path):
    runner = FakeRunner(limit_json(), code=1)
    seen = []
    complete = M.complete_for(
        tmp_path, "recap", "City Council", runner=runner, chat=deepseek_chat(seen)
    )
    text, receipt = complete("PROMPT")
    assert text == "deepseek text"
    assert seen == [("PROMPT", llm.DEFAULT_MODEL)]
    assert receipt.provider == "ollama" and receipt.model == llm.DEFAULT_MODEL
    assert "fallback_from=claude:claude-opus-5-5" in receipt.detail
    assert "reason=usage_limit" in receipt.detail


def test_a_non_usage_limit_failure_still_raises_and_never_uses_deepseek(tmp_path):
    runner = FakeRunner(limit_json("server error 500"), code=1)
    seen = []
    complete = M.complete_for(
        tmp_path, "judge", "City Council", runner=runner, chat=deepseek_chat(seen)
    )
    with pytest.raises(M.ModelCallError, match="server error 500"):
        complete("p")
    assert seen == []


SIGN_IN_FAILURES = [
    "Failed to authenticate: OAuth session expired and could not be refreshed",
    "OAuth token has expired",
    "OAuth token has been revoked",
    "Not logged in · Please run /login",
    "please run /login",
    "Login expired · Run /login to sign in again",
    "API Error: 401 Invalid authentication credentials",
]


@pytest.mark.parametrize("text", SIGN_IN_FAILURES)
def test_sign_in_failures_are_signed_out(text):
    assert M.is_signed_out(text)
    assert M.backup_reason(text) == "signed_out"


@pytest.mark.parametrize(
    "text",
    [
        "Residents whose login expired can run a new search, the clerk said.",
        "The utility portal login expired. Run times for the No. 9 bus were cut.",
        "Voters may run/login at the kiosk.",
    ],
)
def test_words_of_a_story_are_not_a_sign_in_failure(text):
    assert not M.is_signed_out(text)


def test_backup_reason_names_a_usage_limit_and_leaves_other_failures_alone():
    assert M.backup_reason(LIVE_LIMIT) == "usage_limit"
    assert M.backup_reason("server error 500") == ""
    assert M.backup_reason(None) == ""


@pytest.mark.parametrize(
    "out",
    [
        limit_json(SIGN_IN_FAILURES[0]),
        SIGN_IN_FAILURES[0],
    ],
)
def test_signed_out_falls_back_and_tries_claude_again_next_step(tmp_path, capsys, out):
    runner = FakeRunner(out, code=1)
    seen = []
    complete = M.complete_for(
        tmp_path, "recap", "City Council", runner=runner, chat=deepseek_chat(seen)
    )
    text, receipt = complete("one")
    complete("two")

    assert text == "deepseek text"
    assert receipt.provider == "ollama" and receipt.model == llm.DEFAULT_MODEL
    assert receipt.detail.startswith("fallback_from=claude:claude-opus-5-5 reason=signed_out")
    assert not M.claude_skipped()
    assert len(runner.calls) == 2
    log = capsys.readouterr().err
    assert "signed out" in log and "claude auth login" in log and "reason=signed_out" in log


def test_a_failed_deepseek_fallback_keeps_the_signed_out_reason(tmp_path):
    def chat(prompt, *, model):
        raise OSError("ollama is not running")

    runner = FakeRunner(limit_json(SIGN_IN_FAILURES[0]), code=1)
    complete = M.complete_for(tmp_path, "recap", "City Council", runner=runner, chat=chat)
    with pytest.raises(M.ModelCallError, match="reason=signed_out") as caught:
        complete("p")
    assert "OAuth session expired" in str(caught.value)


def test_sign_in_words_in_a_successful_answer_do_not_matter(tmp_path):
    prose = "Residents were not logged in the visitor book."
    seen = []
    complete = M.complete_for(
        tmp_path,
        "recap",
        "City Council",
        runner=FakeRunner(ok_json(prose)),
        chat=deepseek_chat(seen),
    )
    text, receipt = complete("p")
    assert text == prose
    assert receipt.provider == "claude"
    assert seen == []


def test_a_saved_1017_pick_still_loads_and_runs(tmp_path):
    old = "deepseek-v4.1-flash:1017-cloud"
    (tmp_path / "models.json").write_text(
        json.dumps({"format": 1, "tasks": {"recap": {"default": f"ollama:{old}"}}}),
        encoding="utf-8",
    )
    seen = []
    complete = M.complete_for(tmp_path, "recap", "Library Board", chat=deepseek_chat(seen))
    _, receipt = complete("p")
    assert seen == [("p", old)]
    assert receipt.model == old


def test_a_failed_deepseek_fallback_keeps_the_usage_limit_reason(tmp_path):
    def chat(prompt, *, model):
        raise OSError("ollama is not running")

    runner = FakeRunner(limit_json(), code=1)
    complete = M.complete_for(tmp_path, "recap", "City Council", runner=runner, chat=chat)
    with pytest.raises(M.ModelCallError, match="5-hour limit") as caught:
        complete("PROMPT")
    assert "ollama is not running" in str(caught.value)


def test_a_cut_off_deepseek_fallback_is_still_a_cut_off(tmp_path):
    def chat(prompt, *, model):
        raise llm.ModelCutOff("model answer hit the output cap")

    complete = M.claude_complete("claude-opus-5-5", runner=FakeRunner(limit_json(), 1), chat=chat)
    with pytest.raises(llm.ModelCutOff) as caught:
        complete("p")
    # Callers that catch a failed model call still catch it, and it still says why.
    assert isinstance(caught.value, M.ModelCallError)
    assert "reason=usage_limit" in str(caught.value)


def test_after_a_usage_limit_later_calls_skip_claude_until_reset(tmp_path):
    M.note_usage_limit(LIVE_LIMIT)
    assert M.claude_skipped()
    runner = FakeRunner(ok_json("never used"))
    seen = []
    complete = M.complete_for(
        tmp_path, "recap", "City Council", runner=runner, chat=deepseek_chat(seen)
    )
    text, receipt = complete("p")
    assert text == "deepseek text"
    assert runner.calls == []
    assert receipt.detail.startswith("fallback_from=claude:claude-opus-5-5 reason=usage_limit")
    M.reset_usage_limit()
    assert not M.claude_skipped()
