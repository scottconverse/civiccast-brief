import http.client
import io
import json
import os
import time as clock
import urllib.error
import uuid
from datetime import datetime
from pathlib import Path

import pytest

from civiccast_brief import models as M
from civiccast_brief.script import llm

LIVE_LIMIT = "You've hit your 5-hour limit · resets 11:10am (America/Denver) · out of usage credits"
OLLAMA_LIMIT = (
    '{"error":"you (name) have reached your monthly usage limit, '
    'add usage credits: https://ollama.com/settings (ref: x)"}'
)


@pytest.fixture(autouse=True)
def _fresh_ladder(tmp_path, monkeypatch):
    monkeypatch.setenv(M.COMMANDCODE_KEY_FILE_ENV, str(tmp_path / "missing.key"))
    monkeypatch.setenv(M.OPENCODE_KEY_FILE_ENV, str(tmp_path / "missing-opencode.key"))
    M.reset_usage_limit()
    yield
    M.reset_usage_limit()


def with_key(tmp_path, monkeypatch, key="test-commandcode-key"):
    path = tmp_path / "commandcode.key"
    path.write_text(key + "\n", encoding="utf-8")
    monkeypatch.setenv(M.COMMANDCODE_KEY_FILE_ENV, str(path))
    return path, key


def with_opencode_key(tmp_path, monkeypatch, key="test-opencode-key"):
    path = tmp_path / "opencodego.key"
    path.write_text(key + "\n", encoding="utf-8")
    monkeypatch.setenv(M.OPENCODE_KEY_FILE_ENV, str(path))
    return path, key


class InnerReceipt:
    def line(self):
        return "[receipt] in=1 out=2"


def deepseek_chat(seen):
    def chat(prompt, *, model):
        seen.append((prompt, model))
        return "deepseek text", InnerReceipt()

    return chat


def commandcode_chat(seen, text="commandcode text"):
    def chat(prompt, *, model, key):
        seen.append((prompt, model, key))
        return text, InnerReceipt()

    return chat


def opencode_chat(seen, text="opencode text"):
    def chat(prompt, *, model, key):
        seen.append((prompt, model, key))
        return text, InnerReceipt()

    return chat


def limit_json(text=LIVE_LIMIT, model="claude-opus-5-6"):
    return json.dumps({"type": "result", "subtype": "error", "is_error": True, "result": text})


class FakeRunner:
    def __init__(self, out, code=0, err=""):
        self.out, self.code, self.err = out, code, err
        self.calls = []

    def __call__(self, cmd, stdin, env):
        self.calls.append((cmd, stdin, dict(env)))
        return self.code, self.out, self.err


def ok_json(text="hello", model="claude-opus-5-6"):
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


def write_models(tmp_path, task, default, bodies=None):
    data = {"format": 1, "tasks": {task: {"default": default, "bodies": bodies or {}}}}
    (tmp_path / "models.json").write_text(json.dumps(data), encoding="utf-8")


def test_defaults_without_a_file_are_the_ladder_for_every_body(tmp_path):
    settings = M.load_settings(tmp_path)
    for task in M.TASKS:
        assert settings.pick(task, "City Council") == M.DEEPSEEK
        assert settings.pick(task, "Planning and Zoning Commission") == M.DEEPSEEK
    assert M.ladder("recap", "Library Board") == (
        M.Rung("ollama", llm.DEFAULT_MODEL),
        M.Rung("commandcode", M.COMMANDCODE_MODEL),
        M.Rung("opencode", M.OPENCODE_MODEL),
        M.Rung("claude", "claude-sonnet-5-6"),
    )


@pytest.mark.parametrize(
    ("task", "body", "model"),
    [
        ("recap", "City Council", "claude-opus-5-6"),
        ("judge", "City Council", "claude-opus-5-6"),
        ("script", "City Council", "claude-opus-5-6"),
        ("article", "City Council", "claude-opus-5-6"),
        ("roundup", "Library Board", "claude-opus-5-6"),
        ("article", "Planning and Zoning Commission", "claude-opus-5-6"),
        ("recap", "Planning and Zoning Commission", "claude-sonnet-5-6"),
        ("judge", "Library Board", "claude-sonnet-5-6"),
        ("script", "Historic Preservation Commission", "claude-sonnet-5-6"),
    ],
)
def test_the_claude_rung_is_opus_for_council_and_the_story_and_sonnet_elsewhere(task, body, model):
    rungs = M.ladder(task, body)
    assert [rung.provider for rung in rungs] == ["ollama", "commandcode", "opencode", "claude"]
    assert rungs[-1] == M.Rung("claude", model)
    assert M.claude_model(task, body) == model


def test_body_override_beats_task_default_and_file_round_trips(tmp_path):
    settings = M.load_settings(tmp_path)
    settings.tasks["recap"] = M.TaskPicks(
        default="claude:claude-sonnet-5-6", bodies={"City Council": M.DEEPSEEK}
    )
    path = M.save_settings(tmp_path, settings)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["format"] == 1
    assert set(data["tasks"]) == set(M.TASKS)
    again = M.load_settings(tmp_path)
    assert again.pick("recap", "City Council") == M.DEEPSEEK
    assert again.pick("recap", "Library Board") == "claude:claude-sonnet-5-6"
    # Untouched tasks were written with the built-in pick, the ladder's first rung.
    assert again.pick("script", "City Council") == M.DEEPSEEK
    assert again.configured_pick("script", "City Council") == M.DEEPSEEK


def test_a_pick_in_the_file_goes_first_then_the_rest_of_the_ladder(tmp_path):
    write_models(tmp_path, "recap", "claude:claude-sonnet-5-6")
    pick = M.load_settings(tmp_path).configured_pick("recap", "Library Board")
    assert pick == "claude:claude-sonnet-5-6"
    assert M.ladder("recap", "Library Board", pick) == (
        M.Rung("claude", "claude-sonnet-5-6"),
        M.Rung("ollama", llm.DEFAULT_MODEL),
        M.Rung("commandcode", M.COMMANDCODE_MODEL),
        M.Rung("opencode", M.OPENCODE_MODEL),
    )
    assert M.ladder("recap", "Library Board", f"commandcode:{M.COMMANDCODE_MODEL}") == (
        M.Rung("commandcode", M.COMMANDCODE_MODEL),
        M.Rung("ollama", llm.DEFAULT_MODEL),
        M.Rung("opencode", M.OPENCODE_MODEL),
        M.Rung("claude", "claude-sonnet-5-6"),
    )
    assert M.ladder("recap", "Library Board", M.OPENCODE) == (
        M.Rung("opencode", M.OPENCODE_MODEL),
        M.Rung("ollama", llm.DEFAULT_MODEL),
        M.Rung("commandcode", M.COMMANDCODE_MODEL),
        M.Rung("claude", "claude-sonnet-5-6"),
    )


