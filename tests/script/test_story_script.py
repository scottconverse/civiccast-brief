"""A script written from the finished story: the story's facts, its length, and no filler."""

import json

import pytest

from civiccast_brief.article.writer import article_from_dict
from civiccast_brief.episode import build
from civiccast_brief.script import cli
from civiccast_brief.script.checker import check_script, drop_unsupported
from civiccast_brief.script.recap import Claim, Recap, save_recap
from civiccast_brief.script.story import StoryError, story_recap
from civiccast_brief.script.writer import (
    CHAPTER,
    ROUNDUP_ID,
    ScriptLine,
    build_prompt,
    load_script,
    save_script,
    script_to_dict,
)

pytestmark = pytest.mark.usefixtures("agreeing_reader")

STORY = {
    "headline": "Board may take up screen time Jan. 12",
    "dek": "The superintendent proposed the early talk.",
    "sections": [
        {
            "heading": None,
            "paragraphs": [
                {
                    "text": "The Board of Education may take up student screen time at a Jan. 12 "
                    "work session, three months early. Classroom screen use is left to teachers "
                    "now, the superintendent said.",
                    "cites": ["s01", "s02"],
                },
                {
                    "text": 'Board member Dana Ortiz said "let\'s slow down" and asked for a survey '
                    "of parents first. The survey would cost $40,000.",
                    "cites": ["s02"],
                },
            ],
        },
        {
            "heading": "Bus routes",
            "paragraphs": [
                {"text": "The board approved two new bus routes, 6 to 1.", "cites": ["s03"]}
            ],
        },
    ],
}
MEETING = Recap(
    city="Superior",
    body="Board of Education",
    meeting_date="December 15, 2026",
    video_id="v",
    claims=(
        Claim("s01", "a", "Loose remark one.", "0:10:00", "x"),
        Claim("s02", "b", "A speaker said they wanted to delink those things.", "0:12:00", "x"),
        Claim("s03", "c", "Loose remark three.", "0:40:00", "x"),
    ),
)
RECAP = story_recap(MEETING, article_from_dict(STORY))

INTRO = ScriptLine(
    "S1",
    "Welcome to CivicCast Brief. I'm Pat. Today we're covering the Superior Board of Education "
    "meeting of December fifteenth, twenty twenty-six.",
)
NEWS = ScriptLine(
    "S2", "The board may take up student screen time on January twelfth, months early.", ("p01",)
)
SLOW = ScriptLine("S1", "Board member Dana Ortiz said, let's slow down.", ("p02",))
ASK = ScriptLine("S2", "What would a survey cost?")
COST = ScriptLine("S1", "Forty thousand dollars.", ("p02",))
RIGHT = ScriptLine("S2", "That's a lot.")
ROUTES = ScriptLine(CHAPTER, "Bus routes", ("p03",))
BUSES = ScriptLine("S1", "The board approved two new bus routes, six to one.", ("p03",))
OUTRO = ScriptLine("S2", "Watch the full meeting on the city's YouTube channel.")
GOOD = [INTRO, NEWS, SLOW, ASK, COST, RIGHT, ROUTES, BUSES, OUTRO]

JUNK = [
    "I'm glad we're doing this.",
    "So am I.",
    "I hear you.",
    "I'll keep it simple.",
    "A short pause, then the next chapter.",
    "The pacing stays clean.",
    "Do you want the last pause to be shorter so it does not feel like a new chapter?",
    "Are the notes ready?",
    "Is this line too long?",
]


def _codes(lines, recap=RECAP):
    return {(issue.line, issue.code) for issue in check_script(recap, lines).errors}


def _with(*extra):
    return [INTRO, NEWS, *extra, SLOW, OUTRO]


def test_the_storys_parts_are_the_only_claims_in_its_order_with_their_times():
    assert [c.id for c in RECAP.claims] == ["headline", "dek", "p01", "p02", "p03"]
    assert RECAP.claims[2].timestamp == "0:10:00, 0:12:00"
    assert "January 12 work session" in RECAP.claims[2].text
    assert (RECAP.claims[4].topic, RECAP.story_words) == ("Bus routes", 61)


def test_the_prompt_holds_the_story_and_its_length_and_no_loose_claim():
    prompt = build_prompt(RECAP)
    assert "let's slow down" in prompt and "delink" not in prompt
    assert "up to about 50 and never over 61" in prompt
    assert "850 to 1000" not in prompt and "850 to 1000" in build_prompt(MEETING)
    assert not any(mark in prompt for mark in ("{length}", "{chapters}", "{reactions}", '"c0'))


def test_a_good_script_passes():
    assert check_script(RECAP, GOOD).issues == []


@pytest.mark.parametrize("text", JUNK)
def test_talk_about_the_hosts_or_the_script_fails_and_is_cut(text):
    # Also with a story part's id on it, which the uncited rule cannot see.
    for ids in ((), ("p01",)):
        lines = _with(ScriptLine("S1", text, ids))
        assert {line for line, _ in _codes(lines)} == {3}, ids
        kept, dropped = drop_unsupported(RECAP, lines)
        assert kept == _with()
        assert [line.text for line in dropped] == [text]


