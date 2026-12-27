import io
import json
import time
import urllib.error
from itertools import pairwise

import pytest

from civiccast_brief.script import llm
from civiccast_brief.script.cli import main
from civiccast_brief.script.recap import Claim, Recap, save_recap
from civiccast_brief.script.writer import ScriptLine, save_script

#: These tests are about the writer and the command line; test_spoken.py is about the reader.
pytestmark = pytest.mark.usefixtures("agreeing_reader")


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


def test_chat_names_an_unreachable_model_server(monkeypatch):
    """Nederland, Dec 6 2026: Ollama was down and the run reported an incomplete recap."""

    def refuse(*_args, **_kwargs):
        raise urllib.error.URLError(ConnectionRefusedError(10061, "No connection could be made"))

    monkeypatch.setattr(llm.urllib.request, "urlopen", refuse)
    with pytest.raises(
        llm.ModelUnreachable,
        match=r"model server unreachable at http://127\.0\.0\.1:11434/api/chat.*ollama",
    ):
        llm.chat("hello")


def test_chat_keeps_a_read_timeout_as_a_model_error(monkeypatch):
    """A slow answer is not an unreachable server; it stays an ordinary model failure."""

    def slow(*_args, **_kwargs):
        raise urllib.error.URLError(TimeoutError("timed out"))

    monkeypatch.setattr(llm.urllib.request, "urlopen", slow)
    with pytest.raises(llm.ModelError) as caught:
        llm.chat("hello")
    assert not isinstance(caught.value, llm.ModelUnreachable)


def test_chat_reads_the_http_429_body_from_the_error(monkeypatch):
    body = json.dumps(
        {
            "error": "you (name) have reached your monthly usage limit, add usage credits: "
            "https://ollama.com/settings (ref: x)"
        }
    ).encode("utf-8")

    def refuse(request, timeout=None):
        raise urllib.error.HTTPError(
            request.full_url, 429, "Too Many Requests", {}, io.BytesIO(body)
        )

    monkeypatch.setattr(llm.urllib.request, "urlopen", refuse)
    with pytest.raises(llm.ModelHttpError) as caught:
        llm.chat("hello")
    assert caught.value.status == 429
    assert "monthly usage limit" in str(caught.value)
    assert "add usage credits" in str(caught.value)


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


def _short_answer() -> str:
    return "\n".join(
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


def test_cli_write_asks_once_more_when_the_answer_hits_the_output_cap(
    tmp_path, monkeypatch, capsys
):
    """Longmont Library, Dec 3 2026: a cut-off answer left no script at all."""
    from civiccast_brief.script import cli

    recap_path = _fixture_recap(tmp_path)
    calls = []

    def writer(args, recap):
        def complete(prompt):
            calls.append(prompt)
            if len(calls) == 1:
                raise llm.ModelCutOff("model answer hit the output cap")
            return _short_answer()

        return complete

    monkeypatch.setattr(cli, "_writer", writer)
    out = tmp_path / "script.txt"
    assert main(["write", "--recap", str(recap_path), "--out", str(out)]) == 0
    assert len(calls) == 2
    assert "LENGTH: 850 to 1000 spoken words" in calls[0]
    assert "LENGTH: 600 to 750 spoken words" in calls[1]
    assert "output cap" in capsys.readouterr().err


def _long_recap(count: int):
    """A long meeting: a vote and a dollar amount near the start, middle and end, and a comment."""

    said = {
        3: "The motion to approve Ordinance 2026-75 passed 6 to 1.",
        count // 2: "The contract costs $1.2 million.",
        count - 2: "The council voted 5 to 2 to deny the appeal.",
        count - 1: "A resident asked the council to fix the road.",
    }
    claims = tuple(
        Claim(f"c{n:03d}", f"Item {n // 10}", said.get(n, "The street is wide."), "0:00:01", "q")
        for n in range(count)
    )
    return Recap("Longmont", "City Council", "November 3, 2026", "abc", claims), said


@pytest.mark.parametrize(("count", "kept"), [(278, 60), (412, 60), (60, 30)])
def test_the_second_ask_after_a_cutoff_holds_far_fewer_claims(tmp_path, monkeypatch, count, kept):
    """Nederland Parks, Dec 18 2026: the second ask held all 278 claims again and was cut off
    again."""
    from civiccast_brief.script import cli

    recap, said = _long_recap(count)
    path = tmp_path / "recap.json"
    save_recap(recap, path)
    asked = []

    def writer(args, recap):
        def complete(prompt):
            asked.append(json.loads(prompt[prompt.rindex("may use):") + len("may use):") :]))
            if len(asked) == 1:
                raise llm.ModelCutOff("model answer hit the output cap")
            return _short_answer()

        return complete

    monkeypatch.setattr(cli, "_writer", writer)
    main(["write", "--recap", str(path), "--out", str(tmp_path / "script.txt")])
    first, second = asked
    assert (len(first), len(second)) == (count, kept)
    ids = [claim["id"] for claim in second]
    assert ids == sorted(ids)
    assert {f"c{n:03d}" for n in said} <= set(ids)
    # The rest is spread over the whole meeting, not taken from its start.
    numbers = [int(claim_id[1:]) for claim_id in ids]
    assert max(b - a for a, b in pairwise(numbers)) <= 2 * count / kept


def test_the_second_ask_keeps_every_vote_and_amount_even_past_its_size():
    from civiccast_brief.script.cli import main_claims

    claims = tuple(
        Claim(f"c{n:03d}", "Vote", f"The motion passed {n} to 1.", "0:00:01", "q")
        for n in range(2, 122)
    )
    recap = Recap("Longmont", "City Council", "November 3, 2026", "abc", claims)
    assert main_claims(recap) == recap


def test_the_smaller_second_ask_runs_when_the_backup_for_claude_is_cut_off(tmp_path, monkeypatch):
    from civiccast_brief import models
    from civiccast_brief.script import cli

    city = tmp_path / "city"
    city.mkdir()
    (city / "models.json").write_text(
        json.dumps(
            {
                "format": 1,
                "tasks": {"script": {"default": "claude:claude-opus-5-6", "bodies": {}}},
            }
        ),
        encoding="utf-8",
    )
    recap, _said = _long_recap(278)
    path = tmp_path / "recap.json"
    save_recap(recap, path)
    asked = []

    def chat(prompt, *, model):
        asked.append(len(json.loads(prompt[prompt.rindex("may use):") + len("may use):") :])))
        if len(asked) == 1:
            raise llm.ModelCutOff("model answer hit the output cap")
        return _short_answer(), None

    def signed_out(command, prompt, env):
        return 1, json.dumps({"is_error": True, "result": "Not logged in"}), ""

    complete = models.complete_for(city, "script", "City Council", runner=signed_out, chat=chat)
    monkeypatch.setattr(cli, "_writer", lambda args, recap: lambda prompt: complete(prompt)[0])
    main(["write", "--recap", str(path), "--out", str(tmp_path / "script.txt")])
    assert asked == [278, 60]


def test_cli_write_still_fails_after_a_second_cutoff(tmp_path, monkeypatch, capsys):
    from civiccast_brief.script import cli

    recap_path = _fixture_recap(tmp_path)

    def writer(args, recap):
        def complete(prompt):
            raise llm.ModelCutOff("model answer hit the output cap")

        return complete

    monkeypatch.setattr(cli, "_writer", writer)
    out = tmp_path / "script.txt"
    assert main(["write", "--recap", str(recap_path), "--out", str(out)]) == 1
    assert not out.exists()
    assert "output cap" in capsys.readouterr().err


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
