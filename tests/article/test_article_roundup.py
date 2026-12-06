"""The weekly roundup built from the meetings' new stories."""

from __future__ import annotations

import json
from pathlib import Path

from civiccast_brief.article.roundup import Story, build, checked_title_headline
from civiccast_brief.article.writer import Article, Paragraph, Section
from civiccast_brief.script.recap import Claim, Recap


def _story(headline: str, paragraphs: list[str], also: str) -> Story:
    claims = tuple(
        Claim(f"c{n:02d}", "", text, f"0:0{n}:00", text) for n, text in enumerate(paragraphs, 1)
    )
    sections = (
        Section(None, tuple(Paragraph(t, (f"c{n:02d}",)) for n, t in enumerate(paragraphs, 1))),
        Section("Also at the meeting", (Paragraph(also, ("c01",)),)),
    )
    return Story(
        Article(headline=headline, dek="A dek.", sections=sections),
        Recap("Superior", "Town Council", "September 28, 2026", "v", claims),
    )


def test_the_roundup_leads_with_the_biggest_news_and_keeps_every_claim() -> None:
    code = _story(
        "Superior adopts the fire code",
        ["The council adopted the fire code.", "The code takes effect in 10 days."],
        "The council approved the consent agenda.",
    )
    resignation = _story(
        "Superior council member resigns",
        ["A council member resigned, citing job conflicts."],
        "The council approved a park contract.",
    )
    article, recap = build([code, resignation])
    assert article.headline == "Superior council member resigns"
    assert article.paragraphs[0].text == "A council member resigned, citing job conflicts."
    headings = [section.heading for section in article.sections]
    assert headings == [None, "Superior adopts the fire code", "Also this week"]
    # Every paragraph cites a claim that the merged recap holds.
    known = {claim.id for claim in recap.claims}
    assert all(set(p.claim_ids) <= known for p in article.paragraphs)
    assert len(recap.claims) == 3


def _roundup() -> tuple[Article, Recap]:
    code = _story(
        "Superior adopts the fire code",
        ["The council adopted the fire code.", "The code takes effect in 10 days."],
        "The council approved the consent agenda.",
    )
    resignation = _story(
        "Superior council member resigns",
        ["A council member resigned, citing job conflicts."],
        "The council approved a park contract.",
    )
    return build([code, resignation])


def test_a_checked_title_is_the_roundups_headline(tmp_path: Path) -> None:
    article, recap = _roundup()
    # The checked title differs from the lead story's headline, so the test can tell them apart.
    title = "Council member resigns citing job conflicts"
    assert title != article.headline
    (tmp_path / "title.json").write_text(
        json.dumps({"title": title, "claim_ids": ["m2-c01"]}) + "\n", encoding="utf-8"
    )
    assert checked_title_headline(recap, tmp_path, article.headline) == title


def test_without_a_title_the_roundup_keeps_the_lead_story_headline(tmp_path: Path) -> None:
    article, recap = _roundup()
    assert checked_title_headline(recap, tmp_path, article.headline) == article.headline


def test_a_title_that_fails_its_check_is_not_used(tmp_path: Path) -> None:
    article, recap = _roundup()
    (tmp_path / "title.json").write_text(
        json.dumps({"title": "A title with no cited claim", "claim_ids": []}) + "\n",
        encoding="utf-8",
    )
    assert checked_title_headline(recap, tmp_path, article.headline) == article.headline


def test_a_title_backed_by_another_claim_list_is_not_the_story_headline(tmp_path: Path) -> None:
    """Boulder, Dec 3 2026: the title was checked against the meetings' recaps (c01), but the
    roundup story is checked against its merged story claims (m1-c01). The title cannot back
    a headline its own evidence does not hold, so the lead story's headline is kept."""
    from civiccast_brief.article.__main__ import main
    from civiccast_brief.article.writer import save_article
    from civiccast_brief.script.recap import save_recap

    code = _story(
        "Superior adopts the fire code",
        ["The council adopted the fire code."],
        "The council approved the consent agenda.",
    )
    resignation = _story(
        "Superior council member resigns",
        ["A council member resigned, citing job conflicts."],
        "The council approved a park contract.",
    )
    story_paths = []
    for number, story in enumerate((code, resignation), 1):
        folder = tmp_path / f"story{number}"
        folder.mkdir()
        save_recap(story.recap, folder / "story-recap.json")
        path, _md = save_article(story.recap, story.article, folder / "article.json")
        story_paths.append(path)
    # The title was written against this meeting recap, where the claim id is "c01".
    base = Recap(
        "Superior",
        "Town Council",
        "September 28, 2026",
        "roundup",
        (
            Claim(
                "c01",
                "",
                "A council member resigned, citing job conflicts.",
                "0:01:00",
                "A council member resigned, citing job conflicts.",
            ),
        ),
    )
    save_recap(base, tmp_path / "recap.json")
    (tmp_path / "title.json").write_text(
        json.dumps({"title": "Council member resigns citing job conflicts", "claim_ids": ["c01"]})
        + "\n",
        encoding="utf-8",
    )
    out = tmp_path / "roundup" / "article"
    argv = ["from-stories", "--recap", str(tmp_path / "recap.json"), "--out", str(out)]
    for path in story_paths:
        argv += ["--story", str(path)]
    assert main(argv) == 0
    headline = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))["headline"]
    assert headline != "Council member resigns citing job conflicts"
    assert headline in {code.article.headline, resignation.article.headline}


def test_an_empty_week_cannot_make_a_roundup() -> None:
    try:
        build([])
    except ValueError as exc:
        assert "at least one" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("an empty roundup must be refused")


def test_a_bare_result_claim_gives_no_news_headline_issue() -> None:
    from civiccast_brief.article.title import Title, check_title

    recap = Recap(
        city="Superior",
        body="Town Council",
        meeting_date="November 3, 2026",
        video_id="roundup",
        claims=(
            Claim(
                "m1-c01",
                "Water rates",
                "[November 3, 2026 meeting] The item carried unanimously.",
                "0:05:00",
                "carried",
            ),
        ),
    )
    issues = check_title(recap, Title("Council carries water rates", ("m1-c01",)))
    assert "news_headline" not in {issue.code for issue in issues}
