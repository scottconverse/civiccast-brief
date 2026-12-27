"""A script written from the finished story: the story's facts, its length, and no filler."""

import json
from dataclasses import replace

import pytest

from civiccast_brief.article import ground
from civiccast_brief.article.writer import article_from_dict
from civiccast_brief.episode import build
from civiccast_brief.review.desk import stage_item
from civiccast_brief.review.store import ReviewStore
from civiccast_brief.script import cli
from civiccast_brief.script.checker import LEAD_TITLE, check_script, drop_unsupported
from civiccast_brief.script.recap import Claim, Recap, recap_to_dict, save_recap
from civiccast_brief.script.story import StoryError, load_story, story_recap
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
    "S2", "The board may take up student screen time on January twelfth, months early.", ("p01-1",)
)
SLOW = ScriptLine("S1", "Board member Dana Ortiz said, let's slow down.", ("p02-1",))
ASK = ScriptLine("S2", "What would a survey cost?")
COST = ScriptLine("S1", "Forty thousand dollars.", ("p02-2",))
RIGHT = ScriptLine("S2", "That's a lot.")
ROUTES = ScriptLine(CHAPTER, "Bus routes", ("p03-1",))
BUSES = ScriptLine("S1", "The board approved two new bus routes, six to one.", ("p03-1",))
OUTRO = ScriptLine("S2", "Watch the full meeting on the city's YouTube channel.")
LEAD = ScriptLine(CHAPTER, "Screen time", ("p01-1",))
TOP = ScriptLine(CHAPTER, LEAD_TITLE, ("headline",))
GOOD = [INTRO, LEAD, NEWS, SLOW, ASK, COST, RIGHT, ROUTES, BUSES, OUTRO]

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
    return [INTRO, TOP, NEWS, *extra, SLOW, OUTRO]


def test_the_storys_parts_are_the_only_claims_in_its_order_with_their_times():
    assert [c.id for c in RECAP.claims] == [
        *("headline", "dek", "p01-1", "p01-2", "p02-1", "p02-2", "p03-1")
    ]
    assert RECAP.claims[2].timestamp == RECAP.claims[3].timestamp == "0:10:00, 0:12:00"
    assert "January 12 work session" in RECAP.claims[2].text
    assert (RECAP.claims[6].topic, RECAP.story_words) == ("Bus routes", 61)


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
    for ids in ((), ("p01-2",)):
        lines = _with(ScriptLine("S1", text, ids))
        assert {line for line, _ in _codes(lines)} == {4}, ids
        kept, dropped = drop_unsupported(RECAP, lines)
        assert kept == _with()
        assert [line.text for line in dropped] == [text]


CITED_JUNK = [
    ("Let's pause there before the board's next item.", "p01-1"),
    ("Good question about the survey, Pat.", "p02-2"),
    ("Our notes on the bus routes are ready.", "p03-1"),
    ("The next line is about the bus routes.", "p03-1"),
    ("Thanks, that was a great point about screen time.", "p01-1"),
    ("We'll keep this simple for the board.", "p01-1"),
]


@pytest.mark.parametrize("text, cited", CITED_JUNK)
def test_filler_with_a_word_of_the_story_and_its_id_fails(text, cited):
    assert _codes(_with(ScriptLine("S1", text, (cited,)))) == {(4, "show_talk")}


def _story(*paragraphs, heading=None):
    parts = [{"text": text, "cites": []} for text in paragraphs]
    data = {"headline": "News", "sections": [{"heading": heading, "paragraphs": parts}]}
    return story_recap(MEETING, article_from_dict(data))


def test_a_word_of_the_show_that_the_story_has_is_news():
    recap = _story("The board paused the new bus line until its budget is ready.")
    line = ScriptLine(
        "S1", "The pause on the bus line lasts until the budget is ready.", ("p01-1",)
    )
    assert _codes([INTRO, TOP, line, OUTRO], recap) == set()


