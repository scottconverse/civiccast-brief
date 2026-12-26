from dataclasses import replace

import pytest

from civiccast_brief.meeting.roster import Member, Roster
from civiccast_brief.script.checker import (
    CheckReport,
    _named_voters,
    _partial_vote,
    check_script,
    model_check,
)
from civiccast_brief.script.recap import Claim, Recap
from civiccast_brief.script.writer import ScriptLine

RECAP = Recap(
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
            "Ordinance 2026-69",
            "Council approved Ordinance 2026-69 six to one.",
            "0:21:00",
            "Council approved Ordinance 2026-69 six to one",
        ),
        Claim(
            "c03",
            "Live stream",
            "The meeting video is on the city's YouTube channel.",
            "0:05:20",
            "viewed at the city's YouTube channel",
        ),
    ),
)


def good_script() -> list[ScriptLine]:
    return [
        ScriptLine(
            "S1", "CivicCast Brief, Longmont, October twentieth, twenty twenty-six.", ("c01",)
        ),
        ScriptLine("CHAPTER", "Ordinance twenty twenty-six dash sixty-nine", ("c02",)),
        ScriptLine(
            "S2",
            "Council approved Ordinance twenty twenty-six dash sixty-nine six to one.",
            ("c02",),
        ),
        ScriptLine("S1", "Right."),
        ScriptLine("S2", "Watch the meeting video on the city's YouTube channel.", ("c03",)),
    ]


def errors_by_code(lines):
    report = check_script(RECAP, lines)
    return {(i.line, i.code) for i in report.errors}


def test_good_script_passes_with_no_warnings():
    report = check_script(RECAP, good_script())
    assert report.passed
    assert report.issues == []
    assert report.speech_lines == 4
    assert report.chapter_lines == 1


def test_added_number_fails():
    lines = good_script()
    lines[2] = ScriptLine(
        "S2", "Council approved Ordinance twenty twenty-six dash sixty-nine seven to one.", ("c02",)
    )
    assert (3, "number") in errors_by_code(lines)


def test_uncited_factual_line_fails():
    lines = good_script()
    lines[3] = ScriptLine("S1", "The council spent two hundred thousand dollars on buses.")
    assert (4, "uncited") in errors_by_code(lines)


def test_invented_name_fails():
    lines = good_script()
    lines[2] = ScriptLine(
        "S2",
        "Council member Marcen approved Ordinance twenty twenty-six dash sixty-nine.",
        ("c02",),
    )
    report = check_script(RECAP, lines)
    assert any(i.code == "name" and "Marcen" in i.message for i in report.errors)


def test_old_disclaimer_line_is_dropped_before_checking():
    lines = good_script()
    lines.insert(
        1,
        ScriptLine(
            "S2",
            "This episode is AI-generated from the public meeting video; check the official record.",
        ),
    )
    report = check_script(RECAP, lines)
    assert report.passed, report.render()
    assert all("AI-generated" not in line.text for line in report.lines)


def test_old_host_names_still_pass_the_name_check():
    lines = good_script()
    lines[0] = ScriptLine("S1", "CivicCast Brief. I'm Maya, and this is Theo.")
    report = check_script(RECAP, lines)
    assert not [i for i in report.errors if i.code == "name"], report.render()


def test_digits_in_spoken_text_fail():
    lines = good_script()
    lines[2] = ScriptLine("S2", "Council approved Ordinance 2026-69 six to one.", ("c02",))
    assert (3, "digits") in errors_by_code(lines)


def test_a_chapter_title_may_use_digits_and_must_match_its_chapter():
    lines = good_script()
    lines[1] = ScriptLine("CHAPTER", "Ordinance 2026-69", ("c02",))
    assert check_script(RECAP, lines).passed
    # A heading needs no claim id of its own: the chapter's lines cite Ordinance 2026-69.
    lines[1] = ScriptLine("CHAPTER", "Review of Ordinance 2026-69")
    assert check_script(RECAP, lines).passed
    # It is printed on the public episode page, so a wrong number in it fails.
    lines[1] = ScriptLine("CHAPTER", "Ordinance 2026-70")
    assert (2, "number") in errors_by_code(lines)


def test_a_cited_project_and_chapter_item_code_keep_their_own_evidence():
    project = replace(
        RECAP.claims[1],
        topic="3B Marshall Fire Memorial Project schedule",
        text="They expected to be ready by December.",
    )
    recap = replace(RECAP, claims=(RECAP.claims[0], project, RECAP.claims[2]))
    lines = good_script()
    lines[1] = ScriptLine("CHAPTER", "Review of 3B", ("c02",))
    lines[2] = ScriptLine(
        "S2",
        "On the Marshall Fire Memorial Project, they expected to be ready by December.",
        ("c02",),
    )
    report = check_script(recap, lines)
    assert report.passed, report.render()

    # No claim names a Jon, in the heading; the spoken line's "Marshall" is a person, not the
    # project label.
    lines[1] = ScriptLine("CHAPTER", "Review of 3C: Jon Marshall", ("c02",))
    lines[2] = ScriptLine(
        "S2", "On the Marshall Fire Memorial Project, Marshall said they would be ready.", ("c02",)
    )
    report = check_script(recap, lines)
    assert {(i.line, i.code) for i in report.errors} == {(2, "name"), (3, "name")}
    assert any(i.line == 2 and "Jon" in i.message for i in report.errors)
    assert any(i.line == 3 and "Marshall" in i.message for i in report.errors)


def test_unknown_claim_id_fails():
    lines = good_script()
    lines[2] = ScriptLine(
        "S2", "Council approved Ordinance twenty twenty-six dash sixty-nine six to one.", ("c99",)
    )
    assert (3, "unknown_claim") in errors_by_code(lines)


def test_outro_must_point_to_youtube():
    lines = good_script()
    lines[-1] = ScriptLine("S2", "Thanks for listening.", ())
    assert any(code == "outro" for _line, code in errors_by_code(lines))


def test_reaction_and_question_pass_uncited():
    assert check_script(RECAP, good_script()).passed
    lines = good_script()
    lines[3] = ScriptLine("S1", "Did they vote on that?")
    assert check_script(RECAP, lines).passed


