"""A person whose introduction the check cut is named in full where they are first named now."""

from __future__ import annotations

import pytest

from civiccast_brief.article.introduce import introduce
from civiccast_brief.article.writer import Article, Paragraph, Section, keeps_headline

LARRY = "Larry Dorsey, who introduced himself as the co-chair, welcomed the audience."


def _article(*paragraphs: str, headline: str = "Commission hears a talk") -> Article:
    return Article(headline, (Section(None, tuple(Paragraph(p, ("c1",)) for p in paragraphs)),))


def _after(cut: str, *left: str, headline: str = "Commission hears a talk") -> list[str]:
    """What is printed of ``left`` once the paragraph ``cut`` before it is gone."""
    before = _article("The commission met.", cut, *left, headline=headline)
    after = _article("The commission met.", *left, headline=headline)
    article, _ = introduce(before, after)
    return [p.text for p in article.paragraphs][1:]


@pytest.mark.parametrize(
    ("cut", "line", "wanted"),
    [
        (
            LARRY,
            "The presenter was Gail Beaton, who, Dorsey said, wrote a book.",
            "The presenter was Gail Beaton, who, Larry Dorsey said, wrote a book.",
        ),
        (LARRY, "Dorsey's plan passed.", "Larry Dorsey's plan passed."),
        (
            "Council Member Josie Adams asked about parking.",
            "Council Member Adams voted no.",
            "Council Member Josie Adams voted no.",
        ),
        (
            "Mary J. Van Dyke spoke.",
            "When Van Dyke left, it ended.",
            "When Mary J. Van Dyke left, it ended.",
        ),
        # A surname that is also an ordinary word, where it is plainly the person.
        ("Resident Jo Price spoke first.", "Later Price said no.", "Later Jo Price said no."),
        # Named twice before: the same person under a longer and a shorter first name.
        ("Jenn Kaaoush spoke. Jennifer Kaaoush left.", "Kaaoush agreed.", "Jenn Kaaoush agreed."),
    ],
)
def test_the_first_lone_surname_gets_the_full_name(cut, line, wanted) -> None:
    assert _after(cut, line, line) == [wanted, line]


def test_a_full_name_printed_only_later_moves_to_the_first_mention() -> None:
    assert _after(LARRY, "Dorsey spoke.", "Larry Dorsey left early.") == [
        "Larry Dorsey spoke.",
        "Larry Dorsey left early.",
    ]


@pytest.mark.parametrize(
    "line",
    [
        "Larry Dorsey asked a question.",
        "Larry J. Dorsey asked a question.",
        "Cars on Dorsey Street were towed.",
        "The bus stops in Dorsey twice a day.",
        "Ann Dorsey-Smith spoke.",
    ],
)
def test_a_line_that_needs_no_introduction_is_left_alone(line) -> None:
    assert _after(LARRY, line) == [line]


def test_an_ordinary_word_is_not_taken_for_the_person() -> None:
    line = "Price increases are planned."
    assert _after("Resident Jo Price spoke first.", line) == [line]


def test_a_name_the_headline_prints_in_full_is_introduced() -> None:
    assert _after(LARRY, "Dorsey spoke.", headline="Larry Dorsey leads the talk") == [
        "Dorsey spoke."
    ]


def test_a_place_or_a_body_is_not_a_person() -> None:
    line = "The Commission said the Creek was high."
    assert _after("The Historical Commission said Coal Creek was high.", line) == [line]


@pytest.mark.parametrize(
    ("cut", "bad"),
    [
        (LARRY, '"Dorsey told us so," one member said.'),
        (LARRY, "The Dorsey plan passed."),
        ("Larry Dorsey spoke. Ann Dorsey spoke too.", "Dorsey asked about parking."),
    ],
)
def test_a_sentence_that_cannot_take_the_full_name_goes(cut, bad) -> None:
    assert _after(cut, f"It rained. {bad} It ended.") == ["It rained. It ended."]
    assert _after(cut, bad) == []


def test_no_half_of_a_quotation_is_left() -> None:
    line = 'One member said, "Dorsey told us so. I was there." It ended.'
    assert _after(LARRY, line) == []


def test_who_is_meant_is_unsafe_when_only_the_other_one_is_still_introduced() -> None:
    both = "Larry Dorsey spoke."
    assert _after(both, "Ann Dorsey left.", "Dorsey asked about parking.") == ["Ann Dorsey left."]


def test_nothing_changes_when_no_name_lost_its_introduction() -> None:
    story = _article(LARRY, "Dorsey spoke.")
    assert introduce(story, story)[0] == story


def test_a_lead_that_got_a_first_name_is_still_the_lead() -> None:
    before = _article("Dorsey opened the talk on history.", LARRY, headline="Talk on history")
    after, dropped = introduce(
        before, _article("Dorsey opened the talk on history.", headline="Talk on history")
    )
    assert after.paragraphs[0].text == "Larry Dorsey opened the talk on history."
    assert keeps_headline(before, after)
    assert dropped.lines() == ["named in full: Larry Dorsey"]
    other = _article("Larry Dorsey closed the talk on history.", headline="Talk on history")
    assert not keeps_headline(before, other)