@pytest.mark.parametrize(
    "text", ["It passed.", "It carried.", "Only one member voted no.", "Nearly everyone voted yes."]
)
def test_a_short_outcome_passes(text):
    assert _codes([INTRO, TOP, NEWS, BUSES, ScriptLine("S2", text, ("p03-1",)), OUTRO]) == set()


def test_an_answer_passes_whatever_its_words():
    ask = ScriptLine("S1", "Did the new routes get through?")
    answer = ScriptLine("S2", "Yes, they did.", ("p03-1",))
    assert _codes([INTRO, TOP, NEWS, ask, answer, OUTRO]) == set()


@pytest.mark.parametrize(
    "text", ["Which lines change?", "Is the money ready?", "What does this mean for your child?"]
)
def test_a_real_question_passes(text):
    assert _codes([INTRO, TOP, NEWS, ScriptLine("S2", text), BUSES, OUTRO]) == set()


@pytest.mark.parametrize(
    "ask, answer",
    [
        (ASK, ScriptLine("S1", "Ninety thousand dollars.", ("p02-2",))),
        (ScriptLine("S2", "What would you pay for a survey?"), COST),
    ],
)
def test_a_question_and_its_answer_go_together(ask, answer):
    kept, dropped = drop_unsupported(RECAP, [INTRO, TOP, NEWS, ask, answer, BUSES, OUTRO])
    assert (kept, dropped) == ([INTRO, TOP, NEWS, BUSES, OUTRO], [ask, answer])


def test_a_question_too_many_takes_its_answer_with_it():
    when = ScriptLine("S2", "When could that be?")
    answer = ScriptLine("S1", "On January twelfth.", ("p01-1",))
    kept, dropped = drop_unsupported(RECAP, [INTRO, TOP, when, answer, ASK, COST, NEWS, OUTRO])
    assert (kept, dropped) == ([INTRO, TOP, when, answer, NEWS, OUTRO], [ASK, COST])


def test_someones_opinion_keeps_its_speaker():
    recap = _story("A commenter on Zoom said they hoped new members would vote their conscience.")
    bare = ScriptLine("S1", "New members should vote their conscience.", ("p01-1",))
    assert _codes([INTRO, TOP, bare, OUTRO], recap) == {(3, "attribution")}
    told = ScriptLine("S2", "A Zoom commenter had a wish for the new members.", ("p01-1",))
    says = ScriptLine("S2", "A Zoom commenter spoke of hope, in their words.", ("p01-1",))
    who = ScriptLine("S2", "What did one commenter ask for?")
    assert _codes([INTRO, TOP, told, bare, OUTRO], recap) != set()
    # Named only afterwards, the speaker comes too late.
    assert _codes([INTRO, TOP, bare, says, OUTRO], recap) == {(3, "attribution")}
    for beside in (says, who):
        assert _codes([INTRO, TOP, beside, bare, OUTRO], recap) == set()


def test_a_fact_from_the_next_sentence_needs_its_own_id():
    recap = _story("Kelly Watt serves to 2030. Debra Bowes serves to 2028.")
    swapped = ScriptLine("S1", "Kelly Watt serves to twenty twenty-eight.", ("p01-1",))
    assert _codes([INTRO, TOP, swapped, OUTRO], recap) == {(3, "number")}


def test_a_sentence_is_not_cut_at_a_short_word_and_is_after_a_quote():
    recap = _story(
        "Gov. Jared Polis met Dr. Lee at 124 E. Coal Creek Drive at 7 p.m. Nov. 3 in the U.S. "
        'Post Office. He asked them to "vote their conscience." The board agreed.'
    )
    assert [claim.text.split()[0] for claim in recap.claims[1:]] == ["Gov.", "He", "The"]


@pytest.mark.parametrize("heading", ["Also at the meeting", None])
def test_replaced_titles_are_not_the_same_twice(heading):
    recap = _story("Crews planted trees.", "The pool closes.", heading=heading)
    trees = ScriptLine("S1", "Crews planted trees.", ("p01-1",))
    pool = ScriptLine("S2", "The pool closes.", ("p02-1",))
    marks = [ScriptLine(CHAPTER, "Quorbex drive"), ScriptLine(CHAPTER, "Zorvane talk")]
    kept, _dropped = drop_unsupported(recap, [INTRO, marks[0], trees, marks[1], pool, OUTRO])
    titles = [line.text for line in kept if line.is_chapter]
    assert titles == [LEAD_TITLE, "Also at the meeting"]
    assert _codes(kept, recap) == set()


