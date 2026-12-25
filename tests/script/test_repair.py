from test_checker import RECAP, VOTE_IDS, VOTE_RECAP, good_script

from civiccast_brief.script.checker import check_script, drop_unsupported
from civiccast_brief.script.recap import Claim, Recap
from civiccast_brief.script.writer import ScriptLine


def test_drops_a_line_with_a_new_name_and_then_passes():
    lines = good_script()
    lines.insert(4, ScriptLine("S2", "The Thompson farmhouse vote failed.", ("c02",)))
    assert not check_script(RECAP, lines).passed

    repaired, dropped = drop_unsupported(RECAP, lines)

    assert [d.text for d in dropped] == ["The Thompson farmhouse vote failed."]
    assert check_script(RECAP, repaired).passed
    assert repaired == good_script()


def test_drops_new_number_and_uncited_fact_lines():
    lines = good_script()
    lines.insert(4, ScriptLine("S1", "A member moved to amend condition three.", ("c02",)))
    lines.insert(5, ScriptLine("S2", "That's the meeting."))
    repaired, dropped = drop_unsupported(RECAP, lines)
    assert len(dropped) == 2
    assert check_script(RECAP, repaired).passed


def test_drops_a_chapter_left_empty():
    lines = good_script()
    # A chapter whose only speech line gets dropped must go too.
    # Inserted before the existing chapter, so after the drop two chapters sit together.
    lines.insert(2, ScriptLine("CHAPTER", "Ordinance twenty twenty-six dash sixty-nine", ("c02",)))
    lines.insert(3, ScriptLine("S1", "The Thompson farmhouse vote failed.", ("c02",)))
    repaired, _ = drop_unsupported(RECAP, lines)
    chapters = [line for line in repaired if line.is_chapter]
    assert len(chapters) == 1


def test_never_drops_intro_or_outro():
    lines = good_script()
    lines[0] = ScriptLine("S1", "CivicCast Brief, Longmont, with the Thompson news.", ("c01",))
    lines[-1] = ScriptLine("S2", "That's all.")
    repaired, dropped = drop_unsupported(RECAP, lines)
    assert repaired[0] == lines[0]
    assert repaired[-1] == lines[-1]
    assert dropped == []
    assert not check_script(RECAP, repaired).passed  # left for the writer or a human


def test_drops_the_question_and_reactions_a_drop_leaves_behind():
    lines = good_script()
    lines[3:3] = [
        ScriptLine("CHAPTER", "Bonds", ("c02",)),
        ScriptLine("S1", "Right."),
        ScriptLine("S2", "What did the speaker say about the bonds?"),
        ScriptLine("S2", "The Thompson bonds failed.", ("c02",)),
        ScriptLine("CHAPTER", "Ordinance again", ("c02",)),
    ]
    repaired, dropped = drop_unsupported(RECAP, lines)
    # "The Thompson bonds failed." is the real error (an unnamed person). "Bonds" is a chapter
    # heading, so it is not a name error; it is dropped in the orphan pass below, once its only
    # cited speech line is gone (the question and the second empty chapter go with it).
    assert [d.text for d in dropped] == [
        "The Thompson bonds failed.",
        "Bonds",
        "What did the speaker say about the bonds?",
        "Ordinance again",
    ]
    assert check_script(RECAP, repaired).passed


def test_keeps_a_question_that_its_next_line_answers():
    lines = good_script()
    lines.insert(2, ScriptLine("S1", "What happened with the ordinance?"))
    repaired, dropped = drop_unsupported(RECAP, lines)
    assert dropped == [] and repaired == lines


def test_keeps_the_question_that_hands_over_to_the_outro():
    lines = good_script()
    lines.insert(4, ScriptLine("S1", "Alex, where can people watch it?"))
    repaired, dropped = drop_unsupported(RECAP, lines)
    assert dropped == [] and repaired == lines


