"""Plain-language copy for the editor desk."""

from __future__ import annotations

import pytest

from civiccast_brief.review.plain import (
    check_issue,
    check_summary,
    held_kind,
    held_label,
    held_reason,
    history_note,
    history_sentence,
    stop_reason,
)
from civiccast_brief.review.store import DeskItem, HistoryEntry

_ARTICLE = {
    "headline": "Council approves budget",
    "dek": "The vote was 6-1.",
    "sections": [{"paragraphs": [{"text": "The budget passed 6-1.", "cites": ["claim-1"]}]}],
}


def desk_item(*, checks_passed: bool | None, checks_note: str) -> DeskItem:
    return DeskItem(
        id=1,
        kind="article",
        meeting_id="council-2026-12-01",
        body="City Council",
        title="Council approves budget",
        meeting_date="2026-12-01",
        speakers={},
        recap="",
        script="",
        article=_ARTICLE,
        status="review",
        checks_passed=checks_passed,
        checks_note=checks_note,
        note="",
        published_at=None,
        published_hash=None,
        published_by=None,
        updated_at="2026-12-01T10:00:00-07:00",
    )


def report(*lines: str) -> str:
    return "\n".join(("CHECK RESULT: FAIL", "Article: 3 sections, 4 paragraphs", *lines))


def test_headline_name_issue_names_the_missing_person_in_plain_language() -> None:
    raw = report("headline name: name 'April' is not in the cited claims")
    item = desk_item(checks_passed=False, checks_note=raw)
    expected = "The headline says 'April', but the story's facts do not mention that name"

    summary = check_summary(item)
    reason = stop_reason(item)
    assert check_issue(raw) == expected
    assert summary == f"{expected}."
    assert reason == f"{expected}."
    assert "flagged" not in summary.casefold()
    assert "flagged" not in reason.casefold()
    assert "cited claims" not in summary.casefold()
    assert "cited claims" not in reason.casefold()


@pytest.mark.parametrize(
    ("report_line", "expected", "unexpected"),
    [
        (
            (
                "lead news_lead: the headline, dek or first paragraph must state the meeting's "
                "biggest news"
            ),
            "The headline or first paragraph does not state the meeting's biggest news",
            ("dek",),
        ),
        (
            "paragraph 2 record_term: number '99' is not in the meeting documents",
            "A name, number or item in the story does not match the meeting documents",
            (),
        ),
        (
            "paragraph 1 uncited_page: a document brief cites no document page",
            "A paragraph does not cite the document page it came from",
            ("document brief",),
        ),
    ],
)
def test_known_article_report_codes_become_plain_sentences(
    report_line: str, expected: str, unexpected: tuple[str, ...]
) -> None:
    raw = report(report_line)
    failed = desk_item(checks_passed=False, checks_note=raw)
    issue = check_issue(raw)
    summary = check_summary(failed)

    assert issue == expected
    assert summary == f"{expected}."
    assert "The check flagged:" not in summary
    for phrase in unexpected:
        assert phrase not in issue.casefold()
        assert phrase not in summary.casefold()


def test_unknown_report_code_uses_general_sentence_and_keeps_raw_report() -> None:
    raw = report("lead mystery_code: internal report detail")
    failed = desk_item(checks_passed=False, checks_note=raw)
    general = "An automated check stopped this story for a reason that needs a closer look."

    reason = stop_reason(failed)
    summary = check_summary(failed)
    assert reason == general
    assert summary == general
    assert "flagged" not in reason.casefold()
    assert "flagged" not in summary.casefold()
    assert "passed" not in reason.casefold()
    assert failed.checks_passed is False
    assert failed.checks_note == raw
    assert "CHECK RESULT: FAIL" in failed.checks_note
    assert "mystery_code: internal report detail" in failed.checks_note


def test_script_report_line_still_extracts_the_plain_message() -> None:
    raw = (
        "CHECK RESULT: FAIL\n"
        "Script: 4 lines (3 speech, 0 chapter), 20 spoken words\n"
        "Deterministic: 1 error(s), 0 warning(s)\n"
        "Model check: not run\n\n"
        "  line 2 [Mayor: We approve this] ERROR digits: "
        "digits in spoken text; spell the number in words\n"
    )
    failed = desk_item(checks_passed=False, checks_note=raw)
    expected = "digits in spoken text; spell the number in words"

    summary = check_summary(failed)
    assert check_issue(raw) == expected
    assert summary == f"{expected}."
    assert "flagged" not in summary.casefold()


def test_old_story_hold_is_labelled_and_explained_plainly() -> None:
    entry = HistoryEntry(
        at="2026-12-01T10:00:00-07:00",
        action="held",
        status="held",
        note="trimmed 2026-12-01: older than one week",
    )

    assert held_kind(entry) == "old_story"
    assert held_label(entry) == "Old story"
    assert held_reason(entry) == (
        "Put away on Dec 1 because it was more than a week old. Nothing to do."
    )


def test_did_not_run_auto_hold_is_plain_and_drops_the_raw_history_note() -> None:
    entry = HistoryEntry(
        at="2026-12-02T10:00:00-07:00",
        action="held",
        status="held",
        note="system did not run: headline name: name 'April' is not in the cited claims",
    )
    expected_reason = (
        "This story did not run: The headline says 'April', but the story's facts do not "
        "mention that name. Nothing to do."
    )

    reason = held_reason(entry)
    assert held_kind(entry) == "did_not_run"
    assert held_label(entry) == "Did not run"
    assert reason == expected_reason
    assert "taken off the site" not in reason
    assert history_sentence(entry) == expected_reason
    assert history_note(entry) == ""


def test_ordinary_held_story_and_no_entry_keep_existing_label_and_reason() -> None:
    entry = HistoryEntry(
        at="2026-12-01T10:00:00-07:00",
        action="held",
        status="held",
        note="",
    )

    assert held_kind(entry) == "held"
    assert held_label(entry) == "Held"
    assert held_reason(None) == "It is held and stays off the site until you publish it."


def test_a_held_script_report_and_a_did_not_run_script_line_keep_their_reason() -> None:
    held = "HELD: the script states no fact from the meeting (0 claims).\nCHECK RESULT: PASS\n"
    assert check_issue(held) == "the script states no fact from the meeting (0 claims)"
    line = "line 2 [Mayor: x] ERROR digits: digits in spoken text"
    assert check_issue(line) == "digits in spoken text"