@pytest.mark.parametrize(
    "opening",
    [
        [NEWS],  # the lead would play under "Bus routes", which the audio puts at 0:00
        [NEWS, ScriptLine(CHAPTER, "Screen time", ("p02-1",))],
        [ScriptLine(CHAPTER, "Bus routes", ("p03-1",)), NEWS],
    ],
)
def test_the_lead_news_has_its_own_first_chapter(opening):
    lines = [INTRO, *opening, SLOW, ROUTES, BUSES, OUTRO]
    assert _codes(lines) == {(2, "lead_chapter")}
    kept, _dropped = drop_unsupported(RECAP, lines)
    assert kept[:3] == [INTRO, TOP, NEWS]
    assert _codes(kept) == set()
    recap = Recap("Superior", "Board of Education", "December 15, 2026", "v", RECAP.claims)
    assert _codes(lines, recap) == set()  # a script from a recap is as before


def test_a_script_that_opens_with_another_subject_is_refused():
    lines = [INTRO, ROUTES, BUSES, LEAD, NEWS, SLOW, OUTRO]
    assert _codes(lines) == {(2, "lead_chapter")}
    kept, _dropped = drop_unsupported(RECAP, lines)
    assert (2, "lead_chapter") in _codes(kept)  # no cut can put the lead first


def test_filler_joined_to_news_fails():
    joined = ScriptLine("S1", f"{SLOW.text} Then the next chapter.", ("p02-1",))
    assert (4, "show_talk") in _codes([INTRO, TOP, NEWS, joined, OUTRO])


def test_a_recaps_script_is_checked_as_before():
    recap = Recap("Superior", "Board of Education", "December 15, 2026", "v", RECAP.claims)
    assert _codes(_with(ScriptLine("S1", "So am I."), ScriptLine("S2", "I hear you.")), recap) == (
        set()
    )


def test_only_a_very_few_reactions_may_stay():
    lines = [INTRO, TOP, NEWS, RIGHT, SLOW, RIGHT, COST, RIGHT, BUSES, OUTRO]
    assert _codes(lines) == {(8, "padding")}
    kept, _dropped = drop_unsupported(RECAP, lines)
    assert _codes(kept) == set()


def test_a_question_needs_an_answer_and_news_around_it():
    assert _codes([INTRO, TOP, NEWS, ASK, RIGHT, SLOW, OUTRO]) == {(4, "padding")}
    many = [INTRO, TOP, NEWS, ASK, COST, ScriptLine("S2", "Who asked?"), SLOW, OUTRO]
    assert _codes(many) == {(6, "padding")}


def test_the_repair_goes_on_until_no_filler_is_left():
    """A cut line of news can leave more questions than the rest allows."""
    wrong = ScriptLine("S1", "Quorbex approved nine routes.", ("p03-1",))
    who = ScriptLine("S2", "Who asked?")
    lines = [INTRO, TOP, NEWS, BUSES, wrong, wrong, ASK, COST, who, SLOW, OUTRO]
    assert _codes(lines) == {(5, "name"), (5, "number"), (6, "name"), (6, "number")}
    kept, dropped = drop_unsupported(RECAP, lines)
    assert dropped == [wrong, wrong, who]
    assert _codes(kept) == set()


def test_a_script_longer_than_the_story_is_told():
    report = check_script(RECAP, [INTRO, TOP, *[NEWS, BUSES] * 4, OUTRO])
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
    (tmp_path / "item.json").write_text('{"status": "published"}', "utf-8")
    return tmp_path


def _story_on(db, passed=True):
    return stage_item(
        *(db,), kind="article", meeting_id="v", title="t", meeting_date=MEETING.meeting_date,
        body=MEETING.body, checks_passed=passed, checks_note="", article=STORY,
    )  # fmt: skip