def test_a_partial_vote_is_reduced_to_the_count_instead_of_ending_the_script():
    """A partial-vote error must not cost a meeting its script. The repair path reduces the
    sentence to the cited tally, drops the partial names, invents none, and passes."""
    lines = [
        ScriptLine("S1", "CivicCast Brief, Boulder."),
        ScriptLine(
            "S2",
            "Schuchard, Speer, Benjamin and Brockett voted yes. Adams and Kaplan voted no.",
            VOTE_IDS,
        ),
        ScriptLine("S2", "Watch the meeting video on the city's YouTube channel.", ("c11",)),
    ]
    before = check_script(VOTE_RECAP, lines)
    assert [i.code for i in before.errors] == ["partial_vote", "partial_vote"]

    repaired, dropped = drop_unsupported(VOTE_RECAP, lines)

    assert dropped == []
    assert repaired[1].text == "The vote was five to three."
    assert check_script(VOTE_RECAP, repaired).passed


def test_a_wrong_chapter_title_becomes_the_topic_of_a_claim_in_its_chapter():
    # Dropping the mark would put the chapter's lines under the title of the one before it.
    lines = good_script()
    lines[1] = ScriptLine("CHAPTER", "Thompson farmhouse", ("c02",))
    repaired, dropped = drop_unsupported(RECAP, lines)
    assert dropped == [lines[1]]
    assert repaired[1] == ScriptLine("CHAPTER", "Ordinance 2026-69", ("c02",))
    assert repaired[2:] == lines[2:]
    assert check_script(RECAP, repaired).passed


def test_drops_a_line_that_turns_the_vote_round():
    lines = good_script()
    lines.insert(3, ScriptLine("S1", "The vote was one to six.", ("c02",)))
    repaired, dropped = drop_unsupported(RECAP, lines)
    assert dropped == [lines[3]]
    assert repaired == good_script()


def _two_topics(first: str, second: str, line: str):
    recap = Recap(
        "Longmont",
        "City Council",
        "October 20, 2026",
        "abc",
        (
            Claim("c1", first, "The council heard a plan.", "0:01:00", ""),
            Claim("c2", second, "Water rates were discussed.", "0:02:00", ""),
        ),
    )
    lines = [
        ScriptLine("S1", "CivicCast Brief, Longmont, October twentieth, twenty twenty-six."),
        ScriptLine("CHAPTER", "Quorbex plan", ("c1",)),
        ScriptLine("S1", line, ("c1",)),
        ScriptLine("S2", "Water rates were discussed.", ("c2",)),
        ScriptLine("S2", "Watch the meeting video on the city's YouTube channel."),
    ]
    return recap, lines


def test_a_title_from_a_topic_with_an_apostrophe_name_ends_the_repair():
    # This ran for ever: "O'Brien" was read as "Brien", and the two topics took turns.
    recap, lines = _two_topics("O'Brien plan", "O'Hara rates", "The council heard a plan.")
    repaired, _ = drop_unsupported(recap, lines)
    assert repaired[1].text == "O'Brien plan"
    assert len(repaired) == len(lines)


def test_a_replacement_title_that_fails_too_is_not_used(monkeypatch):
    from civiccast_brief.script import checker

    def refuse(number, title, claims, recap, issues, roster):
        issues.append(checker.Issue(number, "error", "name", "never good enough"))

    monkeypatch.setattr(checker, "_check_title", refuse)
    recap, lines = _two_topics("A plan", "Rates", "The council heard a plan.")
    repaired, dropped = drop_unsupported(recap, lines)
    assert dropped == [lines[1]]
    assert not any(line.is_chapter for line in repaired)


def test_a_replacement_title_comes_from_the_lines_that_stay():
    recap, lines = _two_topics("Mayor resignation", "Water rates", "Forty people heard a plan.")
    repaired, dropped = drop_unsupported(recap, lines)
    assert lines[2] in dropped
    assert repaired[1] == ScriptLine("CHAPTER", "Water rates", ("c2",))
