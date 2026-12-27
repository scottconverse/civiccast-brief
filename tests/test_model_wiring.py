"""The recap, judge and script writers take the city's model picks (models.json)."""

import json

import pytest

from civiccast_brief import models
from civiccast_brief.meeting import cli as meeting_cli
from civiccast_brief.script import cli as script_cli
from civiccast_brief.script import llm
from civiccast_brief.script.recap import Claim, Recap, save_recap
from civiccast_brief.script.writer import ScriptLine, save_script

MEMBER = {"name": "Joan Peck", "first": "Joan", "last": "Peck", "role": "Mayor"}


def _city(tmp_path, body):
    city = tmp_path / "city"
    city.mkdir()
    (city / "city.json").write_text(json.dumps({"slug": "longmont", "name": "Longmont"}))
    roster = {"city": "Longmont", "body": body, "state": "Colorado", "members": [MEMBER]}
    (city / "roster.json").write_text(json.dumps(roster))
    return city


@pytest.fixture
def providers(monkeypatch, tmp_path):
    """Record which provider and model each writer was made for, and answer for it."""
    monkeypatch.setenv(models.COMMANDCODE_KEY_FILE_ENV, str(tmp_path / "missing.key"))
    made = []

    def fake(provider):
        def make(model, *, task="", body="", **_):
            made.append((provider, model, task, body))
            return lambda prompt: (
                f"{provider} answer",
                models.ModelReceipt(provider, model, 0.0, task, body, ""),
            )

        return make

    monkeypatch.setattr(models, "claude_complete", fake("claude"))
    monkeypatch.setattr(models, "ollama_complete", fake("ollama"))
    monkeypatch.setattr(models, "commandcode_complete", fake("commandcode"))
    return made


@pytest.fixture
def pipeline_run(monkeypatch):
    seen = {}

    def run(video_id, out, **kwargs):
        seen.update(kwargs)
        return {"video_id": video_id}

    monkeypatch.setattr(meeting_cli, "run", run)
    return seen


def test_council_recap_and_judge_start_at_the_top_of_the_ladder(tmp_path, providers, pipeline_run):
    city = _city(tmp_path, "City Council")
    code = meeting_cli.main(
        ["run", "oWZpzjzjwnE", "--out", str(tmp_path / "o"), "--city", str(city)]
    )

    assert code == 0
    text, _ = pipeline_run["complete"]("prompt")
    assert text == "ollama answer"
    assert pipeline_run["judge_complete"]("prompt")[0] == "ollama answer"
    assert providers == [
        ("ollama", llm.DEFAULT_MODEL, "recap", "City Council"),
        ("ollama", llm.DEFAULT_MODEL, "judge", "City Council"),
    ]
    assert (
        pipeline_run["model"]
        == f"recap=ollama:{llm.DEFAULT_MODEL} judge=ollama:{llm.DEFAULT_MODEL}"
    )


def test_a_board_uses_deepseek_and_models_json_can_change_a_task(tmp_path, providers, pipeline_run):
    city = _city(tmp_path, "Planning and Zoning Commission")
    (city / "models.json").write_text(
        json.dumps(
            {
                "format": 1,
                "tasks": {"judge": {"default": "claude:claude-sonnet-5-6", "bodies": {}}},
            }
        )
    )
    assert (
        meeting_cli.main(["run", "PZPZPZPZPZ1", "--out", str(tmp_path / "o"), "--city", str(city)])
        == 0
    )
    assert pipeline_run["complete"]("prompt")[0] == "ollama answer"
    assert pipeline_run["judge_complete"]("prompt")[0] == "claude answer"
    assert providers == [
        ("ollama", llm.DEFAULT_MODEL, "recap", "Planning and Zoning Commission"),
        ("claude", "claude-sonnet-5-6", "judge", "Planning and Zoning Commission"),
    ]


def test_model_flag_tries_that_model_first_and_no_city_uses_the_ladder(
    tmp_path, providers, pipeline_run
):
    city = _city(tmp_path, "City Council")
    out = str(tmp_path / "o")
    assert (
        meeting_cli.main(["run", "v", "--out", out, "--city", str(city), "--model", "qwen3:8b"])
        == 0
    )
    assert pipeline_run["model"] == "qwen3:8b"
    assert pipeline_run["complete"]("prompt")[0] == "ollama answer"
    assert pipeline_run["judge_complete"]("prompt")[0] == "ollama answer"
    assert providers == [
        ("ollama", "qwen3:8b", "recap", "City Council"),
        ("ollama", "qwen3:8b", "judge", "City Council"),
    ]
    providers.clear()
    assert meeting_cli.main(["run", "v", "--out", out]) == 0
    assert pipeline_run["model"] == llm.DEFAULT_MODEL
    assert pipeline_run["complete"]("prompt")[0] == "ollama answer"
    assert pipeline_run["judge_complete"]("prompt")[0] == "ollama answer"
    assert providers == [
        ("ollama", llm.DEFAULT_MODEL, "recap", ""),
        ("ollama", llm.DEFAULT_MODEL, "judge", ""),
    ]