def _run(folder, command, *argv):
    story = ["--recap", str(folder / "recap.json"), "--story", str(folder / "article.json")]
    return cli.main([command, *story, *argv])


def test_write_check_repair_and_stage_take_the_story(folder, monkeypatch, capsys):
    answer = [*GOOD[:3], ScriptLine("S1", "The pacing stays clean."), *GOOD[3:]]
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

    def staged(_db, **item):
        seen.append(item["checks_passed"])
        return type("Item", (), {"id": 1, "status": "published"})

    db = folder / "desk.db"
    _story_on(db)
    monkeypatch.setattr(build, "stage_item", staged)
    for story in (None, folder / "article.json"):
        build.stage(db, folder, folder / "script.json", story=story)
    assert seen == [False, True]


def test_a_desk_that_is_not_there_is_an_error(folder, capsys):
    db = folder / "typo.db"
    with pytest.raises(StoryError, match=r"typo\.db does not exist"):
        load_story(MEETING, folder / "article.json", db)
    save_script(GOOD, folder / "script.txt", folder / "script.json")
    check = ["--script", str(folder / "script.json"), "--db", str(db)]
    assert _run(folder, "check", *check) == 1
    assert "typo.db" in capsys.readouterr().err
    assert not db.exists()


def test_a_story_that_did_not_pass_is_refused(folder):
    story, item = folder / "article.json", folder / "item.json"
    item.write_text('{"status": "held"}', "utf-8")
    with pytest.raises(StoryError, match="held"):
        load_story(MEETING, story)
    item.unlink()
    with pytest.raises(StoryError, match="nothing beside it"):
        load_story(MEETING, story)
    article = article_from_dict(STORY)
    lines = [
        ground.Line("x", s, ground.SUPPORTED, "p", context=c) for s, c in ground._printed(article)
    ]
    ground.StoryCheck(tuple(lines)).save(folder / ground.CHECK_NAME)
    assert load_story(MEETING, story).story_words
    lines[-1] = replace(lines[-1], verdict="wrong", problem="no such vote")
    ground.StoryCheck(tuple(lines)).save(folder / ground.CHECK_NAME)
    with pytest.raises(StoryError, match="no such vote"):
        load_story(MEETING, story)


@pytest.mark.parametrize("passed", [True, False])
def test_the_desk_has_the_last_word_on_a_story(folder, passed):
    db = folder / "desk.db"
    item = _story_on(db, passed)
    if passed:
        assert load_story(MEETING, folder / "article.json", db).story_words
        with ReviewStore(db) as store:
            store.kill(item.id)
    with pytest.raises(StoryError):
        load_story(MEETING, folder / "article.json", db)


def test_the_script_follows_the_story_as_it_is_on_the_desk_now(folder):
    db = folder / "desk.db"
    item = _story_on(db)
    save_script(GOOD, folder / "script.txt", folder / "script.json")
    check = ["--script", str(folder / "script.json"), "--db", str(db)]
    assert _run(folder, "check", *check) == 0
    sections = json.loads(json.dumps(STORY["sections"]).replace("6 to 1", "4 to 3"))
    with ReviewStore(db) as store:
        store.update_content(item.id, article=STORY | {"sections": sections}, republish=True)
    recap = load_story(MEETING, folder / "article.json", db)
    assert recap.claims[-1].text == "The board approved two new bus routes, 4 to 3."
    assert _run(folder, "check", *check) == 1  # the script still says six to one

    # A redraft's claims are saved with it: "s03" is another moment than in the run.
    evidence = replace(MEETING, claims=(replace(MEETING.claims[2], timestamp="0:55:00"),))
    with ReviewStore(db) as store:
        redraft = STORY | {"headline": "Redrafted", "sections": sections[1:]}
        saved = {"recap": recap_to_dict(evidence), "check": {}}
        store.update_content(item.id, article=redraft, evidence=saved, republish=True)
    recap = load_story(MEETING, folder / "article.json", db)
    assert (recap.claims[0].text, recap.claims[-1].timestamp) == ("Redrafted", "0:55:00")