@pytest.mark.parametrize(
    "pick", ["gpt:4", "claude:", "claude", "ollama:two words", "", "commandcode:"]
)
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
    write_models(tmp_path, "recap", "claude:claude-opus-5-6")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-not-real")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "not-real")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "kept")
    runner = FakeRunner(ok_json("the recap", "claude-opus-5-6"))
    complete = M.complete_for(tmp_path, "recap", "City Council", runner=runner)
    text, receipt = complete("PROMPT TEXT")
    assert text == "the recap"
    cmd, stdin, env = runner.calls[0]
    assert cmd[:2] == ["claude", "-p"]
    assert cmd[cmd.index("--output-format") + 1] == "json"
    assert cmd[cmd.index("--model") + 1] == "claude-opus-5-6"
    assert "PROMPT TEXT" not in " ".join(cmd)
    assert stdin == "PROMPT TEXT"
    assert "ANTHROPIC_API_KEY" not in env and "ANTHROPIC_AUTH_TOKEN" not in env
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "kept"
    assert (receipt.provider, receipt.model, receipt.task, receipt.body) == (
        "claude",
        "claude-opus-5-6",
        "recap",
        "City Council",
    )
    assert receipt.seconds >= 0
    assert "used=claude-opus-5-6" in receipt.line()


@pytest.mark.parametrize(
    "out,code,match,steps",
    [
        ("not json", 1, "without JSON", True),
        ("not json", 0, "without JSON", False),
        (json.dumps({"is_error": True, "result": "bad request 400"}), 1, "bad request 400", True),
        (json.dumps({"subtype": "success", "result": "  "}), 0, "empty answer", False),
    ],
)
def test_claude_failures_raise(tmp_path, out, code, match, steps):
    write_models(tmp_path, "recap", "claude:claude-opus-5-6")
    seen = []

    def chat(prompt, *, model):
        seen.append(prompt)
        raise llm.ModelUnreachable("down")

    complete = M.complete_for(
        tmp_path, "recap", "City Council", runner=FakeRunner(out, code), chat=chat
    )
    with pytest.raises(M.ModelCallError, match=match):
        complete("p")
    assert (len(seen) == 1) is steps


def test_other_bodies_go_to_ollama_deepseek(tmp_path):
    seen = {}
    calls = []

    class Inner:
        def line(self):
            return "[receipt] in=1 out=2"

    def chat(prompt, *, model):
        seen.update(prompt=prompt, model=model)
        return "deepseek text", Inner()

    def commandcode(prompt, *, model, key):
        calls.append(model)
        return "command text", Inner()

    complete = M.complete_for(
        tmp_path, "article", "Library Board", chat=chat, commandcode=commandcode
    )
    text, receipt = complete("hi")
    assert text == "deepseek text"
    assert seen == {"prompt": "hi", "model": "deepseek-v4.1-flash:1214-cloud"}
    assert calls == []
    assert receipt.provider == "ollama" and receipt.model == "deepseek-v4.1-flash:1214-cloud"
    assert "in=1 out=2" in receipt.detail