def test_model_check_adds_warnings_for_unsupported_lines():
    answers = iter(
        [
            '{"states_fact": true, "supported": true, "problem": ""}',
            '{"states_fact": true, "supported": false, "problem": "eleven"}',
            '{"states_fact": false, "supported": true, "problem": ""}',
            '{"states_fact": false, "supported": true, "problem": ""}',
            '{"states_fact": false, "supported": true, "problem": ""}',
        ]
    )
    report = model_check(check_script(RECAP, good_script()), RECAP, lambda _prompt: next(answers))
    assert report.passed  # model disagreement is a warning, not a failure
    assert any(i.code == "model" and i.message == "eleven" for i in report.issues)
    assert "1 disagreement" in report.render()


def test_model_unparsed_answer_is_reported_not_crashed():
    report = model_check(check_script(RECAP, good_script()), RECAP, lambda _prompt: "I cannot say.")
    assert report.model_verdicts is not None
    assert all(v.supported is None for v in report.model_verdicts)
    assert any(i.code == "model" for i in report.issues)


def test_number_words_at_a_sentence_start_are_not_names():
    from civiccast_brief.script.checker import _proper_nouns

    assert _proper_nouns("Five to two on that vote.") == []
    assert _proper_nouns("Eighty-five thirteen Saint Brain Road annexation.") == [
        "Saint",
        "Brain",
        "Road",
    ]


def test_intro_and_outro_may_use_the_recap_header_without_a_claim():
    lines = good_script()
    lines[0] = ScriptLine(
        "S1",
        "Welcome to CivicCast Brief. We're covering the Longmont City Council meeting on "
        "October twentieth, twenty twenty-six.",
    )
    lines[-1] = ScriptLine("S2", "That's our brief. Watch the meeting video on YouTube.")
    report = check_script(RECAP, lines)
    assert report.passed, report.render()


def test_tonight_at_a_sentence_start_is_not_a_name():
    lines = good_script()
    lines[0] = ScriptLine(
        "S1",
        "Welcome to CivicCast Brief. I'm Pat. Tonight we're covering the Longmont City Council "
        "meeting on October twentieth, twenty twenty-six.",
    )
    report = check_script(RECAP, lines)
    assert report.passed, report.render()


def test_an_unknown_name_at_a_sentence_start_still_fails():
    lines = good_script()
    lines[0] = ScriptLine(
        "S1",
        "Welcome to CivicCast Brief. I'm Pat. Zorbax we're covering the Longmont City Council "
        "meeting on October twentieth, twenty twenty-six.",
    )
    codes = errors_by_code(lines)
    assert (1, "name") in codes


def _opener_recap(city: str, claim_text: str) -> Recap:
    return Recap(
        city=city,
        body="City Council",
        meeting_date="October 20, 2026",
        video_id="rsagM9xn28Y",
        claims=(Claim("c01", "Item", claim_text, "0:00:00", claim_text),),
    )


def _name_errors(recap: Recap, text: str) -> list[str]:
    lines = [
        ScriptLine("S1", "Welcome to CivicCast Brief."),
        ScriptLine("S2", text, ("c01",)),
        ScriptLine("S1", "Right."),
    ]
    report = check_script(recap, lines)
    return [i.message for i in report.errors if i.code == "name"]


def test_four_more_sentence_openers_are_not_names():
    recap = _opener_recap("Longmont", "The group met on October twentieth.")
    for text in (
        "During the meeting, the group talked about the plan.",
        "Looking ahead, the group planned more work.",
        "Council members spoke about the plan.",
        "City staff said the plan would continue.",
    ):
        assert _name_errors(recap, text) == [], text


def test_an_at_a_sentence_start_is_not_a_name():
    recap = _opener_recap("Longmont", "The group met on October twentieth.")
    for text in (
        "An elected auditor reviewed the books.",
        "An elected auditor said the fund was short.",
    ):
        assert _name_errors(recap, text) == [], text


def test_an_unknown_name_after_a_new_opener_still_fails():
    recap = _opener_recap("Longmont", "The group met on October twentieth.")
    messages = _name_errors(recap, "The plan came from Quorbex during the meeting.")
    assert any("'Quorbex'" in message for message in messages)


def test_council_mid_sentence_is_still_a_name():
    recap = _opener_recap("Longmont", "The group met on October twentieth.")
    messages = _name_errors(recap, "Residents said Council approved it.")
    assert any("'Council'" in message for message in messages)


def test_english_lexicon_skips_ordinary_sentence_openers():
    recap = _opener_recap("Louisville", "The group met on Griffith Street.")
    for text in (
        "Still, one speaker recommended being careful.",
        "Termination came seventy-six days after they reported a commander.",
        "By last check, about five hundred thousand people in the world had changed.",
        "Public comment included praise for a speed bump on Griffith Street.",
    ):
        assert _name_errors(recap, text) == [], text


def test_english_lexicon_keeps_unknown_and_ambiguous_sentence_openers():
    recap = _opener_recap("Louisville", "The group met on Griffith Street.")
    assert _name_errors(recap, "Quorbex said the plan was late.") == [
        "name 'Quorbex' is not in the cited claim(s)"
    ]
    assert _name_errors(recap, "Price voted no.") == ["name 'Price' is not in the cited claim(s)"]
    # An all-caps acronym is a law or program, not a word capitalised by the sentence start.
    assert _name_errors(recap, "TABOR limits revenue.") == [
        "name 'TABOR' is not in the cited claim(s)"
    ]
    assert _name_errors(recap, "SNAP provides food assistance.") == [
        "name 'SNAP' is not in the cited claim(s)"
    ]


def test_english_lexicon_keeps_capitalised_words_mid_sentence():
    recap = _opener_recap("Louisville", "The group met on Griffith Street.")
    assert _name_errors(recap, "The vote, Still argued, split the room.") == [
        "name 'Still' is not in the cited claim(s)"
    ]


def test_english_lexicon_uses_base_word_for_possessive_and_hyphen_openers():
    from civiccast_brief.script.checker import _proper_nouns

    assert _proper_nouns("Public's comment was brief.") == []
    assert _proper_nouns("Public-facing comments were brief.") == []
    assert _proper_nouns("Price's comment was brief.") == ["Price's"]


def test_english_word_lists_load():
    from civiccast_brief.script.checker import _english_words

    ordinary, proper = _english_words()
    assert {"still", "termination", "public", "by"} <= ordinary
    assert "bush" in proper


def test_the_recap_city_is_never_an_invented_name():
    recap = _opener_recap("Golden", "The group presented.")
    messages = _name_errors(recap, "Then Hunger Free Golden presented.")
    named = {message.split("'")[1] for message in messages}
    assert named == {"Hunger", "Free"}


