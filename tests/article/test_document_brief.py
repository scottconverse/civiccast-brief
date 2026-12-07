"""A document-only brief: every paragraph cites a page, and an agenda brief states no outcome."""

from __future__ import annotations

from civiccast_brief.article import skill
from civiccast_brief.article.writer import (
    Article,
    DocPage,
    Paragraph,
    Section,
    check_article,
    outcome_issues,
)
from civiccast_brief.script.recap import Recap

RECAP = Recap(
    city="lafayette",
    body="City Council",
    meeting_date="November 12, 2026",
    video_id="civicplus:www.lafayetteco.gov:2026-11-12:November 12, 2026",
    claims=(),
)

PAGES = {
    "d1p1": DocPage(
        "d1p1",
        "agenda",
        "https://www.lafayetteco.gov/agenda.pdf",
        1,
        "Agenda. The council will consider approval of the minutes and the 2027 budget.",
    ),
    "d2p1": DocPage(
        "d2p1",
        "minutes",
        "https://www.lafayetteco.gov/minutes.pdf",
        1,
        "Minutes. Motion to approve the budget, seconded. Vote: PASSED. 6 - 1.",
    ),
}


def _article(text: str, headline: str = "Council agenda", pages=("d1p1",)) -> Article:
    return Article(
        headline=headline,
        sections=(Section(None, (Paragraph(text, (), pages),)),),
        brief="From the agenda",
    )


def test_an_agenda_brief_that_states_an_outcome_fails() -> None:
    article = _article("The council approved the 2027 budget 6-1.", "Budget approved")
    report = check_article(
        RECAP,
        article,
        pages=PAGES,
        skill_evidence=True,
        document_brief=True,
        agenda_only=True,
    )
    codes = {(issue.where, issue.code) for issue in report.issues}
    assert ("paragraph 1", "agenda_outcome") in codes
    assert ("headline", "agenda_outcome") in codes
    assert not report.passed


def test_an_agenda_brief_that_says_what_is_listed_passes() -> None:
    # "approval" is a noun: the agenda lists approval of the minutes; it did not approve them.
    article = _article(
        "The agenda lists approval of the minutes and the 2027 budget.", "Council agenda"
    )
    report = check_article(
        RECAP,
        article,
        pages=PAGES,
        skill_evidence=True,
        document_brief=True,
        agenda_only=True,
    )
    assert report.passed, report.render()
    assert outcome_issues(article) == []


def test_a_brief_paragraph_without_a_page_fails_the_page_check() -> None:
    article = _article("The agenda lists approval of the minutes.", pages=())
    report = check_article(
        RECAP,
        article,
        pages=PAGES,
        skill_evidence=True,
        document_brief=True,
    )
    assert any(issue.code == "uncited_page" for issue in report.issues)


def test_a_minutes_brief_may_state_an_outcome() -> None:
    article = Article(
        headline="Council approves the budget",
        sections=(
            Section(
                None,
                (Paragraph("The council approved the budget 6-1.", (), ("d2p1",)),),
            ),
        ),
        brief="From the minutes",
    )
    report = check_article(
        RECAP,
        article,
        pages=PAGES,
        skill_evidence=True,
        document_brief=True,
    )
    assert report.passed, report.render()


def test_a_source_that_calls_an_agenda_file_a_packet_still_cites_its_pages() -> None:
    pages = {"d1p4": DocPage("d1p4", "agenda", "https://www.lafayetteco.gov/p.pdf", 4, "x")}
    source = "City clerk's memo, Dec. 1, 2026 meeting packet, agenda, page 4"
    assert skill._source_pages([source], pages) == ("d1p4",)