@pytest.mark.parametrize(
    "text",
    [
        LIVE_LIMIT,
        OLLAMA_LIMIT,
        "usage limit reached",
        "HTTP 429 Too Many Requests",
        "429 Too Many Requests",
        "HTTP 402 Payment Required",
        "payment required",
        "quota exceeded",
        "rate limit exceeded",
        "add usage credits",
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


@pytest.mark.parametrize(
    ("exc", "reason"),
    [
        (llm.ModelHttpError("model call failed: HTTP 429 Too Many Requests", 429), "usage_limit"),
        (llm.ModelHttpError("model call failed: HTTP 402 Payment Required", 402), "usage_limit"),
        (llm.ModelError(OLLAMA_LIMIT), "usage_limit"),
        (llm.ModelHttpError("HTTP Error 401 Unauthorized", 401), "signed_out"),
        (llm.ModelHttpError("HTTP Error 403 Forbidden", 403), "signed_out"),
        (llm.ModelError("Failed to authenticate: OAuth session expired"), "signed_out"),
        (
            llm.ModelHttpError("model call failed: HTTP 500 Internal Server Error", 500),
            "server_error",
        ),
        (llm.ModelError("server error 503"), "server_error"),
        (llm.ModelUnreachable("model server unreachable"), "unreachable"),
        (ConnectionRefusedError("connection refused"), "unreachable"),
        (llm.ModelTimeout("model call timed out"), "timeout"),
        (M.ModelCallTimeout("claude did not finish in 30 minutes"), "timeout"),
        (llm.ModelCutOff("model answer hit the output cap"), ""),
        (M.BadAnswer("claude -p returned an empty answer"), ""),
        (llm.BadAnswer("model answer was empty"), ""),
        (M.ModelCallError("bad request 400"), "error"),
        (llm.ModelHttpError("HTTP 404 Not Found", 404), "error"),
        (
            llm.ModelError("request rejected (429) · too many requests"),
            "usage_limit",
        ),
        (llm.ModelError('API Error: 429 {"type":"rate_limit"}'), "usage_limit"),
        (llm.ModelError("402 Insufficient credits"), "usage_limit"),
        (llm.ModelError("Credit balance is too low"), "usage_limit"),
        (llm.ModelError("Repeated 529 Overloaded"), "server_error"),
        (llm.ModelError("Connection error."), "unreachable"),
        (llm.ModelError("(ConnectionRefused)"), "unreachable"),
        (llm.ModelError("upstream error: 503"), "server_error"),
        (http.client.IncompleteRead(b"abc"), "error"),
    ],
)
def test_out_reason_classifies_only_a_rung_that_is_out(exc, reason):
    assert M.out_reason(exc) == reason


def test_out_reason_text_returns_a_reason_or_error_for_failure_text():
    assert M.out_reason_text("") == ""
    assert M.out_reason_text("bad request 400") == "error"
    assert M.out_reason_text("HTTP 404 Not Found") == "error"


def test_a_429_millisecond_error_envelope_is_not_a_usage_limit(tmp_path):
    write_models(tmp_path, "judge", "claude:claude-opus-5-6")
    out = json.dumps(
        {
            "type": "result",
            "subtype": "error",
            "is_error": True,
            "result": "bad request 400",
            "duration_ms": 429,
        }
    )
    runner = FakeRunner(out, code=1)
    seen = []
    complete = M.complete_for(
        tmp_path, "judge", "City Council", runner=runner, chat=deepseek_chat(seen)
    )
    text, receipt = complete("p")
    assert text == "deepseek text"
    assert receipt.provider == "ollama"
    assert "fallback_from=claude:claude-opus-5-6 reason=error" in receipt.detail
    assert "reason=usage_limit" not in receipt.detail
    assert seen == [("p", llm.DEFAULT_MODEL)]
    assert not M.claude_skipped()


def test_deepseek_child_env_points_at_ollama_and_leaves_environ_alone(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-not-real")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sign-in")
    before = dict(os.environ)
    env = M.deepseek_child_env()
    assert env["ANTHROPIC_API_KEY"] == ""
    assert env["ANTHROPIC_BASE_URL"] == llm.DEFAULT_BASE_URL
    assert env["ANTHROPIC_MODEL"] == llm.DEFAULT_MODEL
    assert env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == str(M.DEEPSEEK_CONTEXT_WINDOW)
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env
    assert M.deepseek_child_env(model="old-model")["ANTHROPIC_MODEL"] == "old-model"
    assert dict(os.environ) == before


def test_commandcode_key_file_and_child_env(tmp_path, monkeypatch):
    _, key = with_key(tmp_path, monkeypatch, "secret-key")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sign-in")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-not-real")
    before = dict(os.environ)
    env = M.commandcode_child_env()
    assert env["ANTHROPIC_BASE_URL"] == M.COMMANDCODE_ANTHROPIC_BASE_URL
    assert env["ANTHROPIC_AUTH_TOKEN"] == key
    assert env["ANTHROPIC_API_KEY"] == ""
    assert env["ANTHROPIC_MODEL"] == M.COMMANDCODE_MODEL
    assert env["ANTHROPIC_DEFAULT_OPUS_MODEL"] == M.COMMANDCODE_MODEL
    assert env["ANTHROPIC_DEFAULT_SONNET_MODEL"] == M.COMMANDCODE_MODEL
    assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == M.COMMANDCODE_MODEL
    assert env["ANTHROPIC_SMALL_FAST_MODEL"] == M.COMMANDCODE_MODEL
    assert env["CLAUDE_CODE_SUBAGENT_MODEL"] == M.COMMANDCODE_MODEL
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env
    assert dict(os.environ) == before
    assert M.commandcode_key_file({"USERPROFILE": str(tmp_path / "home")}) == (
        tmp_path / "home" / ".local" / "share" / "opencode" / "commandcode.key"
    )
    assert M.commandcode_key_file({"CIVICCAST_COMMANDCODE_KEY_FILE": "other.key"}) == Path(
        "other.key"
    )
    assert M.commandcode_key({"CIVICCAST_COMMANDCODE_KEY_FILE": str(tmp_path / "none")}) == ""


def test_commandcode_key_is_read_at_call_time(tmp_path, monkeypatch):
    path, _ = with_key(tmp_path, monkeypatch, "first-key")
    seen = []
    write_models(tmp_path, "recap", f"ollama:{llm.DEFAULT_MODEL}")
    complete = M.complete_for(
        tmp_path,
        "recap",
        "Library Board",
        chat=lambda prompt, *, model: (_ for _ in ()).throw(llm.ModelUnreachable("down")),
        commandcode=commandcode_chat(seen),
    )
    complete("one")
    assert seen[-1][2] == "first-key"
    path.write_text("second-key\n", encoding="utf-8")
    complete("two")
    assert seen[-1][2] == "second-key"


def test_a_commandcode_call_sends_the_right_request_and_reads_the_answer(tmp_path, monkeypatch):
    _, key = with_key(tmp_path, monkeypatch, "secret-commandcode-key")
    seen = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps(
                {
                    "choices": [
                        {
                            "message": {
                                "content": "the commandcode answer",
                                "reasoning_content": "private thinking",
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 11, "completion_tokens": 7},
                }
            ).encode("utf-8")

    def urlopen(request, timeout=None):
        seen.update(
            url=request.full_url,
            headers=dict(request.header_items()),
            body=json.loads(request.data.decode("utf-8")),
            timeout=timeout,
        )
        return Response()

    monkeypatch.setattr(M.urllib.request, "urlopen", urlopen)
    chat = lambda prompt, *, model: (_ for _ in ()).throw(
        llm.ModelHttpError("HTTP 429 Too Many Requests", 429)
    )
    complete = M.complete_for(tmp_path, "recap", "City Council", chat=chat)
    text, receipt = complete("PROMPT")
    assert text == "the commandcode answer"
    assert seen["url"] == M.COMMANDCODE_URL
    assert seen["headers"]["Authorization"] == f"Bearer {key}"
    assert seen["headers"]["User-agent"] == M.COMMANDCODE_USER_AGENT
    assert seen["body"] == {
        "model": M.COMMANDCODE_MODEL,
        "messages": [{"role": "user", "content": "PROMPT"}],
        "max_tokens": llm.DEFAULT_OUTPUT_CAP,
        "reasoning_effort": "low",
    }
    assert receipt.provider == "commandcode" and receipt.model == M.COMMANDCODE_MODEL
    assert "in=11 out=7" in receipt.detail
    assert "fallback_from=ollama:" in receipt.detail and "reason=usage_limit" in receipt.detail
    assert key not in receipt.line()


def test_the_commandcode_key_never_appears_in_output_or_error(tmp_path, monkeypatch, capsys):
    _, key = with_key(tmp_path, monkeypatch, "secret-commandcode-key")

    def refuse(request, timeout=None):
        raise urllib.error.HTTPError(
            request.full_url, 403, "Forbidden", {}, io.BytesIO(f"bad key {key}".encode())
        )

    monkeypatch.setattr(M.urllib.request, "urlopen", refuse)
    ollama = lambda prompt, *, model: (_ for _ in ()).throw(
        llm.ModelHttpError("HTTP 429 Too Many Requests", 429)
    )
    runner = FakeRunner(limit_json("Failed to authenticate: OAuth session expired"), 1)
    complete = M.complete_for(tmp_path, "recap", "City Council", chat=ollama, runner=runner)
    with pytest.raises(M.ModelCallError) as caught:
        complete("PROMPT")
    assert key not in str(caught.value)
    assert "reason=signed_out" in str(caught.value)
    assert key not in capsys.readouterr().err


def test_a_usage_limit_falls_to_commandcode_with_a_named_receipt(tmp_path, monkeypatch, capsys):
    with_key(tmp_path, monkeypatch, "test-key")
    seen = []
    ollama = lambda prompt, *, model: (_ for _ in ()).throw(
        llm.ModelHttpError("model call failed: HTTP 429 Too Many Requests: " + OLLAMA_LIMIT, 429)
    )
    complete = M.complete_for(
        tmp_path,
        "recap",
        "City Council",
        chat=ollama,
        commandcode=commandcode_chat(seen),
    )
    text, receipt = complete("PROMPT")
    assert text == "commandcode text"
    assert seen == [("PROMPT", M.COMMANDCODE_MODEL, "test-key")]
    assert receipt.provider == "commandcode" and receipt.model == M.COMMANDCODE_MODEL
    assert "fallback_from=ollama:deepseek-v4.1-flash:1214-cloud" in receipt.detail
    assert "reason=usage_limit" in receipt.detail
    log = capsys.readouterr().err
    assert "reason=usage_limit" in log and "commandcode" in log


def test_each_step_down_prints_one_line(tmp_path, monkeypatch, capsys):
    with_key(tmp_path, monkeypatch, "test-key")
    ollama = lambda prompt, *, model: (_ for _ in ()).throw(llm.ModelUnreachable("down"))
    commandcode = lambda prompt, *, model, key: (_ for _ in ()).throw(
        llm.ModelHttpError("HTTP 500 Internal Server Error", 500)
    )
    runner = FakeRunner(ok_json("the story", "claude-opus-5-6"))
    complete = M.complete_for(
        tmp_path,
        "recap",
        "City Council",
        chat=ollama,
        commandcode=commandcode,
        runner=runner,
    )
    _text, receipt = complete("PROMPT")
    assert receipt.provider == "claude" and receipt.model == "claude-opus-5-6"
    assert receipt.detail.startswith("fallback_from=opencode:deepseek-v4.1-flash")
    assert "reason=no_key" in receipt.detail
    lines = [line for line in capsys.readouterr().err.splitlines() if line.startswith("model:")]
    assert len(lines) == 3
    assert "reason=unreachable" in lines[0] and "reason=server_error" in lines[1]
    assert "reason=no_key" in lines[2]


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
    write_models(tmp_path, "recap", "claude:claude-opus-5-6")
    runner = FakeRunner(out, code=1)
    seen = []
    complete = M.complete_for(
        tmp_path, "recap", "City Council", runner=runner, chat=deepseek_chat(seen)
    )
    text, receipt = complete("one")
    complete("two")

    assert text == "deepseek text"
    assert receipt.provider == "ollama" and receipt.model == llm.DEFAULT_MODEL
    assert receipt.detail.startswith("fallback_from=claude:claude-opus-5-6 reason=signed_out")
    assert not M.claude_skipped()
    assert len(runner.calls) == 2
    log = capsys.readouterr().err
    assert "signed out" in log and "claude auth login" in log and "reason=signed_out" in log


def test_all_out_names_every_rung_and_its_reason(tmp_path, monkeypatch, capsys):
    with_key(tmp_path, monkeypatch, "test-key")
    ollama = lambda prompt, *, model: (_ for _ in ()).throw(
        llm.ModelHttpError("HTTP 500 Internal Server Error", 500)
    )
    commandcode = lambda prompt, *, model, key: (_ for _ in ()).throw(
        llm.ModelHttpError("HTTP 402 Payment Required", 402)
    )
    runner = FakeRunner(limit_json(SIGN_IN_FAILURES[0]), 1)
    complete = M.complete_for(
        tmp_path,
        "recap",
        "City Council",
        runner=runner,
        chat=ollama,
        commandcode=commandcode,
    )
    with pytest.raises(M.AllModelsOut) as caught:
        complete("p")
    assert isinstance(caught.value, M.ModelCallError)
    assert isinstance(caught.value, llm.ModelUnreachable)
    message = str(caught.value)
    assert "ollama:deepseek-v4.1-flash:1214-cloud" in message and "reason=server_error" in message
    assert f"commandcode:{M.COMMANDCODE_MODEL}" in message and "reason=usage_limit" in message
    assert f"opencode:{M.OPENCODE_MODEL}" in message and "reason=no_key" in message
    assert "claude:claude-opus-5-6" in message and "reason=signed_out" in message
    assert (
        len([line for line in capsys.readouterr().err.splitlines() if line.startswith("model:")])
        == 3
    )


def test_a_failed_next_rung_keeps_the_reason(tmp_path, monkeypatch):
    write_models(tmp_path, "recap", "claude:claude-opus-5-6")
    runner = FakeRunner(limit_json(SIGN_IN_FAILURES[0]), 1)

    def chat(prompt, *, model):
        raise llm.ModelUnreachable("ollama is not running")

    complete = M.complete_for(tmp_path, "recap", "City Council", runner=runner, chat=chat)
    with pytest.raises(M.ModelCallError, match="reason=signed_out") as caught:
        complete("p")
    assert "OAuth session expired" in str(caught.value)
    assert "reason=no_key" in str(caught.value)


def test_sign_in_words_in_a_successful_answer_do_not_matter(tmp_path):
    write_models(tmp_path, "recap", "claude:claude-opus-5-6")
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


def test_a_non_out_failure_does_not_try_the_next_rung(tmp_path):
    command = []

    def chat(prompt, *, model):
        raise llm.ModelError("model answer was empty")

    complete = M.complete_for(
        tmp_path,
        "recap",
        "City Council",
        chat=chat,
        commandcode=commandcode_chat(command),
    )
    with pytest.raises(llm.ModelError, match="empty"):
        complete("p")
    assert command == []


def test_a_cut_off_answer_is_not_out_and_stops_the_ladder(tmp_path, monkeypatch):
    with_key(tmp_path, monkeypatch, "test-key")

    def chat(prompt, *, model):
        raise llm.ModelCutOff("model answer hit the output cap")

    command = []
    complete = M.complete_for(
        tmp_path,
        "judge",
        "City Council",
        runner=FakeRunner(ok_json("same-model", "claude-sonnet-5-6")),
        chat=chat,
        commandcode=commandcode_chat(command),
    )
    with pytest.raises(llm.ModelCutOff) as caught:
        complete("p")
    assert isinstance(caught.value, M.ModelCallError)
    assert "reason=" not in str(caught.value)
    assert command == []


def test_a_commandcode_cutoff_is_also_a_cutoff_and_empty_is_not_out(tmp_path, monkeypatch):
    with_key(tmp_path, monkeypatch, "test-key")

    def cutoff(prompt, *, model, key):
        raise llm.ModelCutOff("model answer hit the output cap")

    write_models(tmp_path, "recap", "commandcode:deepseek/deepseek-v4.1-flash")
    complete = M.complete_for(tmp_path, "recap", "City Council", commandcode=cutoff)
    with pytest.raises(llm.ModelCutOff) as caught:
        complete("p")
    assert isinstance(caught.value, M.ModelCallError)

    def empty(prompt, *, model, key):
        raise M.ModelCallError("commandcode returned an empty answer")

    complete = M.complete_for(tmp_path, "recap", "City Council", commandcode=empty)
    with pytest.raises(M.ModelCallError, match="empty answer"):
        complete("p")


def test_a_missing_commandcode_key_skips_that_rung_and_goes_on(tmp_path, capsys):
    station = []
    command = commandcode_chat([])
    ollama = lambda prompt, *, model: (_ for _ in ()).throw(
        llm.ModelHttpError("HTTP 429 Too Many Requests", 429)
    )
    runner = FakeRunner(ok_json("claude answer", "claude-opus-5-6"))
    complete = M.complete_for(
        tmp_path,
        "recap",
        "City Council",
        chat=ollama,
        commandcode=command,
        runner=runner,
    )
    text, receipt = complete("p")
    assert text == "claude answer"
    assert station == []
    assert receipt.provider == "claude"
    assert "fallback_from=opencode:deepseek-v4.1-flash" in receipt.detail
    assert "reason=no_key" in receipt.detail
    log = capsys.readouterr().err
    assert log.count("reason=no_key") == 2 and "no key file" in log
    assert f"fallback_from=commandcode:{M.COMMANDCODE_MODEL} reason=no_key" in log


def test_after_a_usage_limit_deepseek_skips_fifteen_minutes_then_tries_again(tmp_path, monkeypatch):
    now = 1_000_000.0
    monkeypatch.setattr(M.time, "time", lambda: now)
    monkeypatch.setattr(clock, "time", lambda: now)
    with_key(tmp_path, monkeypatch, "test-key")
    ollama_down = [True]
    ollama_seen = []
    command_seen = []

    def chat(prompt, *, model):
        ollama_seen.append(prompt)
        if ollama_down[0]:
            raise llm.ModelHttpError("HTTP 429 Too Many Requests", 429)
        return "ollama is back", InnerReceipt()

    commandcode = commandcode_chat(command_seen)
    complete = M.complete_for(
        tmp_path, "recap", "Library Board", chat=chat, commandcode=commandcode
    )
    _text, receipt = complete("one")
    assert receipt.provider == "commandcode"
    complete("two")
    # Ollama is skipped during the 15 minutes: commandcode answers again without asking it.
    assert ollama_seen == ["one"]
    assert len(command_seen) == 2
    now += M.DEEPSEEK_SKIP_S + 1
    ollama_down[0] = False
    text, receipt = complete("three")
    assert text == "ollama is back"
    assert receipt.provider == "ollama"
    assert ollama_seen == ["one", "three"]


def test_a_timeout_skips_that_rung_for_thirty_minutes_then_tries_again(tmp_path, monkeypatch):
    now = 1_000_000.0
    monkeypatch.setattr(M.time, "time", lambda: now)
    with_key(tmp_path, monkeypatch, "test-key")
    ollama_seen = []
    command_seen = []

    def chat(prompt, *, model):
        ollama_seen.append(prompt)
        raise llm.ModelTimeout("model call timed out")

    commandcode = commandcode_chat(command_seen)
    complete = M.complete_for(
        tmp_path, "recap", "Library Board", chat=chat, commandcode=commandcode
    )
    complete("one")
    complete("two")
    assert len(ollama_seen) == 1
    assert len(command_seen) == 2
    assert M.skipped_reason("ollama") == "timeout"
    now += M.TIMEOUT_SKIP_S - 1
    assert M.skipped_reason("ollama") == "timeout"
    now += 2
    assert M.skipped_reason("ollama") == ""
    complete("three")
    assert len(ollama_seen) == 2
    assert len(command_seen) == 3


def test_after_a_usage_limit_later_calls_skip_claude_until_reset(tmp_path):
    write_models(tmp_path, "recap", "claude:claude-opus-5-6")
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
    assert receipt.detail.startswith("fallback_from=claude:claude-opus-5-6 reason=usage_limit")
    M.reset_usage_limit()
    assert not M.claude_skipped()


def test_note_usage_limit_uses_the_reset_for_claude_and_fifteen_minutes_for_deepseek(
    monkeypatch,
):
    now = 1_000_000.0
    monkeypatch.setattr(M.time, "time", lambda: now)
    M.note_usage_limit("resets 11:10am", provider="claude")
    soon = M._skip_until["claude"]
    M.note_usage_limit("usage limit", provider="ollama")
    assert M._skip_until["ollama"] == now + M.DEEPSEEK_SKIP_S
    assert M._skip_until["claude"] == soon
    assert M.skipped_reason("ollama") == "usage_limit"
    assert M.skipped_reason("commandcode") == ""
    M.reset_usage_limit()
    assert M.skipped_reason("ollama") == ""


@pytest.mark.parametrize(
    ("task", "body", "model"),
    [
        ("recap", "City Council", "claude-opus-5-6"),
        ("recap", "Library Board", "claude-sonnet-5-6"),
        ("judge", "City Council", "claude-opus-5-6"),
        ("judge", "Library Board", "claude-sonnet-5-6"),
        ("article", "Library Board", "claude-opus-5-6"),
        ("script", "City Council", "claude-opus-5-6"),
        ("script", "Library Board", "claude-sonnet-5-6"),
        ("roundup", "Library Board", "claude-opus-5-6"),
    ],
)
def test_complete_for_reaches_the_claude_rung_with_the_right_model(
    tmp_path, monkeypatch, task, body, model
):
    with_key(tmp_path, monkeypatch, "test-key")
    ollama = lambda prompt, *, model: (_ for _ in ()).throw(llm.ModelUnreachable("down"))
    commandcode = lambda prompt, *, model, key: (_ for _ in ()).throw(llm.ModelUnreachable("down"))
    runner = FakeRunner(ok_json("the answer", model))
    complete = M.complete_for(
        tmp_path, task, body, chat=ollama, commandcode=commandcode, runner=runner
    )
    text, receipt = complete("p")
    assert text == "the answer"
    cmd = runner.calls[0][0]
    assert cmd[cmd.index("--model") + 1] == model
    assert receipt.provider == "claude" and receipt.model == model
    assert receipt.detail.startswith("fallback_from=opencode:deepseek-v4.1-flash reason=no_key")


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


@pytest.mark.parametrize(
    ("message", "reason"),
    [
        ("Request rejected (429) · Too many requests", "usage_limit"),
        ('API Error: 429 {"type":"rate_limit"}', "usage_limit"),
        ("402 Insufficient credits", "usage_limit"),
        ("Credit balance is too low", "usage_limit"),
        ("Repeated 529 Overloaded", "server_error"),
        ("Connection error.", "unreachable"),
        ("(ConnectionRefused)", "unreachable"),
        ("upstream error: 503", "server_error"),
        ("HTTP 404 Not Found", "error"),
        ("bad request 400", "error"),
    ],
)
def test_a_failed_call_steps_down_whatever_its_message(tmp_path, monkeypatch, message, reason):
    with_key(tmp_path, monkeypatch, "test-key")
    seen = []

    def chat(prompt, *, model):
        raise llm.ModelError(message)

    complete = M.complete_for(
        tmp_path,
        "recap",
        "Library Board",
        chat=chat,
        commandcode=commandcode_chat(seen),
    )
    answer, receipt = complete("p")
    assert answer == "commandcode text"
    assert receipt.provider == "commandcode"
    assert f"fallback_from=ollama:deepseek-v4.1-flash:1214-cloud reason={reason}" in receipt.detail


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (
            (
                lambda request, timeout=None: (_ for _ in ()).throw(
                    urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, io.BytesIO(b""))
                )
            ),
            "error",
        ),
        (
            (
                lambda request, timeout=None: (_ for _ in ()).throw(
                    http.client.IncompleteRead(b"abc")
                )
            ),
            "error",
        ),
    ],
)
def test_commandcode_http_404_and_incompleteread_step_down(
    tmp_path, monkeypatch, capsys, error, reason
):
    with_key(tmp_path, monkeypatch, "test-key")
    monkeypatch.setattr(M.urllib.request, "urlopen", error)

    def chat(prompt, *, model):
        raise llm.ModelUnreachable("down")

    runner = FakeRunner(ok_json("the claude answer", "claude-opus-5-6"))
    complete = M.complete_for(tmp_path, "recap", "Library Hall", chat=chat, runner=runner)
    text, receipt = complete("p")
    assert text == "the claude answer"
    assert receipt.provider == "claude"
    assert receipt.detail.startswith("fallback_from=opencode:deepseek-v4.1-flash reason=no_key")
    log = capsys.readouterr().err
    assert f"fallback_from=commandcode:{M.COMMANDCODE_MODEL} reason={reason}" in log
    if reason == "error":
        assert "detail=commandcode call failed" in log