def test_another_city_in_a_line_is_still_a_name():
    recap = _opener_recap("Golden", "The plan came from the group.")
    messages = _name_errors(recap, "The plan came from Boulder.")
    assert any("'Boulder'" in message for message in messages)


def test_the_closing_line_openers_are_not_names():
    lines = good_script()
    lines[-1] = ScriptLine(
        "S2",
        "You can watch the meeting video on the city's YouTube channel. That's the CivicCast "
        "Brief, folks. We'll see you next time. Take care, everyone.",
        ("c03",),
    )
    report = check_script(RECAP, lines)
    assert report.passed, report.render()


def test_an_unknown_name_at_a_sentence_start_in_the_closing_line_still_fails():
    lines = good_script()
    lines[-1] = ScriptLine(
        "S2",
        "You can watch the meeting video on the city's YouTube channel. Zorbax see you next time.",
        ("c03",),
    )
    codes = errors_by_code(lines)
    assert (5, "name") in codes


def test_intro_may_not_add_facts_beyond_the_header():
    lines = good_script()
    lines[0] = ScriptLine(
        "S1", "Welcome to CivicCast Brief. Mayor Smith ran the Longmont meeting for three hours."
    )
    codes = errors_by_code(lines)
    assert (1, "name") in codes and (1, "number") in codes


def test_a_middle_line_still_needs_a_claim_for_header_facts():
    lines = good_script()
    lines[3] = ScriptLine("S1", "The Longmont City Council met on October twentieth.")
    assert (4, "uncited") in errors_by_code(lines)


def test_two_chapter_marks_together_fail_the_check():
    # The audio cannot place a chapter with no line in it, so a passing script must not hold one.
    lines = good_script()
    lines.insert(1, ScriptLine("CHAPTER", "October 20 meeting", ("c01",)))
    assert lines[2].is_chapter
    report = check_script(RECAP, lines)
    assert not report.passed
    assert [i.code for i in report.errors] == ["empty_chapter"]


# Boulder, Nov 19 2026: a supported script failed on "Ideas" and "Others" at a sentence start,
# on "eight fifty-nine p.m." for a claim's "8:59 p.m.", and on "Boulder's" in the outro.
CLOSE = Recap(
    city="Boulder",
    body="City Council",
    meeting_date="November 12, 2026",
    video_id="n8OxJlE_2xx",
    claims=(
        Claim("c1", "Ideas", "A speaker suggested getting legal advice.", "1:00:00", "legal"),
        Claim("c2", "Close", "A speaker closed the meeting at 8:59 p.m.", "2:00:00", "close"),
    ),
)


def _close_report(middle: list[ScriptLine], outro: str):
    return check_script(
        CLOSE,
        [
            ScriptLine("S1", "Welcome to CivicCast Brief, with the Boulder City Council."),
            *middle,
            ScriptLine("S2", outro),
        ],
    )


def test_plural_openers_clock_times_and_a_possessive_place_pass():
    report = _close_report(
        [
            ScriptLine("S1", "Ideas included legal advice.", ("c1",)),
            ScriptLine("S2", "Others agreed. The meeting closed at eight fifty-nine p.m.", ("c2",)),
        ],
        "That's the brief. Watch the full meeting video on the City of Boulder's YouTube channel.",
    )
    assert report.passed, report.render()


def test_a_wrong_clock_time_still_fails():
    report = _close_report(
        [ScriptLine("S2", "The meeting closed at nine fifty-nine p.m.", ("c2",))],
        "Watch the meeting video on YouTube.",
    )
    assert any(i.code == "number" for i in report.errors)


def test_a_possessive_invented_name_still_fails():
    report = _close_report(
        [ScriptLine("S1", "Smith's idea was legal advice.", ("c1",))],
        "Watch the meeting video on YouTube.",
    )
    assert any(i.code == "name" and "Smith" in i.message for i in report.errors)


def test_a_one_the_claim_says_may_be_spoken():
    phase = Recap(
        city="Boulder",
        body="City Council",
        meeting_date="November 12, 2026",
        video_id="n8OxJlE_2xx",
        claims=(
            Claim(
                "c1",
                "Arts",
                "A speaker said it is built in phase one of the project.",
                "1:00:00",
                "arts",
            ),
        ),
    )
    lines = [
        ScriptLine("S1", "Welcome to CivicCast Brief, with the Boulder City Council."),
        ScriptLine("S1", "It is built in phase one, a speaker said.", ("c1",)),
        ScriptLine("S2", "Watch the meeting video on YouTube."),
    ]
    assert check_script(phase, lines).passed
    lines[1] = ScriptLine("S1", "It is built in phase two, a speaker said.", ("c1",))
    assert any(i.code == "number" for i in check_script(phase, lines).errors)


VOTE_RECAP = Recap(
    city="Boulder",
    body="City Council",
    meeting_date="November 12, 2026",
    video_id="n8OxJlE_2ME",
    claims=(
        Claim("c01", "Meeting", "The Boulder City Council met November 12, 2026.", "0:00:00", "x"),
        Claim("c02", "Use review", "Schuchard voted yes.", "0:20:00", "Schuchard voted yes"),
        Claim("c03", "Use review", "Speer voted yes.", "0:20:00", "Speer voted yes"),
        Claim("c04", "Use review", "Benjamin voted yes.", "0:20:00", "Benjamin voted yes"),
        Claim("c05", "Use review", "Marquis voted yes.", "0:20:00", "Marquis voted yes"),
        Claim("c06", "Use review", "Brockett voted yes.", "0:20:00", "Brockett voted yes"),
        Claim("c07", "Use review", "Adams voted no.", "0:20:00", "Adams voted no"),
        Claim("c08", "Use review", "Kaplan voted no.", "0:20:00", "Kaplan voted no"),
        Claim("c09", "Use review", "Winer voted no.", "0:20:00", "Winer voted no"),
        Claim("c10", "Use review", "The motion passed five to three.", "0:20:00", "five to three"),
        Claim("c11", "Video", "The video is on the city's YouTube channel.", "0:00:00", "YouTube"),
    ),
)
VOTE_IDS = ("c02", "c03", "c04", "c05", "c06", "c07", "c08", "c09", "c10")


def _vote_errors(lines):
    report = check_script(VOTE_RECAP, lines)
    return {(i.line, i.code) for i in report.errors}


def _vote_script(text: str) -> list[ScriptLine]:
    return [
        ScriptLine(
            "S1", "CivicCast Brief, Boulder, November twelfth, twenty twenty-six.", ("c01",)
        ),
        ScriptLine("S2", text, VOTE_IDS),
        ScriptLine("S2", "Watch the meeting video on the city's YouTube channel.", ("c11",)),
    ]