def _recap(tmp_path, body, video_id="oWZpzjzjwnE"):
    path = tmp_path / "recap.json"
    path.write_text(
        json.dumps(
            {
                "city": "Longmont",
                "body": body,
                "meeting_date": "November 3, 2026",
                "video_id": video_id,
                "claims": [],
            }
        )
    )
    return script_cli.load_recap(path)


def _args(city=None, model=None):
    return script_cli.argparse.Namespace(city=city, model=model)


def test_script_writer_takes_the_pick_for_script_or_roundup(tmp_path, providers):
    city = _city(tmp_path, "City Council")
    (city / "models.json").write_text(
        json.dumps(
            {
                "format": 1,
                "tasks": {
                    "script": {
                        "default": models.DEEPSEEK,
                        "bodies": {"City Council": "claude:claude-opus-5-6"},
                    },
                    "roundup": {
                        "default": models.DEEPSEEK,
                        "bodies": {"City Council": "claude:claude-opus-5-6"},
                    },
                },
            }
        )
    )
    script_cli._writer(_args(city), _recap(tmp_path, "City Council"))("p")
    script_cli._writer(_args(city), _recap(tmp_path, "City Council", script_cli.ROUNDUP_ID))("p")
    script_cli._writer(_args(city), _recap(tmp_path, "Historic Preservation Commission"))("p")
    assert providers == [
        ("claude", "claude-opus-5-6", "script", "City Council"),
        ("claude", "claude-opus-5-6", "roundup", "City Council"),
        ("ollama", llm.DEFAULT_MODEL, "script", "Historic Preservation Commission"),
    ]


def test_script_writer_model_flag_overrides_the_pick(tmp_path, providers):
    city = _city(tmp_path, "City Council")
    assert (
        script_cli._writer(_args(city, "qwen3:8b"), _recap(tmp_path, "City Council"))("p")
        == "ollama answer"
    )
    assert providers == [("ollama", "qwen3:8b", "script", "City Council")]


def test_script_writer_without_a_city_uses_the_ladder(tmp_path, providers):
    assert (
        script_cli._writer(_args(None), _recap(tmp_path, "Library Board"))("p") == "ollama answer"
    )
    assert providers == [("ollama", llm.DEFAULT_MODEL, "script", "Library Board")]


def test_script_writer_model_flag_falls_to_the_next_rung_when_it_fails(
    tmp_path, providers, monkeypatch
):
    city = _city(tmp_path, "City Council")

    def down(model, **kw):
        providers.append(("ollama-down", model, kw.get("task", ""), kw.get("body", "")))
        raise llm.ModelUnreachable("down")

    monkeypatch.setattr(models, "ollama_complete", down)
    assert (
        script_cli._writer(_args(city, "qwen3:8b"), _recap(tmp_path, "City Council"))("p")
        == "claude answer"
    )
    assert providers == [
        ("ollama-down", "qwen3:8b", "script", "City Council"),
        ("claude", "claude-opus-5-6", "script", "City Council"),
    ]


def test_script_check_model_check_uses_the_ladder_without_a_model(tmp_path, providers, capsys):
    recap = Recap(
        city="Longmont",
        body="Library Board",
        meeting_date="October 20, 2026",
        video_id="v",
        claims=(
            Claim(
                "c01",
                "Meeting",
                "The council met on October 20, 2026.",
                "0:00:00",
                "The council met on October 20, 2026.",
            ),
        ),
    )
    recap_path = tmp_path / "recap.json"
    save_recap(recap, recap_path)
    script_path = tmp_path / "script.json"
    save_script(
        [ScriptLine("S1", "The council met on October 20, 2026.", ("c01",))],
        tmp_path / "script.txt",
        script_path,
    )
    script_cli.main(
        [
            "check",
            "--recap",
            str(recap_path),
            "--script",
            str(script_path),
            "--model-check",
        ]
    )
    capsys.readouterr()
    assert ("ollama", llm.DEFAULT_MODEL, "script", "Library Board") in providers
