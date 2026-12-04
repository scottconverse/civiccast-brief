import json
import time

import pytest

from civiccast_brief.script import llm
from civiccast_brief.script.cli import main
from civiccast_brief.script.recap import Claim, Recap, save_recap
from civiccast_brief.script.writer import ScriptLine, save_script


def ndjson(*chunks: dict) -> list[bytes]:
    return [(json.dumps(chunk) + "\n").encode("utf-8") for chunk in chunks]


def test_read_stream_joins_chunks_and_reads_receipt():
    lines = ndjson(
        {"message": {"content": "[S1] Hel"}, "done": False},
        {"message": {"content": "lo."}, "done": False},
        {"done": True, "done_reason": "stop", "prompt_eval_count": 12, "eval_count": 7},
    )
    text, receipt = llm.read_stream(lines, started=time.monotonic())
    assert text == "[S1] Hello."
    assert (receipt.prompt_tokens, receipt.output_tokens, receipt.done_reason) == (12, 7, "stop")


def test_read_stream_reports_error_chunk():
    with pytest.raises(llm.ModelError, match="boom"):
        llm.read_stream(ndjson({"error": "boom"}), started=time.monotonic())


def test_read_stream_flags_cut_off_answer():
    lines = ndjson(
        {"message": {"content": "[S1] unfinished"}},
        {"done": True, "done_reason": "length", "eval_count": 32000},
    )
    with pytest.raises(llm.ModelCutOff):
        llm.read_stream(lines, started=time.monotonic())


def test_read_stream_flags_a_cutoff_during_thinking_before_any_answer():
    lines = ndjson(
        {"message": {"thinking": "Analysis still in progress", "content": ""}},
        {"done": True, "done_reason": "length", "eval_count": 32000},
    )
    with pytest.raises(llm.ModelCutOff, match="output cap"):
        llm.read_stream(lines, started=time.monotonic())


def test_read_stream_rejects_empty_answer():
    with pytest.raises(llm.ModelError, match="empty"):
        llm.read_stream(ndjson({"done": True, "done_reason": "stop"}), started=time.monotonic())


def _fixture_recap(tmp_path):
    recap = Recap(
        city="Longmont",
        body="City Council",
        meeting_date="October 20, 2026",
        video_id="rsagM9xn28Y",
        claims=(
            Claim(
                "c01",
                "Meeting",
                "The Longmont City Council met on October 20, 2026.",
                "0:00:00",
                "Longmont City Council Regular Session - October 20, 2026",
            ),
            Claim(
                "c02",
                "Live stream",
                "The meeting video is on the city's YouTube channel.",
                "0:05:20",
                "viewed at the city's YouTube channel",
            ),
        ),
    )
    path = tmp_path / "recap.json"
    save_recap(recap, path)
    return path


def test_cli_check_fails_without_the_youtube_outro_and_writes_report(tmp_path, capsys):
    recap_path = _fixture_recap(tmp_path)
    lines = [
        ScriptLine(
            "S1", "CivicCast Brief, Longmont, October twentieth, twenty twenty-six.", ("c01",)
        ),
        ScriptLine("S1", "The meeting video is on the city's YouTube channel.", ("c02",)),
        ScriptLine("S2", "That's a big number.", ()),
    ]
    script_path = tmp_path / "script.json"
    save_script(lines, tmp_path / "script.txt", script_path)
    report_path = tmp_path / "report.txt"
    code = main(
        [
            "check",
            "--recap",
            str(recap_path),
            "--script",
            str(script_path),
            "--report",
            str(report_path),
        ]
    )
    assert code == 1
    out = capsys.readouterr().out
    assert "CHECK RESULT: FAIL" in out
    assert "outro" in out
    assert report_path.read_text(encoding="utf-8").startswith("CHECK RESULT: FAIL")