def test_filler_joined_to_news_fails():
    joined = ScriptLine("S1", f"{SLOW.text} Then the next chapter.", ("p02",))
    assert (3, "show_talk") in _codes([INTRO, NEWS, joined, OUTRO])


def test_a_recaps_script_is_checked_as_before():
    recap = Recap("Superior", "Board of Education", "December 15, 2026", "v", RECAP.claims)
    assert _codes(_with(ScriptLine("S1", "So am I."), ScriptLine("S2", "I hear you.")), recap) == (
        set()
    )


def test_only_a_very_few_reactions_may_stay():
    lines = [INTRO, NEWS, RIGHT, SLOW, RIGHT, COST, RIGHT, BUSES, OUTRO]
    assert _codes(lines) == {(7, "padding")}
    kept, _dropped = drop_unsupported(RECAP, lines)
    assert _codes(kept) == set()


def test_a_question_needs_an_answer_and_news_around_it():
    assert _codes([INTRO, NEWS, ASK, RIGHT, SLOW, OUTRO]) == {(3, "padding")}
    many = [INTRO, NEWS, ASK, COST, ScriptLine("S2", "Who asked?"), SLOW, OUTRO]
    assert _codes(many) == {(5, "padding")}


def test_the_repair_goes_on_until_no_filler_is_left():
    """A cut line of news can leave more questions than the rest allows."""
    wrong = ScriptLine("S1", "Quorbex approved nine routes.", ("p03",))
    who = ScriptLine("S2", "Who asked?")
    lines = [INTRO, NEWS, BUSES, wrong, wrong, ASK, COST, who, SLOW, OUTRO]
    assert _codes(lines) == {(4, "name"), (4, "number"), (5, "name"), (5, "number")}
    kept, dropped = drop_unsupported(RECAP, lines)
    assert dropped == [wrong, wrong, who]
    assert _codes(kept) == set()


def test_a_script_longer_than_the_story_is_told():
    report = check_script(RECAP, [INTRO, *[NEWS, BUSES] * 4, OUTRO])
    assert "too_long" in {issue.code for issue in report.issues}


@pytest.mark.parametrize("recap", [MEETING, Recap("a", "b", "c", ROUNDUP_ID, ())])
def test_no_story_means_no_script(recap):
    article = article_from_dict(
        STORY | ({"sections": [{"paragraphs": []}]} if recap.claims else {})
    )
    with pytest.raises(StoryError):
        story_recap(recap, article)


@pytest.fixture
def folder(tmp_path):
    save_recap(MEETING, tmp_path / "recap.json")
    (tmp_path / "article.json").write_text(json.dumps(STORY), "utf-8")
    return tmp_path


def _run(folder, command, *argv):
    story = ["--recap", str(folder / "recap.json"), "--story", str(folder / "article.json")]
    return cli.main([command, *story, *argv])


def test_write_check_repair_and_stage_take_the_story(folder, monkeypatch, capsys):
    answer = [*GOOD[:2], ScriptLine("S1", "The pacing stays clean."), *GOOD[2:]]
    prompts = []

    def writer(_args, _recap):
        def complete(prompt):
            prompts.append(prompt)
            return "\n".join(json.dumps(row) for row in script_to_dict(answer))

        return complete

    monkeypatch.setattr(cli, "_writer", writer)
    script, final = folder / "script.txt", folder / "script-final.txt"
    assert _run(folder, "write", "--out", str(script)) == 1
    assert "delink" not in prompts[0]
    assert _run(folder, "check", "--script", str(folder / "script.json")) == 1
    assert "show_talk" in capsys.readouterr().out
    saved = str(folder / "script.json")
    assert _run(folder, "repair", "--script", saved, "--out", str(final)) == 0
    assert load_script(final.with_suffix(".json")) == GOOD


def test_without_a_story_file_nothing_is_asked_or_written(folder, monkeypatch, capsys):
    (folder / "article.json").unlink()
    monkeypatch.setattr(cli, "_writer", lambda *_: pytest.fail("the model was asked"))
    assert _run(folder, "write", "--out", str(folder / "script.txt")) == 1
    assert "no finished story" in capsys.readouterr().err
    assert not (folder / "script.json").exists()


def test_the_desk_stage_checks_the_script_against_the_story(folder, monkeypatch):
    save_script(GOOD, folder / "script.txt", folder / "script.json")
    monkeypatch.setattr(build, "_meeting", lambda _dir: (MEETING, {"video_id": "v"}))
    monkeypatch.setattr(build, "voice_map", lambda _dir: {})
    seen = []

    def stage_item(_db, **item):
        seen.append(item["checks_passed"])
        return type("Item", (), {"id": 1, "status": "published"})

    monkeypatch.setattr(build, "stage_item", stage_item)
    for story in (None, folder / "article.json"):
        build.stage(folder / "desk.db", folder, folder / "script.json", story=story)
    assert seen == [False, True]