def test_ollama_incompleteread_steps_down(tmp_path, monkeypatch):
    with_key(tmp_path, monkeypatch, "test-key")
    seen = []

    def chat(prompt, *, model):
        raise http.client.IncompleteRead(b"part")

    complete = M.complete_for(
        tmp_path, "recap", "Library Board", chat=chat, commandcode=commandcode_chat(seen)
    )
    text, receipt = complete("p")
    assert text == "commandcode text"
    assert "reason=error" in receipt.detail


def test_a_200_body_with_an_error_object_steps_down_and_reads_its_status(tmp_path, monkeypatch):
    _, key = with_key(tmp_path, monkeypatch, "secret-key")

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps(
                {"error": {"code": 429, "message": "you have reached your monthly usage limit"}}
            ).encode("utf-8")

    monkeypatch.setattr(M.urllib.request, "urlopen", lambda request, timeout=None: Response())

    def chat(prompt, *, model):
        raise llm.ModelUnreachable("down")

    runner = FakeRunner(ok_json("claude answer", "claude-opus-5-6"))
    complete = M.complete_for(tmp_path, "recap", "Library Board", chat=chat, runner=runner)
    text, receipt = complete("p")
    assert text == "claude answer"
    assert receipt.detail.startswith("fallback_from=opencode:deepseek-v4.1-flash reason=no_key")
    assert key not in receipt.line()
    assert M.skipped_reason("commandcode") == "usage_limit"