def test_cli_check_exit_zero_when_clean(tmp_path, capsys):
    recap_path = _fixture_recap(tmp_path)
    lines = [
        ScriptLine(
            "S1", "CivicCast Brief, Longmont, October twentieth, twenty twenty-six.", ("c01",)
        ),
        ScriptLine("S1", "The meeting video is on the city's YouTube channel.", ("c02",)),
        ScriptLine("S2", "Watch the video on the city's YouTube channel.", ("c02",)),
    ]
    script_path = tmp_path / "script.json"
    save_script(lines, tmp_path / "script.txt", script_path)
    code = main(["check", "--recap", str(recap_path), "--script", str(script_path)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "CHECK RESULT: PASS" in out


def test_cli_rejects_missing_command():
    with pytest.raises(SystemExit):
        main([])


def test_cli_write_asks_once_more_when_the_model_answers_nothing(tmp_path, monkeypatch, capsys):
    from civiccast_brief.script import cli

    recap_path = _fixture_recap(tmp_path)
    answer = "\n".join(
        json.dumps(line)
        for line in [
            {"speaker": "S1", "text": "CivicCast Brief, Longmont.", "claim_ids": ["c01"]},
            {"speaker": "S1", "text": "The council voted.", "claim_ids": ["c01"]},
            {
                "speaker": "S2",
                "text": "Watch it on the city's YouTube channel.",
                "claim_ids": ["c01"],
            },
        ]
    )
    calls = []

    def writer(args, recap):
        def complete(prompt):
            calls.append(prompt)
            if len(calls) == 1:
                raise llm.ModelError("model answer was empty")
            return answer

        return complete

    monkeypatch.setattr(cli, "_writer", writer)
    out = tmp_path / "script.txt"
    assert main(["write", "--recap", str(recap_path), "--out", str(out)]) == 0
    assert len(calls) == 2
    assert "asking once more" in capsys.readouterr().err


def test_cli_write_drops_a_chapter_mark_with_no_line_in_it(tmp_path, monkeypatch, capsys):
    from civiccast_brief.audio.lines import read_script
    from civiccast_brief.script import cli

    recap_path = _fixture_recap(tmp_path)
    answer = "\n".join(
        json.dumps(line)
        for line in [
            {"speaker": "S1", "text": "CivicCast Brief, Longmont.", "claim_ids": ["c01"]},
            {"speaker": "CHAPTER", "text": "October 20 meeting", "claim_ids": ["c01"]},
            {"speaker": "CHAPTER", "text": "Live stream", "claim_ids": ["c02"]},
            {"speaker": "S1", "text": "The meeting video is online.", "claim_ids": ["c02"]},
            {
                "speaker": "S2",
                "text": "Watch it on the city's YouTube channel.",
                "claim_ids": ["c02"],
            },
        ]
    )
    monkeypatch.setattr(cli, "_writer", lambda args, recap: lambda prompt: answer)
    out = tmp_path / "script.txt"
    main(["write", "--recap", str(recap_path), "--out", str(out)])

    assert "dropped empty chapter: October 20 meeting" in capsys.readouterr().out
    assert [c.title for c in read_script(out).chapters] == ["Live stream"]


@pytest.fixture
def captured_chat(monkeypatch):
    calls = []

    class Response:
        def __enter__(self):
            return iter(
                ndjson(
                    {"message": {"content": "A real-shaped response"}},
                    {"done": True, "done_reason": "stop"},
                )
            )

        def __exit__(self, *args):
            return False

    def open_request(request, **kwargs):
        calls.append(json.loads(request.data))
        return Response()

    monkeypatch.setattr(llm.urllib.request, "urlopen", open_request)
    monkeypatch.delenv("CIVICCAST_LLM_CONTEXT_TOKENS", raising=False)
    monkeypatch.delenv("CIVICCAST_LLM_OUTPUT_CAP", raising=False)
    monkeypatch.delenv("CIVICCAST_LLM_THINKING", raising=False)
    return calls


def test_chat_default_resources_and_deepseek_low_unchanged(captured_chat):
    llm.chat("test")
    body = captured_chat[0]
    assert body["options"] == {"num_predict": 32000, "num_ctx": 131072}
    assert body["model"] == llm.DEFAULT_MODEL == "deepseek-v4.1-flash:1017-cloud"
    assert body["think"] == "low"


def test_chat_process_scoped_resource_overrides(monkeypatch, captured_chat):
    monkeypatch.setenv("CIVICCAST_LLM_CONTEXT_TOKENS", "16384")
    monkeypatch.setenv("CIVICCAST_LLM_OUTPUT_CAP", "4096")
    llm.chat("test", model="qwen3.5:2b")
    assert captured_chat[0]["options"] == {"num_predict": 4096, "num_ctx": 16384}
    assert captured_chat[0]["think"] == "low"


def test_explicit_resource_arguments_override_even_invalid_environment(monkeypatch, captured_chat):
    monkeypatch.setenv("CIVICCAST_LLM_CONTEXT_TOKENS", "invalid-private-value")
    monkeypatch.setenv("CIVICCAST_LLM_OUTPUT_CAP", "invalid-private-value")
    llm.chat("test", context=llm.DEFAULT_CONTEXT, output_cap=llm.DEFAULT_OUTPUT_CAP)
    assert captured_chat[0]["options"] == {"num_predict": 32000, "num_ctx": 131072}


@pytest.mark.parametrize(
    "name,bad",
    [
        ("CIVICCAST_LLM_CONTEXT_TOKENS", "1023"),
        ("CIVICCAST_LLM_CONTEXT_TOKENS", "131073"),
        ("CIVICCAST_LLM_OUTPUT_CAP", "127"),
        ("CIVICCAST_LLM_OUTPUT_CAP", "32001"),
        ("CIVICCAST_LLM_OUTPUT_CAP", "-200"),
        ("CIVICCAST_LLM_OUTPUT_CAP", "1.5"),
        ("CIVICCAST_LLM_OUTPUT_CAP", ""),
        ("CIVICCAST_LLM_OUTPUT_CAP", "private-key-value"),
    ],
)
def test_invalid_env_resource_limits_fail_before_network_without_echoing_value(
    monkeypatch, captured_chat, name, bad
):
    monkeypatch.setenv(name, bad)
    with pytest.raises(llm.ModelError) as error:
        llm.chat("test")
    assert name in str(error.value)
    if bad:
        assert bad not in str(error.value)
    assert captured_chat == []


@pytest.mark.parametrize("context,cap", [(1024, 128), (131072, 32000)])
def test_env_resource_boundaries_are_accepted(monkeypatch, captured_chat, context, cap):
    monkeypatch.setenv("CIVICCAST_LLM_CONTEXT_TOKENS", str(context))
    monkeypatch.setenv("CIVICCAST_LLM_OUTPUT_CAP", str(cap))
    llm.chat("test")
    assert captured_chat[0]["options"] == {"num_predict": cap, "num_ctx": context}


@pytest.mark.parametrize("setting,expected", [("false", False), ("true", True)])
def test_explicit_local_model_thinking_setting_payload_and_receipt(
    monkeypatch, captured_chat, setting, expected
):
    monkeypatch.setenv("CIVICCAST_LLM_THINKING", setting)
    _, receipt = llm.chat("test", model="qwen3.5:2b")
    assert captured_chat[0]["think"] is expected
    assert f"effort={setting}" in receipt.line()
    assert llm.DEFAULT_EFFORT == "low"


@pytest.mark.parametrize(
    "model", [llm.DEFAULT_MODEL, "deepseek-v4.1-flash:1017", "ollama/deepseek-1017:latest"]
)
def test_thinking_override_cannot_change_deepseek_1017(monkeypatch, captured_chat, model):
    monkeypatch.setenv("CIVICCAST_LLM_THINKING", "false")
    with pytest.raises(llm.ModelError, match="LOW effort is protected"):
        llm.chat("test", model=model)
    assert captured_chat == []


@pytest.mark.parametrize("value", ["off", "low", "False", "", "private-secret-value"])
def test_invalid_local_thinking_setting_is_safe_before_network(monkeypatch, captured_chat, value):
    monkeypatch.setenv("CIVICCAST_LLM_THINKING", value)
    with pytest.raises(llm.ModelError) as error:
        llm.chat("test", model="qwen3.5:2b")
    assert str(error.value) == "CIVICCAST_LLM_THINKING must be true or false."
    assert captured_chat == []


def test_thinking_override_rejects_cloud_model(monkeypatch, captured_chat):
    monkeypatch.setenv("CIVICCAST_LLM_THINKING", "false")
    with pytest.raises(llm.ModelError, match="local model"):
        llm.chat("test", model="qwen3.5:cloud-cloud")
    assert captured_chat == []
