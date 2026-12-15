"""Record terms: a resolution number or item name is printed as the meeting documents print it."""

from __future__ import annotations

from dataclasses import dataclass

from civiccast_brief.article.terms import load_record, repair_text, term_issues

DOCUMENTS = """\
Resolution Number R-91 Series 2026
A Resolution approving the purchase of three Noblewins Swings as public art.
Noblewins Bench Swing Purchase-R-91
3 wind turbine swing benches
Resolution Number R-82 Series 2026
A Resolution of the Town Council of the Town of Superior adopting a budget for the Town of
Superior for 2027 and appropriating sums of money to the various funds.
"""


@dataclass
class Page:
    text: str


def record():
    return load_record({"d1p1": Page(DOCUMENTS)})


def test_the_record_reads_resolution_numbers_and_item_names() -> None:
    found = record()
    assert found is not None
    assert [number.printed for number in found.numbers] == ["R-91", "R-82"]
    assert found.verbatim("Noblewins Swings")


def test_a_misheard_number_takes_the_record_number() -> None:
    new, changes = repair_text(
        "The council approved Resolution R-991, Series 2026, for three Nouvel wind swings.",
        record(),
    )
    assert "Resolution R-91, Series 2026" in new
    assert "R-991" not in new
    assert "Nouvel" not in new and "Noblewins" in new
    assert any("R-991" in change for change in changes)


def test_a_garbled_number_matches_the_item_it_describes() -> None:
    new, _ = repair_text(
        "A motion was made to approve Resolution Sura dash 2 Series 2026, adopting a budget "
        "and appropriating sums for 2027.",
        record(),
    )
    assert "Resolution R-82, Series 2026" in new
    assert "Sura" not in new


def test_a_garbled_number_with_no_record_match_becomes_a_generic_resolution() -> None:
    new, _ = repair_text("The council approved Resolution Sura dash 9.", record())
    assert new == "The council approved a resolution."
    assert "Sura" not in new


def test_an_unrepaired_number_or_item_fails_the_check() -> None:
    issues = term_issues(
        "The council approved Resolution R-991 for three Nouvel wind swings.", record()
    )
    messages = [message for _, message in issues]
    assert any("R-991" in message and "R-91" in message for message in messages)
    assert any("Nouvel" in message for message in messages)


def test_the_record_form_passes_the_check() -> None:
    assert (
        term_issues("The council approved Resolution R-91 for three Noblewins swings.", record())
        == []
    )


def test_no_documents_means_no_term_check() -> None:
    text = "The council approved Resolution R-991 for three Nouvel wind swings."
    assert repair_text(text, None) == (text, [])
    assert term_issues(text, None) == []


def test_an_ordinary_capitalised_word_is_not_stripped() -> None:
    text = "Announcements were read at the meeting."
    new, changes = repair_text(text, record())
    assert new == text and changes == []


def test_a_garbled_number_with_the_record_prefix_matches_it() -> None:
    record = load_record(
        {
            "d1p1": Page(
                "Resolution SURA-2 Series 2026\nA Resolution adopting a budget and "
                "appropriating sums of money for the Superior Urban Renewal Authority."
            )
        }
    )
    new, _ = repair_text(
        "The council approved Resolution Sura dash 2 Series 2026, adopting a budget "
        "and appropriating sums for 2027.",
        record,
    )
    assert "Resolution SURA-2, Series 2026" in new


def test_an_ordinary_verb_is_not_taken_for_a_name() -> None:
    text = "Eliminating the vendor fee increased revenue by about $500,000."
    new, changes = repair_text(text, record())
    assert new == text and changes == []


def test_a_bare_garbled_name_takes_the_record_name() -> None:
    new, changes = repair_text("The art purchase covers three Nouvel.", record())
    assert "Nouvel" not in new and "Noblewins" in new
    assert changes


def test_a_weekday_or_a_word_inside_a_longer_name_is_not_a_garble() -> None:
    record = load_record(
        {"d1p1": Page("The Honors Committee met for six Weeks. Nouvel Catering served lunch.")}
    )
    for text in (
        "The State of Superior event was set for Wednesday, Oct. 21.",
        "The council extended a tolling agreement with the Rock Creek Homeowners Association.",
    ):
        assert repair_text(text, record) == (text, [])
        assert term_issues(text, record) == []


