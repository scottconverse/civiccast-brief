"""The written episode title: checked like a headline, rewritten once, else no title."""

from __future__ import annotations

import json

import pytest

from civiccast_brief import models
from civiccast_brief.article.__main__ import main
from civiccast_brief.article.title import Title, check_title, write_title
from civiccast_brief.script import llm
from civiccast_brief.script.recap import Claim, Recap, recap_to_dict

RECAP = Recap(
    city="Longmont",
    body="City Council and Planning and Zoning Commission",
    meeting_date="October 6, 2026 and October 20, 2026",
    video_id="roundup",
    claims=(
        Claim(
            id="m1-c01",
            topic="October 6, 2026: Rezoning",
            text="[October 6, 2026 meeting] The commission recommended the Sunset rezoning 5-0.",
            timestamp="0:40:00",
            quote="five to zero",
        ),
        Claim(
            id="m2-c01",
            topic="October 20, 2026: Annexation",
            text="[October 20, 2026 meeting] The council approved the St. Vrain annexation 6-1.",
            timestamp="1:02:03",
            quote="six to one",
        ),
    ),
)


def answer(title: str, ids: list[str]) -> str:
    return json.dumps({"title": title, "claim_ids": ids})


def test_a_title_built_from_its_claims_passes() -> None:
    title = Title("Council approves St. Vrain annexation 6-1", ("m2-c01",))
    assert check_title(RECAP, title) == []


def test_a_title_with_a_name_or_number_its_claims_lack_fails() -> None:
    codes = {i.code for i in check_title(RECAP, Title("Mayor Peck wins 7-0 vote", ("m2-c01",)))}
    assert {"name", "number", "news_headline"} <= codes
    # The commission's 5-0 is a claim, but not one this title cites.
    issues = check_title(RECAP, Title("Council votes 5-0", ("m2-c01",)))
    assert [i.message for i in issues if i.code == "number"] == [
        "number 0 is not in the cited claims",
        "number 5 is not in the cited claims",
    ]


def test_a_title_without_claims_or_too_long_fails() -> None:
    assert {i.code for i in check_title(RECAP, Title("Council meets", ()))} == {
        "uncited",
        "news_headline",
    }
    long = Title(" ".join(["council"] * 15), ("m2-c01",))
    assert {i.code for i in check_title(RECAP, long)} == {"length", "news_headline"}


def test_write_title_rewrites_once_with_the_problems() -> None:
    prompts: list[str] = []
    answers = iter(
        [
            answer("Council approves annexation 7-0", ["m2-c01"]),
            answer("Council approves annexation 6-1", ["m2-c01"]),
        ]
    )

    def complete(prompt: str) -> str:
        prompts.append(prompt)
        return next(answers)

    title = write_title(RECAP, complete)
    assert title == Title("Council approves annexation 6-1", ("m2-c01",))
    assert "number 7 is not in the cited claims" in prompts[1]


def test_write_title_gives_none_when_both_drafts_fail() -> None:
    assert write_title(RECAP, lambda _: answer("Mayor Peck approves it", ["m2-c01"])) is None
    assert write_title(RECAP, lambda _: "no json here") is None


def test_a_title_that_copies_a_claim_is_not_a_title() -> None:
    raw = Title(
        "[October 6, 2026 meeting] The commission recommended the Sunset rezoning 5-0",
        ("m1-c01",),
    )
    codes = {issue.code for issue in check_title(RECAP, raw)}
    assert {"claim_label", "raw_claim"} <= codes


@pytest.mark.parametrize("failure", [llm.ModelTimeout, llm.ModelUnreachable, models.ModelCallError])
def test_a_model_that_fails_leaves_the_dated_title_and_no_crash(
    tmp_path, monkeypatch, capsys, failure
) -> None:
    def chat(prompt, **_options):
        raise failure("the model did not answer")

    def claude(model, **_options):
        def complete(_prompt):
            raise failure("the model did not answer")

        return complete

    monkeypatch.setenv(models.COMMANDCODE_KEY_FILE_ENV, str(tmp_path / "missing.key"))
    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(models, "claude_complete", claude)
    models.reset_usage_limit()
    recap = tmp_path / "recap.json"
    recap.write_text(json.dumps(recap_to_dict(RECAP)), encoding="utf-8")
    assert main(["title", "--recap", str(recap), "--model", "ollama:any-model"]) == 1
    err = capsys.readouterr().err
    assert "title failed:" in err and "the model did not answer" in err
    assert not (tmp_path / "title.json").exists()
    models.reset_usage_limit()


def test_article_write_reports_a_model_that_did_not_answer(tmp_path, monkeypatch, capsys) -> None:
    def chat(prompt, **_options):
        raise llm.ModelTimeout("the model did not answer")

    def claude(model, **_options):
        def complete(_prompt):
            raise llm.ModelTimeout("the model did not answer")

        return complete

    monkeypatch.setenv(models.COMMANDCODE_KEY_FILE_ENV, str(tmp_path / "missing.key"))
    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(models, "claude_complete", claude)
    models.reset_usage_limit()
    recap = tmp_path / "recap.json"
    recap.write_text(json.dumps(recap_to_dict(RECAP)), encoding="utf-8")
    argv = ["write", "--recap", str(recap), "--out", str(tmp_path / "article")]
    assert main([*argv, "--model", "ollama:any-model"]) == 1
    err = capsys.readouterr().err
    assert "write failed:" in err and "the model did not answer" in err
    models.reset_usage_limit()