def test_a_partial_list_of_voters_beside_the_count_fails():
    lines = _vote_script(
        "The motion passed five to three. Schuchard, Speer, Benjamin and Brockett voted yes. "
        "Adams and Kaplan voted no."
    )
    assert (2, "partial_vote") in _vote_errors(lines)


def test_the_count_alone_passes():
    lines = _vote_script("The motion passed five to three.")
    assert all(code != "partial_vote" for _line, code in _vote_errors(lines))


def test_naming_every_voter_on_each_side_passes():
    lines = _vote_script(
        "The motion passed five to three. Marquis, Schuchard, Speer, Benjamin and Brockett "
        "voted yes. Winer, Adams and Kaplan voted no."
    )
    assert all(code != "partial_vote" for _line, code in _vote_errors(lines))


def test_a_sentence_with_no_vote_word_is_not_a_partial_vote():
    """ "Adams and Kaplan raised no objection" says there was no opposition; it does not name
    two of the three no voters."""
    lines = _vote_script("Adams and Kaplan raised no objection.")
    assert all(code != "partial_vote" for _line, code in _vote_errors(lines))


def test_a_rate_range_is_not_read_as_a_vote_tally():
    """ "from 3 to 5 percent" is a number range, not a tally: a claim's numbers become a vote
    count only when the claim also says vote, voted, roll call or motion."""
    recap = Recap(
        city="Boulder",
        body="City Council",
        meeting_date="November 12, 2026",
        video_id="n8OxJlE_2ME",
        claims=(
            Claim("c01", "Fees", "The fee rose from 3 to 5 percent.", "0:10:00", "x"),
            Claim("c02", "Vote", "Adams voted yes.", "0:20:00", "Adams voted yes"),
            Claim("c03", "Vote", "Kaplan voted yes.", "0:20:00", "Kaplan voted yes"),
            Claim("c04", "Video", "The video is on the city's YouTube channel.", "0:00:00", "x"),
        ),
    )
    lines = [
        ScriptLine("S1", "CivicCast Brief, Boulder."),
        ScriptLine("S2", "Adams and Kaplan voted yes.", ("c01", "c02", "c03")),
        ScriptLine("S2", "Watch the meeting video on the city's YouTube channel.", ("c04",)),
    ]
    assert all(i.code != "partial_vote" for i in check_script(recap, lines).errors)


def test_two_different_tallies_leave_the_voters_untied_and_skip_the_check():
    recap = Recap(
        city="Boulder",
        body="City Council",
        meeting_date="November 12, 2026",
        video_id="n8OxJlE_2ME",
        claims=(
            Claim("c01", "Vote", "The motion passed five to three.", "0:20:00", "x"),
            Claim("c02", "Vote", "The other vote passed four to two.", "0:30:00", "x"),
            Claim("c03", "Vote", "Adams voted yes.", "0:20:00", "Adams voted yes"),
            Claim("c04", "Vote", "Kaplan voted yes.", "0:20:00", "Kaplan voted yes"),
            Claim("c05", "Video", "The video is on the city's YouTube channel.", "0:00:00", "x"),
        ),
    )
    lines = [
        ScriptLine("S1", "CivicCast Brief, Boulder."),
        ScriptLine("S2", "Adams voted yes.", ("c01", "c02", "c03")),
        ScriptLine("S2", "Watch the meeting video on the city's YouTube channel.", ("c05",)),
    ]
    assert all(i.code != "partial_vote" for i in check_script(recap, lines).errors)


def test_a_lowercase_body_is_not_a_voter():
    """Confirmed bug: IGNORECASE let "council" match a [A-Z] name, so a body counted as a
    voter and a named sentence looked partial."""
    voters = _named_voters(["The council voted yes on the plan.", "Adams voted yes."])
    assert voters == {"yes": {"Adams"}, "no": set()}


def test_a_capitalised_body_is_not_a_voter():
    voters = _named_voters(
        [
            "The Council voted yes.",
            "The Board voted no.",
            "Council voted yes",
            "Commission voted no",
        ]
    )
    assert voters == {"yes": set(), "no": set()}


def test_a_council_member_surname_still_counts_as_a_voter():
    voters = _named_voters(["Council Member Adams voted no."])
    assert voters == {"yes": set(), "no": {"Adams"}}


def test_a_body_beside_a_named_voter_is_not_a_partial_vote():
    assert _partial_vote("Adams voted yes.", ["The council voted yes.", "Adams voted yes."]) == []


CONSENT_RECAP = Recap(
    city="Boulder",
    body="City Council",
    meeting_date="November 12, 2026",
    video_id="n8OxJlE_2ME",
    claims=(
        Claim(
            "c01",
            "Consent agenda",
            "The consent agenda was approved unanimously, with yes votes from Aaron Brockett, "
            "Nicole Speer, Ryan Schuchard and Tara Winer.",
            "0:08:10",
            "yes votes from Aaron Brockett, Nicole Speer, Ryan Schuchard and Tara Winer",
        ),
        Claim("c02", "Video", "The video is on the city's YouTube channel.", "0:00:00", "YouTube"),
    ),
)


def _consent_script(text: str) -> list[ScriptLine]:
    return [
        ScriptLine(
            "S1", "CivicCast Brief, Boulder, November twelfth, twenty twenty-six.", ("c01",)
        ),
        ScriptLine("S2", text, ("c01",)),
        ScriptLine("S2", "Watch the meeting video on the city's YouTube channel.", ("c02",)),
    ]


def test_a_plural_civic_title_is_not_a_name_in_a_true_vote_line():
    """The title "Members" is not a fact the claim must print; the voters' names still are."""
    report = check_script(
        CONSENT_RECAP,
        _consent_script(
            "The consent agenda was also approved unanimously, with yes votes from Aaron "
            "Brockett and Council Members Nicole Speer, Ryan Schuchard and Tara Winer."
        ),
    )
    assert report.passed, report.render()


KAPLAN_RECAP = Recap(
    city="Boulder",
    body="City Council",
    meeting_date="November 12, 2026",
    video_id="n8OxJlE_2ME",
    claims=(
        Claim("c01", "Vote", "Rob Kaplan voted no.", "0:20:00", "Rob Kaplan voted no"),
        Claim("c02", "Video", "The video is on the city's YouTube channel.", "0:00:00", "YouTube"),
    ),
)