def test_a_stream_error_from_ollama_steps_down_to_commandcode(tmp_path, monkeypatch):
    with_key(tmp_path, monkeypatch, "test-key")
    seen = []

    def stream_chat(prompt, *, model):
        raise llm.ModelError("upstream error: 503")

    complete = M.complete_for(
        tmp_path, "recap", "City Council", chat=stream_chat, commandcode=commandcode_chat(seen)
    )
    text, receipt = complete("p")
    assert text == "commandcode text"
    assert "reason=server_error" in receipt.detail


def test_a_limit_message_only_on_stderr_steps_down_from_claude(tmp_path):
    write_models(tmp_path, "recap", "claude:claude-opus-5-6")
    runner = FakeRunner("", code=1, err=LIVE_LIMIT)
    seen = []
    complete = M.complete_for(
        tmp_path, "recap", "City Council", runner=runner, chat=deepseek_chat(seen)
    )
    text, receipt = complete("p")
    assert text == "deepseek text"
    assert receipt.provider == "ollama"
    assert "fallback_from=claude:claude-opus-5-6 reason=usage_limit" in receipt.detail
    assert M.claude_skipped()


def test_limit_words_in_a_successful_answer_are_never_judged(tmp_path):
    write_models(tmp_path, "recap", "claude:claude-opus-5-6")
    prose = "The fee is 429 Too Many Requests; credit balance is too low."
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


