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
        (LARRY, "Dorsey also asked about parking.", "Larry Dorsey also asked about parking."),
        (LARRY, '"It is old," Dorsey said.', '"It is old," Larry Dorsey said.'),
        (LARRY, "'It is old,' Dorsey said.", "'It is old,' Larry Dorsey said."),
        (
            LARRY,
            "The town's plan is old, Dorsey said.",
            "The town's plan is old, Larry Dorsey said.",
        ),
        (
            LARRY,
            "It is the residents’ and the town’s plan, Dorsey said.",
            "It is the residents’ and the town’s plan, Larry Dorsey said.",
        ),
        (
            "Mary J. Van Dyke spoke.",
            "When Van Dyke spoke, it ended.",
            "When Mary J. Van Dyke spoke, it ended.",
        ),
        ("Resident Jo Price spoke first.", "Price said no.", "Jo Price said no."),
    ],
)
def test_a_surname_that_plainly_speaks_gets_the_full_name_once(cut, line, wanted) -> None:
    assert _after(cut, line, line) == [wanted, line]


@pytest.mark.parametrize(
    ("cut", "line"),
    [
        # A title of its own: the mayor is not the resident.
        ("Resident Jane Smith spoke against the plan.", "Mayor Smith voted no."),
        ("Resident Jane Smith spoke against the plan.", "Mayor Smith said no."),
        ("Resident Jane Smith spoke against the plan.", "Council member Smith said no."),
        # Two people, also with first names that begin alike.
        ("Jo Price spoke. John Price disagreed.", "Price asked for a delay."),
        ("Dan Price spoke. Danielle Price disagreed.", "Price asked for a delay."),
        ("Jo Ann Price spoke. Ann Price disagreed.", "Price asked for a delay."),
        # A place, a school, a street, a town: no word near it says a person acts or speaks.
        ("Jo Dillon spoke.", "Crews will close Dillon in May."),
        ("Jo Dillon spoke.", "Residents of Dillon said no."),
        ("Jo Dillon spoke.", "People in Vail and Dillon said no."),
        ("Jo Marshall spoke.", "Marshall was hit by the 2021 fire."),
        ("Jo Marshall spoke.", "Marshall residents left."),
        ("Jo Fairview spoke.", "Fairview won the game."),
        ("Jo Pearl spoke.", "The shop is at 1200 Pearl."),
        ("Jo Baseline spoke.", "Work on Baseline and South Boulder roads goes on."),
        ("Resident Jo Price spoke first.", "Price increases are planned."),
        (LARRY, "Dorsey's plan passed."),
        (LARRY, "The Dorsey plan passed."),
        # Quotations are never changed.
        (LARRY, '"Dorsey told us so," one member said.'),
        (LARRY, "A member said, 'Dorsey told us so.'"),
        (LARRY, "A member said, ‘Dorsey told us so.’"),
        (LARRY, "A member said, 'The members' hope is that Dorsey asked first.'"),
    ],
)
def test_a_sentence_goes_when_the_full_name_is_not_certain(cut, line) -> None:
    assert _after(cut, line) == []
    assert _after(cut, f"It rained. {line}") == ["It rained."]


@pytest.mark.parametrize(
    ("first", "line", "later"),
    [
        ("Ann Smith opened the talk.", "Smith said the plan is good.", "John Smith left."),
        # The story never printed the full name before the surname, so no introduction was cut.
        ("It rained.", "Dorsey spoke.", "Larry Dorsey left early."),
        ("Larry Dorsey spoke.", "Dorsey's plan passed.", "It ended."),
    ],
)
def test_nothing_changes_when_no_introduction_was_cut(first, line, later) -> None:
    assert _after("Gail Beaton spoke.", first, line, later) == [first, line, later]


def test_a_later_full_name_does_not_make_up_for_the_one_that_was_cut() -> None:
    assert _after(LARRY, "Dorsey spoke.", "Larry Dorsey left early.") == [
        "Larry Dorsey spoke.",
        "Larry Dorsey left early.",
    ]


def test_a_surname_goes_when_only_the_other_person_is_still_introduced() -> None:
    assert _after("Jo Price spoke.", "John Price left.", "Price asked for a delay.") == [
        "John Price left."
    ]


def test_a_quotation_whose_opening_was_cut_is_still_a_quotation() -> None:
    before = _article(LARRY, 'One said, "It is old. Dorsey told us so."')
    article, _ = introduce(before, _article('Dorsey told us so."'))
    assert article.paragraphs == ()


@pytest.mark.parametrize(
    ("opening", "closing"),
    [
        ('One said, "It went well.', 'Dorsey said it was old."'),
        ('One said, "It went well.', '"Dorsey said it was old."'),
        ("One said, “It went well.", "Dorsey said it was old.”"),
        ("One said, “It went well.", "“Dorsey said it was old.”"),
        ("One said, 'It went well.", "Dorsey said it was old.'"),
        ("One said, ‘It went well.", "‘Dorsey said it was old.’"),
    ],
)
def test_a_quotation_that_runs_over_two_paragraphs_goes_whole(opening, closing) -> None:
    assert _after(LARRY, opening, closing, "Dorsey said no.") == ["Larry Dorsey said no."]


def test_the_quotation_is_known_when_the_paragraph_that_opened_it_was_cut() -> None:
    before = _article(LARRY, 'One said, "It went well.', 'Dorsey said it was old."', "It ended.")
    article, _ = introduce(before, _article('Dorsey said it was old."', "It ended."))
    assert [p.text for p in article.paragraphs] == ["It ended."]


def test_the_next_mention_is_named_when_the_one_named_before_is_cut_too() -> None:
    whole = _article(LARRY, "Dorsey said no.", "Dorsey asked why.")
    first, _ = introduce(whole, _article("Dorsey said no.", "Dorsey asked why."), whole)
    assert [p.text for p in first.paragraphs] == ["Larry Dorsey said no.", "Dorsey asked why."]
    second, _ = introduce(first, _article("Dorsey asked why."), whole)
    assert [p.text for p in second.paragraphs] == ["Larry Dorsey asked why."]


def test_a_name_the_headline_prints_in_full_is_introduced() -> None:
    assert _after(LARRY, "Dorsey spoke.", headline="Larry Dorsey leads the talk") == [
        "Dorsey spoke."
    ]


def test_a_place_or_a_body_is_not_a_person() -> None:
    line = "The Commission said the Creek was high."
    assert _after("The Historical Commission said Coal Creek was high.", line) == [line]


def test_no_half_of_a_quotation_is_left() -> None:
    for line in (
        'One member said, "Dorsey told us so. I was there." It ended.',
        "One member said, 'Dorsey told us so. I was there.' It ended.",
    ):
        assert _after(LARRY, line) == []


def test_nothing_changes_when_no_name_lost_its_introduction() -> None:
    story = _article(LARRY, "Dorsey spoke.")
    assert introduce(story, story)[0] == story


def test_a_lead_that_got_a_first_name_is_still_the_lead() -> None:
    lead = "Dorsey welcomed all to the talk on history."
    before = Article(
        "Talk on history", _article(lead).sections, dek="Larry Dorsey spoke for an hour."
    )
    after, dropped = introduce(before, _article(lead, headline="Talk on history"))
    assert after.paragraphs[0].text == f"Larry {lead}"
    assert keeps_headline(before, after)
    assert dropped.lines() == ["named in full: Larry Dorsey"]
    other = _article("Larry Dorsey closed the talk on history.", headline="Talk on history")
    assert not keeps_headline(before, other)