def test_a_singular_civic_title_gives_a_claim_an_office_to_meet():
    """A singular title gives a specific office, so the cited claim must print it.

    "Mayor Rob Kaplan voted no." is wrong when the claim says only "Rob Kaplan voted no."
    """
    report = check_script(
        KAPLAN_RECAP,
        [
            ScriptLine("S1", "CivicCast Brief, Boulder, November twelfth, twenty twenty-six."),
            ScriptLine("S2", "Mayor Rob Kaplan voted no.", ("c01",)),
            ScriptLine("S2", "Watch the meeting video on the city's YouTube channel.", ("c02",)),
        ],
    )
    assert any(i.code == "name" and "'Mayor'" in i.message for i in report.errors), report.render()


def test_an_invented_name_after_a_civic_title_still_fails():
    report = check_script(
        CONSENT_RECAP,
        _consent_script(
            "The consent agenda was approved with yes votes from Council Members Bob Quorbex."
        ),
    )
    assert any(i.code == "name" and "Quorbex" in i.message for i in report.errors)


def test_a_word_before_a_plural_title_is_still_a_name():
    """Only "Council" and "Board" join a plural title; any other word before one is checked.

    "Quorbex Trustees voted no." names an invented body, and nothing in the cited claim
    prints "Quorbex", so the check must fail on it.
    """
    recap = Recap(
        city="Boulder",
        body="City Council",
        meeting_date="November 12, 2026",
        video_id="n8OxJlE_2ME",
        claims=(
            Claim("c01", "Vote", "The Trustees voted no on the ordinance.", "0:20:00", "voted no"),
            Claim(
                "c02", "Video", "The video is on the city's YouTube channel.", "0:00:00", "YouTube"
            ),
        ),
    )
    report = check_script(
        recap,
        [
            ScriptLine("S1", "CivicCast Brief, Boulder, November twelfth, twenty twenty-six."),
            ScriptLine("S2", "Quorbex Trustees voted no.", ("c01",)),
            ScriptLine("S2", "Watch the meeting video on the city's YouTube channel.", ("c02",)),
        ],
    )
    assert any(i.code == "name" and "Quorbex" in i.message for i in report.errors), report.render()


# Superior, Nov 20 2026: a supported script failed on chapter titles ("Marshall Fire Memorial
# Project", "Review of 3B", "Public comment") for names and numbers, on ordinary sentence
# openers ("Staff", "Moving", "Lots", "Everyone", "He'd", "Item"), on a program label a cited
# topic supplies ("Green Business Breakfast"), and on "one" as a pronoun and a decimal said
# with a leading "point". Lafayette, Dec 1 2026: the same openers and "point eight seven".
CHAPTER_RECAP = Recap(
    city="Superior",
    body="Historical Commission",
    meeting_date="November 20, 2026",
    video_id="abcdefghijk",
    claims=(
        Claim(
            "c1", "Work plan", "A speaker said the work plan was set for December.", "0:00:00", ""
        ),
        Claim(
            "c2",
            "Green Business Breakfast attendance",
            "About 30 businesses signed up.",
            "0:01:00",
            "",
        ),
        Claim(
            "c3",
            "Tax",
            "The rate was 3.87 percent, with 0.87 dedicated and 0.3 shared back.",
            "0:02:00",
            "",
        ),
        Claim("c4", "Businesses", "The businesses signed up.", "0:03:00", ""),
    ),
)


def _chapter_report(middle: list[ScriptLine]):
    return check_script(
        CHAPTER_RECAP,
        [
            ScriptLine("S1", "CivicCast Brief, Superior, November twentieth, twenty twenty-six."),
            *middle,
            ScriptLine("S2", "Watch the meeting video on YouTube."),
        ],
    )


def test_a_chapter_title_needs_no_claim_id_of_its_own():
    # The names and numbers of a heading are looked up in the claims its chapter's lines cite.
    report = _chapter_report(
        [
            ScriptLine("CHAPTER", "December Work Plan"),
            ScriptLine("S1", "A speaker said the work plan was set for December.", ("c1",)),
            ScriptLine("CHAPTER", "Rate of 3.87 percent"),
            ScriptLine("S2", "The rate was three point eight seven percent.", ("c3",)),
            ScriptLine("CHAPTER", "Public comment"),
            ScriptLine("S1", "A speaker said the work plan was set for December.", ("c1",)),
        ]
    )
    assert report.passed, report.render()


def test_ordinary_capitalised_sentence_openers_are_not_names():
    for opener in (
        "Lots of people came, and a speaker said the work plan was set for December.",
        "Moving on, a speaker said the work plan was set for December.",
        "Staff said the work plan was set for December.",
        "Everyone agreed the work plan was set for December.",
        "He'd said the work plan was set for December.",
        "Item A covered the work plan for December.",
    ):
        report = _chapter_report([ScriptLine("S1", opener, ("c1",))])
        assert report.passed, f"{opener!r}: {report.render()}"


def test_a_program_label_a_cited_topic_supplies_is_not_a_name():
    # "Green Business Breakfast" prints only in the cited claim's topic, not its text.
    report = _chapter_report(
        [ScriptLine("S1", "The Green Business Breakfast drew about thirty businesses.", ("c2",))]
    )
    assert report.passed, report.render()


def test_a_plural_in_a_cited_claim_is_a_grounded_name():
    # The claim prints "businesses"; the line's "business" is the same word.
    report = _chapter_report([ScriptLine("S1", "A business signed up.", ("c4",))])
    assert report.passed, report.render()


def test_a_pronoun_one_and_a_leading_point_decimal_are_not_number_errors():
    report = _chapter_report(
        [
            ScriptLine(
                "S2",
                "One member had nothing. The rate is three point eight seven percent, "
                "with point eight seven dedicated and point three shared back.",
                ("c3",),
            )
        ]
    )
    assert report.passed, report.render()


def test_a_person_not_in_the_claims_or_roster_still_fails():
    report = _chapter_report(
        [ScriptLine("S1", "Smith said the work plan was set for December.", ("c1",))]
    )
    assert any(i.code == "name" and "Smith" in i.message for i in report.errors), report.render()


def test_a_number_not_in_the_claims_still_fails():
    report = _chapter_report(
        [ScriptLine("S1", "The work plan was set for forty members.", ("c1",))]
    )
    assert any(i.code == "number" and "40" in i.message for i in report.errors), report.render()


def test_an_uncited_fact_line_still_fails():
    report = _chapter_report([ScriptLine("S1", "The commission approved the work plan.")])
    assert any(i.code == "uncited" for i in report.errors), report.render()