def test_an_empty_commandcode_answer_is_the_same_bad_answer_as_ollama(tmp_path, monkeypatch):
    _, _key = with_key(tmp_path, monkeypatch, "secret-key")

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps(
                {"choices": [{"message": {"content": "  "}, "finish_reason": "stop"}]}
            ).encode("utf-8")

    monkeypatch.setattr(M.urllib.request, "urlopen", lambda request, timeout=None: Response())
    with pytest.raises(M.BadAnswer) as caught:
        M.commandcode_chat("PROMPT")
    assert str(caught.value) == "model answer was empty"
    assert M.out_reason(caught.value) == ""


@pytest.mark.parametrize(
    "body",
    [
        b"<html><body>temporarily unavailable</body></html>",
        b"{}",
        b'{"choices": []}',
        b'{"choices": [{}]}',
        b'{"choices": [{"message": {}}]}',
    ],
)
def test_commandcode_unreadable_or_choiceless_body_is_a_failed_call(monkeypatch, body):
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return body

    monkeypatch.setattr(M.urllib.request, "urlopen", lambda request, timeout=None: Response())
    with pytest.raises(llm.ModelError) as caught:
        M.commandcode_chat("PROMPT", key="test-key")
    assert not isinstance(caught.value, (M.BadAnswer, llm.BadAnswer))
    assert M.out_reason(caught.value) == "error"


def test_ollama_429_and_commandcode_html_reach_claude(tmp_path, monkeypatch, capsys):
    with_key(tmp_path, monkeypatch, "test-key")

    class HtmlPage:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b"<html><body>Bad gateway</body></html>"

    monkeypatch.setattr(M.urllib.request, "urlopen", lambda request, timeout=None: HtmlPage())

    def ollama(prompt, *, model):
        raise llm.ModelHttpError("model call failed: HTTP 429 Too Many Requests", 429)

    runner = FakeRunner(ok_json("the claude answer", "claude-opus-5-6"))
    complete = M.complete_for(tmp_path, "recap", "City Council", chat=ollama, runner=runner)
    text, receipt = complete("p")
    assert text == "the claude answer"
    assert (receipt.provider, receipt.model) == ("claude", "claude-opus-5-6")
    assert receipt.detail.startswith("fallback_from=opencode:deepseek-v4.1-flash reason=no_key")
    log = capsys.readouterr().err
    assert "reason=usage_limit" in log and "reason=error" in log
    assert f"fallback_from=commandcode:{M.COMMANDCODE_MODEL} reason=error" in log
    assert "detail=commandcode returned an unreadable answer" in log
    assert len(runner.calls) == 1