ERIE_AGENDA = (
    "D. 2026-229 A Resolution of the Town Council of the Town of Erie Acknowledging the \n"
    "Resignation of Andrew J. Moore as Mayor, Declaring a Mayoral Vacancy"
)


def test_a_word_the_cited_claims_use_is_not_rewritten_as_a_garbled_term() -> None:
    """Boulder, Dec 3 2026: the headline's "Landmark application certificate" is in the
    claims; the record's "Landscape Alteration Certificate" must not replace it."""
    record = load_record(
        {
            "d1p1": Page(
                "Landscape Alteration Certificate was filed. Senior Landscape Architect spoke."
            )
        }
    )
    text = "Landmark application certificate wins unanimous approval."
    claims = ["The landmark application certificate was approved unanimously."]
    new, changes = repair_text(text, record, known=claims)
    assert new == text and changes == []
    # Without the claims the same near spellings still repair a real ASR garble.
    plain, _ = repair_text(text, record)
    assert "Landscape" in plain


def test_a_word_the_transcript_says_in_lower_case_is_not_a_garble() -> None:
    """Boulder, Dec 3 2026: the captions say "landmark" in lower case. Even when the cited
    paraphrase never repeats the word, the record's "Landscape" must not replace it."""
    record = load_record(
        {
            "d1p1": Page(
                "Landscape Alteration Certificate was filed. Senior Landscape Architect spoke."
            )
        }
    )
    text = "Landmark application certificate wins unanimous approval."
    transcript = ["The landmark application certificate was approved unanimously."]
    new, changes = repair_text(
        text, record, known=["The certificate was approved unanimously."], spoken=transcript
    )
    assert new == text and changes == []
    # Without the transcript the same loose match still fires: that is the bug it now stops.
    plain, _ = repair_text(text, record, known=["The certificate was approved unanimously."])
    assert "Landscape" in plain


def test_a_capitalised_word_the_transcript_prints_is_still_a_garble() -> None:
    """Speech-to-text capitalises a mis-heard name ("Nouvel"); the repair still fires."""
    new, changes = repair_text(
        "The art purchase covers three Nouvel.",
        record(),
        spoken=["The art purchase covers three Nouvel."],
    )
    assert "Nouvel" not in new and "Noblewins" in new
    assert changes


def test_protected_claim_words_do_not_stop_a_real_garble_repair() -> None:
    new, changes = repair_text(
        "The art purchase covers three Nouvel.",
        record(),
        known=["The art purchase covers three swings."],
    )
    assert "Nouvel" not in new and "Noblewins" in new
    assert changes


def test_claimed_names_are_not_garbled_record_terms() -> None:
    """Louisville, Dec 13 2026: the claim names Pioneer and Manhattan; the record's Pine and
    Maintain are only near matches, not spellings to enforce."""
    record = load_record({"d1p1": Page("Pine Street. Maintain the road.")})
    text = (
        "The six are three elementary schools, including University Hill and Pioneer, "
        "and three middle schools, including Casey and Manhattan."
    )
    assert [message for _, message in term_issues(text, record)] == [
        "item 'Pioneer' is not the meeting documents' name; use the record's spelling or drop it",
        "item 'Manhattan' is not the meeting documents' name; use the record's spelling or drop it",
    ]
    assert term_issues(text, record, known=[text]) == []


def test_a_middle_initial_does_not_split_the_sentence_that_states_the_act() -> None:
    from civiccast_brief.article.terms import Record
    from civiccast_brief.article.writer import PERSONAL_ACTS

    resigned = next(act for name, act in PERSONAL_ACTS if name == "resigned")
    record = Record(text=ERIE_AGENDA)
    assert record.act_backed("mayor", resigned)
    assert not record.act_backed("treasurer", resigned)


def test_a_middle_initial_does_not_split_a_recusal_sentence() -> None:
    found = load_record({"d1p1": Page("Council Member J. Smith recused himself from item 4.")})
    assert found is not None
    assert found.recusals == ("Council Member J. Smith recused himself from item 4.",)