# --- Weekly roundups, Dec 3 2026: Longmont and Boulder runs ------------------------------

ROUNDUP_CLAIMS = (
    Claim(
        "m1-c01",
        "Shock Art artists",
        "An unidentified speaker said they had 10 artists this year.",
        "0:00:00",
        "",
    ),
    Claim(
        "m1-c02",
        "Ordinance 8781 vote",
        "Ordinance 8781 was adopted unanimously.",
        "0:01:00",
        "",
    ),
    Claim(
        "m1-c03",
        "Consent agenda",
        "The item was not called up and was allowed to proceed.",
        "0:02:00",
        "",
    ),
    Claim(
        "m1-c04",
        "Glenn Huntington Bandshell criteria",
        "An unidentified speaker said the council would consider the criteria.",
        "0:03:00",
        "",
    ),
)


def _roundup_report(intro: str, middle: ScriptLine) -> CheckReport:
    recap = Recap(
        city="Longmont",
        body="City Council and Museum Advisory Board",
        meeting_date="November 16, 2026 and November 19, 2026",
        video_id="roundup",
        claims=ROUNDUP_CLAIMS,
    )
    return check_script(
        recap,
        [
            ScriptLine("S1", intro),
            middle,
            ScriptLine("S2", "Watch the meeting recordings on YouTube."),
        ],
    )


def test_a_roundup_intro_may_count_the_meetings_in_its_header():
    """Longmont, Dec 3 2026: "covers four meetings" is the header's own count."""
    report = _roundup_report(
        "CivicCast Brief covers two meetings from November sixteenth through November "
        "nineteenth, twenty twenty-six.",
        ScriptLine("S2", "Right."),
    )
    assert not [issue for issue in report.errors if issue.code == "number"], report.render()


def test_a_roundup_intro_with_the_wrong_count_still_fails():
    report = _roundup_report(
        "CivicCast Brief covers three meetings from November sixteenth through November "
        "nineteenth, twenty twenty-six.",
        ScriptLine("S2", "Right."),
    )
    assert any(issue.code == "number" and "3" in issue.message for issue in report.errors), (
        report.render()
    )


def test_a_number_in_a_cited_claim_topic_is_supported():
    """Boulder, Dec 3 2026: the claim's text says "the annual policy statement"; its topic
    says "2027 policy statement"."""
    recap = Recap(
        city="Boulder",
        body="City Council",
        meeting_date="November 19, 2026",
        video_id="roundup",
        claims=(
            Claim(
                "m2-c246",
                "November 19, 2026: 2027 policy statement",
                "An unidentified speaker said the purpose of the annual policy statement "
                "was to guide the city's advocacy.",
                "4:09:09",
                "",
            ),
        ),
    )
    report = check_script(
        recap,
        [
            ScriptLine("S1", "CivicCast Brief, Boulder, November nineteenth, twenty twenty-six."),
            ScriptLine(
                "S2",
                "On the twenty twenty-seven policy statement, a speaker said it guides advocacy.",
                ("m2-c246",),
            ),
            ScriptLine("S2", "Watch the meeting recordings on YouTube."),
        ],
    )
    assert not [issue for issue in report.errors if issue.code == "number"], report.render()


def test_a_number_in_neither_the_claim_nor_its_topic_still_fails():
    report = _roundup_report(
        "CivicCast Brief covers two meetings, twenty twenty-six.",
        ScriptLine(
            "S2",
            "On the twenty twenty-eight policy statement, a speaker said it guides advocacy.",
            ("m1-c01",),
        ),
    )
    assert any(issue.code == "number" and "2028" in issue.message for issue in report.errors), (
        report.render()
    )


def test_a_program_label_in_a_cited_topic_is_not_a_person_name():
    """Longmont, Dec 3 2026: "On Shock Art" (the claim's topic names the program)."""
    report = _roundup_report(
        "CivicCast Brief covers two meetings, twenty twenty-six.",
        ScriptLine(
            "S2",
            "On Shock Art, one speaker said they had ten artists this year.",
            ("m1-c01",),
        ),
    )
    assert not [issue for issue in report.errors if issue.code == "name"], report.render()


def test_a_spoken_ordinance_number_matches_the_claim_digits():
    """Boulder, Dec 3 2026: "Ordinance eighty-seven eighty-one" is the claim's 8781."""
    report = _roundup_report(
        "CivicCast Brief covers two meetings, twenty twenty-six.",
        ScriptLine(
            "S2",
            "On Ordinance eighty-seven eighty-one, a speaker said it was adopted.",
            ("m1-c02",),
        ),
    )
    assert not [issue for issue in report.errors if issue.code == "number"], report.render()


def test_one_as_an_article_before_item_is_not_a_number():
    """Boulder, Dec 3 2026: "One item was not called up"."""
    report = _roundup_report(
        "CivicCast Brief covers two meetings, twenty twenty-six.",
        ScriptLine(
            "S2",
            "One item was not called up and was allowed to proceed.",
            ("m1-c03",),
        ),
    )
    assert not [issue for issue in report.errors if issue.code == "number"], report.render()


def test_a_place_name_in_a_cited_topic_is_not_a_person_name():
    """Boulder, Dec 3 2026: "the Glenn Huntington Bandshell" is the claim's topic."""
    report = _roundup_report(
        "CivicCast Brief covers two meetings, twenty twenty-six.",
        ScriptLine(
            "S2",
            "On the Glenn Huntington Bandshell, the council heard the criteria.",
            ("m1-c04",),
        ),
    )
    assert not [issue for issue in report.errors if issue.code == "name"], report.render()


# --- Questions, chapter titles, vote order and decision words (Dec 25 2026) ---


def _fact_recap(*texts: str, topic: str = "Item") -> Recap:
    claims = tuple(Claim(f"c{n}", topic, text, "0:01:00", "") for n, text in enumerate(texts, 1))
    return Recap("Superior", "Town Council", "November 20, 2026", "abc", claims)


def _middle_errors(recap: Recap, *middle: ScriptLine) -> list[tuple[int, str]]:
    """(place in ``middle`` from 1, code) of each error in lines between a clean intro and outro."""
    report = check_script(
        recap,
        [
            ScriptLine("S1", "CivicCast Brief, Superior, November twentieth, twenty twenty-six."),
            *middle,
            ScriptLine("S2", "Watch the meeting video on YouTube."),
        ],
    )
    return [(issue.line - 1, issue.code) for issue in report.errors]