def test_an_empty_answer_steps_down_for_the_judge_only(tmp_path, monkeypatch):
    with_key(tmp_path, monkeypatch, "test-key")

    def empty_ollama(prompt, *, model):
        raise llm.BadAnswer("model answer was empty")

    seen = []
    judge = M.complete_for(
        tmp_path,
        "judge",
        "City Council",
        chat=empty_ollama,
        commandcode=commandcode_chat(seen),
    )
    text, receipt = judge("p")
    assert text == "commandcode text"
    assert receipt.provider == "commandcode"
    assert f"fallback_from=ollama:{llm.DEFAULT_MODEL} reason=error" in receipt.detail
    assert seen == [("p", M.COMMANDCODE_MODEL, "test-key")]

    recap_seen = []
    recap = M.complete_for(
        tmp_path,
        "recap",
        "City Council",
        chat=empty_ollama,
        commandcode=commandcode_chat(recap_seen),
    )
    with pytest.raises(llm.BadAnswer, match="empty"):
        recap("p")
    assert recap_seen == []


@pytest.mark.parametrize("envelope", [False, True])
def test_the_claude_sign_in_token_never_appears_in_output_or_error(
    tmp_path, monkeypatch, capsys, envelope
):
    sign_in = "oauth-sign-in-fake-0123456789"
    shaped = "sk-ant-api03-fake-key-9876543210"
    monkeypatch.setenv(M.SIGN_IN_TOKEN, sign_in)
    write_models(tmp_path, "recap", "claude:claude-opus-5-6")
    if envelope:
        out = json.dumps(
            {
                "type": "result",
                "subtype": "error",
                "is_error": True,
                "result": f"failed with {sign_in} and {shaped}",
            }
        )
    else:
        out = f"not json, failed with {sign_in} and {shaped}"
    runner = FakeRunner(out, 1, f"stderr carried {sign_in} and {shaped}")

    def down(prompt, *, model):
        raise llm.ModelUnreachable("down")

    def down_commandcode(prompt, *, model, key):
        raise llm.ModelUnreachable("down")

    with_key(tmp_path, monkeypatch, "secret-commandcode-key")
    complete = M.complete_for(
        tmp_path,
        "recap",
        "City Council",
        runner=runner,
        chat=down,
        commandcode=down_commandcode,
    )
    with pytest.raises(M.AllModelsOut) as caught:
        complete("p")
    message = str(caught.value)
    assert sign_in not in message and shaped not in message
    assert "***" in message
    log = capsys.readouterr().err
    assert sign_in not in log and shaped not in log


def test_a_commandcode_key_file_with_a_bom_works(tmp_path, monkeypatch):
    path = tmp_path / "commandcode.key"
    path.write_bytes(b"\xef\xbb\xbfbom-key-secret\n")
    monkeypatch.setenv(M.COMMANDCODE_KEY_FILE_ENV, str(path))
    assert M.commandcode_key() == "bom-key-secret"
    env = M.commandcode_child_env()
    assert env["ANTHROPIC_AUTH_TOKEN"] == "bom-key-secret"


def test_an_opencode_key_file_path_bom_and_override_work(tmp_path, monkeypatch):
    assert M.opencode_key_file({"USERPROFILE": str(tmp_path / "home")}) == (
        tmp_path / "home" / ".local" / "share" / "opencode" / "opencodego.key"
    )
    assert M.opencode_key_file({"CIVICCAST_OPENCODE_KEY_FILE": "other.key"}) == Path("other.key")
    assert M.opencode_key({"CIVICCAST_OPENCODE_KEY_FILE": str(tmp_path / "none")}) == ""
    path = tmp_path / "opencodego.key"
    path.write_bytes(b"\xef\xbb\xbfbom-opencode-key\n")
    monkeypatch.setenv(M.OPENCODE_KEY_FILE_ENV, str(path))
    assert M.opencode_key() == "bom-opencode-key"
    env = M.opencode_child_env()
    assert env["ANTHROPIC_AUTH_TOKEN"] == "bom-opencode-key"
    assert env["ANTHROPIC_BASE_URL"] == M.OPENCODE_ANTHROPIC_BASE_URL


def test_an_opencode_usage_limit_skips_it_for_fifteen_minutes(tmp_path, monkeypatch):
    now = 1_000_000.0
    monkeypatch.setattr(M.time, "time", lambda: now)
    M.note_usage_limit("out of credits", provider="opencode")
    assert M.skipped_reason("opencode") == "usage_limit"
    assert M.skipped_reason("commandcode") == ""
    now += M.DEEPSEEK_SKIP_S + 1
    assert M.skipped_reason("opencode") == ""