@pytest.mark.parametrize(
    "question",
    [
        "Did the mayor really steal the two million dollars?",
        "Did Jon Marshall resign?",
        "Was it really forty votes?",
        "Why did the mayor hide the tax money?",
        "The mayor stole it. What came next?",
        "Did the board reject the plan?",
        "How did the mayor hide the tax money?",
        "What did the council do with all of the money the residents gave it last year?",
    ],
)
def test_an_uncited_question_that_states_a_fact_fails(question):
    recap = _fact_recap("The council heard an item.")
    assert _middle_errors(recap, ScriptLine("S1", question)) == [(1, "uncited")]


@pytest.mark.parametrize(
    "question",
    [
        "Really?",
        "How much?",
        "Which one?",
        "Who's behind it?",
        "Pat, what came next?",
        "What about public comment?",
        "And what did the next speaker ask for?",
        "And the public hearing?",
        "I see. What did the applicant request?",
        "How did staff respond?",
        "Who voted yes on that motion?",
        "Did that motion pass?",
    ],
)
def test_a_question_that_only_asks_passes_uncited(question):
    recap = _fact_recap("The council heard an item.")
    assert _middle_errors(recap, ScriptLine("S1", question)) == []


def test_a_chapter_title_is_checked_against_the_claims_of_its_chapter():
    recap = _fact_recap(
        "Council approved Ordinance 2026-69 for the Marshall Fire memorial.",
        "Trustee Jacobs asked about water rates.",
    )
    fire = ScriptLine("S1", "The council approved the memorial.", ("c1",))
    water = ScriptLine("S2", "A trustee asked about water rates.", ("c2",))

    def title(text: str, *ids: str) -> list[tuple[int, str]]:
        other = ScriptLine("CHAPTER", "Water rates")
        return _middle_errors(recap, ScriptLine("CHAPTER", text, ids), fire, other, water)

    # The chapter's own lines carry the evidence, so a title needs no claim id of its own.
    assert title("Ordinance 2026-69: Marshall Fire Memorial") == []
    assert title("Public Hearing and Next Steps") == []
    assert title("Ordinance 2026-70") == [(1, "number")]
    assert title("Quorbex Memorial") == [(1, "name")]
    # Jacobs is in another chapter's claim only, until the title cites it.
    assert title("Jacobs on the memorial") == [(1, "name")]
    assert title("Jacobs on the memorial", "c2") == []


@pytest.mark.parametrize(
    ("claim", "line"),
    [
        ("The motion passed on a vote of 5 to 2.", "The motion passed two to five."),
        ("Council voted 5-2 to adopt the plan.", "Council voted two to five on the plan."),
        ("Council approved the plan 5 to 2.", "The council approved the plan, two to five."),
        ("The motion passed 5-2-1.", "It passed two to five."),
        # Each number is in the claims, but no claim has that pair.
        (
            "The motion passed on a vote of 5 to 2 with 3 conditions.",
            "The motion passed five to three.",
        ),
    ],
)
def test_a_tally_the_claims_do_not_state_in_that_order_fails(claim, line):
    assert _middle_errors(_fact_recap(claim), ScriptLine("S1", line, ("c1",))) == [(1, "tally")]


@pytest.mark.parametrize(
    ("claim", "line"),
    [
        ("The motion passed on a vote of 5 to 2.", "The motion passed five to two."),
        ("The motion failed 2 to 5.", "The motion failed five to two."),
        ("The appeal was denied 5 to 2.", "The council voted five to two to deny the appeal."),
        ("The motion passed 21 to 2.", "The motion passed twenty-one to two."),
        ("The motion passed 5 to 2. Rates go from 3 to 9 percent.", "Rates go from three to nine."),
        ("Five members voted yes and 2 voted no.", "The vote was five to two."),
    ],
)
def test_a_tally_the_claims_state_passes(claim, line):
    assert _middle_errors(_fact_recap(claim), ScriptLine("S1", line, ("c1",))) == []


@pytest.mark.parametrize(
    ("claim", "line"),
    [
        ("Council voted 5 to 2. It approved hours, 7:00 to 10:00.", "Hours passed, ten to seven."),
        ("Council voted 5 to 2 for hours of 7 a.m. to 10 p.m.", "Council voted for seven to ten."),
        ("The council voted 5 to 2 to cut the limit from 35 mph to 25 mph.", "Council voted to cut the limit, thirty-five to twenty-five."),
        ("Council voted 5 to 2 for fines from $50 to $100.", "Council approved fines of fifty to one hundred dollars."),
        ("Council voted 5 to 2 for a term of between 3 and 5 years.", "Council approved three to five years."),
        ("The board voted 5 to 2 on 10 or 12 spaces.", "The board approved ten to twelve spaces."),
        ("The motion passed 4 to 3. On the next, 5 voted yes and 2 voted no.", "The next motion passed five to two."),
        ("The motion passed 4 to 3. The next had 5 in favor, 2 opposed.", "The next motion passed five to two."),
        ("Council approved it with 5 yes votes and 2 no votes.", "Council approved it five to two."),
        ("The motion passed 5-2-1.", "It passed five to two, with one abstaining."),
        ("The vote was 6-0-1. The next motion passed 7-0.", "The first motion passed six to zero."),
        ("The council voted not to approve the permit.", "The council denied the permit."),
    ],
)  # fmt: skip
def test_what_is_not_clearly_a_wrong_vote_count_passes(claim, line):
    assert _middle_errors(_fact_recap(claim), ScriptLine("S1", line, ("c1",))) == []


def test_a_chapter_title_with_the_vote_turned_round_fails():
    recap = _fact_recap("The council approved the permit 5 to 2.")
    line = ScriptLine("S1", "The council approved the permit.", ("c1",))
    assert _middle_errors(recap, ScriptLine("CHAPTER", "Permit passes 2 to 5"), line) == [
        (1, "tally")
    ]
    assert _middle_errors(recap, ScriptLine("CHAPTER", "Permit passes 5-2"), line) == []


@pytest.mark.parametrize("name", ["O'Brien", "O\u2019Brien", "D'Angelo"])
def test_a_name_with_an_apostrophe_is_read_whole(name):
    recap = _fact_recap(f"Trustee {name} asked about rates.")
    line = ScriptLine("S1", f"Trustee {name} asked about rates.", ("c1",))
    assert _middle_errors(recap, ScriptLine("CHAPTER", f"{name} on rates"), line) == []
    other = _fact_recap("Trustee Walker asked about rates.")
    said = ScriptLine("S1", "A trustee asked about rates.", ("c1",))
    assert _middle_errors(other, ScriptLine("CHAPTER", f"{name} on rates"), said) == [(1, "name")]