def test_retired_claude_55_picks_are_read_as_56(tmp_path):
    assert M.split_pick("claude:claude-opus-5-5") == ("claude", "claude-opus-5-6")
    assert M.split_pick("claude:claude-sonnet-5-5") == ("claude", "claude-sonnet-5-6")
    assert M.split_pick("claude:claude-haiku-5-5") == ("claude", "claude-haiku-5-5")
    (tmp_path / "models.json").write_text(
        json.dumps(
            {
                "format": 1,
                "tasks": {
                    "recap": {
                        "default": "claude:claude-sonnet-5-5",
                        "bodies": {"City Council": "claude:claude-opus-5-5"},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    settings = M.load_settings(tmp_path)
    assert settings.pick("recap", "City Council") == "claude:claude-opus-5-6"


def test_opencode_answers_when_ollama_and_commandcode_are_out(tmp_path, monkeypatch, capsys):
    with_key(tmp_path, monkeypatch, "commandcode-key")
    _, key = with_opencode_key(tmp_path, monkeypatch, "opencode-key")
    seen = []
    ollama = lambda prompt, *, model: (_ for _ in ()).throw(
        llm.ModelHttpError("model call failed: HTTP 429 Too Many Requests", 429)
    )
    commandcode = lambda prompt, *, model, key: (_ for _ in ()).throw(
        llm.ModelHttpError("commandcode call failed: HTTP 429 Too Many Requests", 429)
    )
    complete = M.complete_for(
        tmp_path,
        "article",
        "City Council",
        chat=ollama,
        commandcode=commandcode,
        opencode=opencode_chat(seen),
    )
    text, receipt = complete("PROMPT")
    assert text == "opencode text"
    assert seen == [("PROMPT", M.OPENCODE_MODEL, key)]
    assert receipt.provider == "opencode" and receipt.model == M.OPENCODE_MODEL
    assert "fallback_from=commandcode:" in receipt.detail
    assert "reason=usage_limit" in receipt.detail
    log = capsys.readouterr().err
    assert "commandcode usage limit" in log and "opencode" in log
    assert "reason=usage_limit" in log


def test_a_missing_opencode_key_skips_that_rung_with_a_clear_reason(tmp_path, monkeypatch, capsys):
    with_key(tmp_path, monkeypatch, "commandcode-key")
    # The autouse fixture leaves the OpenCode key file missing; Command Code has one.
    ollama = lambda prompt, *, model: (_ for _ in ()).throw(llm.ModelUnreachable("down"))
    commandcode = lambda prompt, *, model, key: (_ for _ in ()).throw(
        llm.ModelHttpError("commandcode call failed: HTTP 429 Too Many Requests", 429)
    )
    runner = FakeRunner(ok_json("claude answer", "claude-opus-5-6"))
    complete = M.complete_for(
        tmp_path,
        "recap",
        "City Council",
        chat=ollama,
        commandcode=commandcode,
        runner=runner,
    )
    text, receipt = complete("p")
    assert text == "claude answer"
    assert receipt.provider == "claude"
    assert receipt.detail.startswith("fallback_from=opencode:deepseek-v4.1-flash reason=no_key")
    log = capsys.readouterr().err
    assert "opencode has no key file" in log
    assert "fallback_from=opencode:deepseek-v4.1-flash reason=no_key" in log


def test_opencode_request_sends_a_stable_session_id_user_agent_and_key(tmp_path, monkeypatch):
    with_key(tmp_path, monkeypatch, "commandcode-key")
    _, key = with_opencode_key(tmp_path, monkeypatch, "secret-opencode-key")
    seen = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps(
                {
                    "choices": [
                        {"message": {"content": "opencode answer"}, "finish_reason": "stop"}
                    ],
                    "usage": {"prompt_tokens": 4, "completion_tokens": 2},
                }
            ).encode("utf-8")

    def urlopen(request, timeout=None):
        seen.append(
            {
                "url": request.full_url,
                "headers": {k.lower(): v for k, v in request.header_items()},
                "body": json.loads(request.data.decode("utf-8")),
                "timeout": timeout,
            }
        )
        return Response()

    monkeypatch.setattr(M.urllib.request, "urlopen", urlopen)
    ollama = lambda prompt, *, model: (_ for _ in ()).throw(llm.ModelUnreachable("down"))
    commandcode = lambda prompt, *, model, key: (_ for _ in ()).throw(llm.ModelUnreachable("down"))
    complete = M.complete_for(
        tmp_path, "recap", "Library Board", chat=ollama, commandcode=commandcode
    )
    first, receipt = complete("PROMPT ONE")
    complete("PROMPT TWO")
    assert first == "opencode answer"
    assert receipt.provider == "opencode" and receipt.model == M.OPENCODE_MODEL
    assert len(seen) == 2
    for call in seen:
        assert call["url"] == M.OPENCODE_URL
        assert call["headers"]["authorization"] == f"Bearer {key}"
        assert call["headers"]["user-agent"] == M.OPENCODE_USER_AGENT
        assert call["body"]["model"] == M.OPENCODE_MODEL
    sessions = [call["headers"][M.OPENCODE_SESSION_HEADER] for call in seen]
    assert sessions[0] == sessions[1]
    assert str(uuid.UUID(sessions[0])) == sessions[0]
    assert key not in receipt.line()


@pytest.mark.parametrize(
    "text",
    [
        "You are out of credits",
        "Your account has run out of credits. Add credits to continue.",
        "No remaining credits",
        "Insufficient balance",
        "Your credits have been depleted",
    ],
)
def test_out_of_credits_replies_are_usage_limits(text):
    assert M.is_usage_limit(text)


@pytest.mark.parametrize("provider", ["commandcode", "opencode"])
def test_an_out_of_credits_http_reply_steps_down_as_a_usage_limit(tmp_path, monkeypatch, provider):
    with_key(tmp_path, monkeypatch, "commandcode-key")
    with_opencode_key(tmp_path, monkeypatch, "opencode-key")

    def refuse(request, timeout=None):
        raise urllib.error.HTTPError(
            request.full_url, 402, "Payment Required", {}, io.BytesIO(b"You are out of credits")
        )

    monkeypatch.setattr(M.urllib.request, "urlopen", refuse)
    call = M.commandcode_chat if provider == "commandcode" else M.opencode_chat
    with pytest.raises(llm.ModelHttpError) as caught:
        call("PROMPT")
    assert M.out_reason(caught.value) == "usage_limit"
    assert "HTTP 402 Payment Required" in str(caught.value)
    assert "out of credits" in str(caught.value).lower()


def test_the_opencode_key_never_appears_in_a_log_line_or_error(tmp_path, monkeypatch, capsys):
    _, key = with_opencode_key(tmp_path, monkeypatch, "super-secret-opencode-key")

    def refuse(request, timeout=None):
        raise urllib.error.HTTPError(
            request.full_url,
            404,
            "Not Found",
            {},
            io.BytesIO(f"bad key {key}".encode()),
        )

    monkeypatch.setattr(M.urllib.request, "urlopen", refuse)

    def chat(prompt, *, model):
        raise llm.ModelUnreachable("ollama down")

    runner = FakeRunner(limit_json(SIGN_IN_FAILURES[0]), 1)
    complete = M.complete_for(tmp_path, "recap", "City Council", chat=chat, runner=runner)
    with pytest.raises(M.AllModelsOut) as caught:
        complete("PROMPT")
    message = str(caught.value)
    assert key not in message
    assert "opencode" in message and "HTTP 404 Not Found" in message
    log = capsys.readouterr().err
    assert key not in log
    assert "detail=opencode call failed: HTTP 404 Not Found: bad key ***" in log


def test_an_opencode_error_reply_with_an_http_status_is_a_usage_limit(monkeypatch):
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps({"error": {"code": 402, "message": "You are out of credits"}}).encode(
                "utf-8"
            )

    monkeypatch.setattr(M.urllib.request, "urlopen", lambda request, timeout=None: Response())
    with pytest.raises(llm.ModelHttpError) as caught:
        M.opencode_chat("PROMPT", key="test-key")
    assert caught.value.status == 402
    assert M.out_reason(caught.value) == "usage_limit"


@pytest.mark.parametrize(
    "builder", [M.deepseek_child_env, M.commandcode_child_env, M.opencode_child_env]
)
def test_deepseek_cli_may_write_a_long_story(builder):
    assert builder({})["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] == str(M.DEEPSEEK_MAX_OUTPUT)
    assert M.DEEPSEEK_MAX_OUTPUT > 32_000