@pytest.mark.parametrize(
    ("claim", "line"),
    [
        ("Council approved 9-1-1 dispatch.", "Council approved nine one one dispatch."),
        ("Council backed House Bill 26-1005.", "Council backed House Bill twenty-six ten oh five."),
        ("Council backed House Bill 26-1005.", "Council backed House Bill two six one zero zero five."),
        ("Council backed House Bill 26-1005.", "Council backed House Bill twenty-six dash ten oh five."),
        ("Council backed House Bill 1005.", "Council backed House Bill ten oh five."),
    ],
)  # fmt: skip
def test_a_printed_code_said_digit_by_digit_passes(claim, line):
    assert _middle_errors(_fact_recap(claim), ScriptLine("S1", line, ("c1",))) == []


@pytest.mark.parametrize(
    ("claim", "line"),
    [
        ("Council backed House Bill 26-1005.", "Council backed House Bill twenty-six ten oh six."),
        ("Council backed House Bill 26-1005.", "Council backed House Bill ten oh five twenty-six."),
        ("Council approved 9-1-1 dispatch.", "Council approved nine one two dispatch."),
        ("Council approved $1,005.", "Council approved ten oh five."),
        ("The vote was 5-2.", "The vote was five two."),
    ],
)  # fmt: skip
def test_another_code_or_an_amount_said_digit_by_digit_fails(claim, line):
    codes = {
        code for _, code in _middle_errors(_fact_recap(claim), ScriptLine("S1", line, ("c1",)))
    }
    assert "number" in codes


# --- Plain words read as names, Lyons, Dec 7 2026: each of these cut a true line -------------

LYONS = {
    "c39": ("Seward preapplication", "A speaker said preapp was expected to happen in 2027."),
    "c114": ("Ordinance 1225", "A motion was made to continue ordinance 1225."),
    "c191": ("Neighbor concerns on Bikeway", "Neighbors had more concerns about the design."),
    "c236": ("Final actions", "Ordinance 1225 was continued to a date certain of 31527."),
}


def _lyons_errors(text: str, *ids: str, roster: Roster | None = None) -> list[str]:
    recap = Recap(
        city="Lyons",
        body="Board of Trustees",
        meeting_date="December 7, 2026",
        video_id="81apkvljg4",
        claims=tuple(Claim(cid, *LYONS[cid], "0:00:00", "") for cid in ids),
    )
    lines = [
        ScriptLine("S1", "Welcome to CivicCast Brief."),
        ScriptLine("S2", text, ids),
        ScriptLine("S1", "Right."),
    ]
    return [i.message for i in check_script(recap, lines, roster=roster).errors if i.line == 2]


@pytest.mark.parametrize(
    ("text", "cited"),
    [
        ("At Seward, preapplication was expected in twenty twenty-seven.", "c39"),
        ("Preapplication was expected in twenty twenty-seven.", "c39"),
        ("Neighbors raised concerns about the Bikeway design.", "c191"),
        ("A motion was made to continue Ordinances twelve twenty-five.", "c114"),
        ("Ordinance twelve twenty-five was continued to March fifteenth.", "c236"),
        ("It was continued to March fifteenth, twenty twenty-seven.", "c236"),
    ],
)
def test_a_plain_word_the_cited_claim_supports_is_not_a_name(text, cited):
    assert _lyons_errors(text, cited) == []


@pytest.mark.parametrize(
    ("text", "cited", "wrong"),
    [
        # A topic can start with a person's name, so a topic word that acts is still checked.
        ("Seward said preapplication was expected in twenty twenty-seven.", "c39", "Seward"),
        ("A speaker thanked Seward.", "c39", "Seward"),
        ("Preapplication was expected at Seward's request.", "c39", "Seward"),
        ("In Seward's view, preapplication was expected.", "c39", "Seward"),
        ("Preapplication was expected at the Seward family's request.", "c39", "Seward"),
        ("Preapplication was part of the Seward motion.", "c39", "Seward"),
        ("At Seward Quorbex, preapplication was expected.", "c39", "Seward"),
        ("At Quorbex, preapplication was expected in twenty twenty-seven.", "c39", "Quorbex"),
        ("Neighbors raised concerns about the Quorbex design.", "c191", "Quorbex"),
        ("Ordinance twelve twenty-five was continued to April fifteenth.", "c236", "April"),
        ("Ordinance twelve twenty-five was continued to March sixteenth.", "c236", "16"),
        ("A motion was made to continue the ordinance to March.", "c114", "March"),
    ],
)
def test_a_name_or_date_the_cited_claim_lacks_still_fails(text, cited, wrong):
    assert any(wrong in message for message in _lyons_errors(text, cited))


def test_the_end_of_a_spelled_out_plural_is_not_a_name():
    from civiccast_brief.script.checker import _proper_nouns

    assert _proper_nouns("They passed two A-T-Bs with Lee-Hobbs.") == ["Lee", "Hobbs"]


def test_a_roster_name_in_a_topic_is_still_a_person():
    roster = Roster(
        city="Lyons",
        body="Board of Trustees",
        state="CO",
        sources=(),
        members=(Member("Ann Seward", "Ann", "Seward", "Trustee"),),
    )
    assert _lyons_errors("At Seward, preapplication was expected.", "c39", roster=roster)


def test_a_plural_is_matched_and_a_different_surname_is_not():
    from civiccast_brief.script.checker import _loose_phrase_in

    for word, claim in (
        ("Ordinances", "ordinance 1225"),
        ("Business", "the businesses"),
        ("House", "two houses"),
        ("Policies", "a policy"),
        ("Boulder's", "Boulder"),
    ):
        assert _loose_phrase_in(word, [claim]), word
    for word, claim in (("Jones", "Jon spoke"), ("Browne", "Brown"), ("Kaplan", "Raplan")):
        assert not _loose_phrase_in(word, [claim]), word


def test_a_date_run_together_by_the_captions_is_read_only_one_way():
    from civiccast_brief.script.checker import _run_together_dates

    assert _run_together_dates("to a date certain of 31527.") == {"march", "15", "2027"}
    # January 11 or November 1: not clear, so it gives nothing.
    assert _run_together_dates("to a date certain of 11127.") == set()
    # A number that is not called a date is a number.
    assert _run_together_dates("The bid was 31527 dollars.") == set()
