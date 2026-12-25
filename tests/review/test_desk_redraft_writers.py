"""Redraft on the real desk: the story and script writers, given the editor's note."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from civiccast_brief.article import ground
from civiccast_brief.review import cli, desk
from civiccast_brief.review.store import ReviewError, ReviewStore
from civiccast_brief.review.writers import desk_writer, find_folder
from civiccast_brief.script.recap import Claim, Recap, save_recap

RECAP = Recap(
    city="Longmont",
    body="City Council",
    meeting_date="October 20, 2026",
    video_id="uHFuCfd5MVQ",
    claims=(
        Claim(
            id="c01",
            topic="Annexation",
            text="The council approved the 8513 St. Vrain Road annexation 6-1.",
            timestamp="1:02:03",
            quote="the motion carries six to one",
        ),
        Claim(
            id="c02",
            topic="Public comment",
            text="A speaker asked the council to keep the Sunset pool open.",
            timestamp="0:10:00",
            quote="please keep Sunset pool open",
        ),
    ),
)

OLD_STORY = {
    "headline": "Speaker asks council to keep Sunset pool open",
    "dek": "",
    "sections": [
        {
            "heading": None,
            "paragraphs": [
                {
                    "text": "A speaker asked the council to keep the Sunset pool open.",
                    "cites": ["c02"],
                }
            ],
        }
    ],
    "votes": [],
    "quotes": [],
    "topics": [],
}


def story(*paragraphs: tuple[str, list[str]], headline: str) -> str:
    return json.dumps(
        {
            "headline": headline,
            "dek": "",
            "sections": [
                {"heading": None, "paragraphs": [{"text": t, "cites": c} for t, c in paragraphs]}
            ],
            "votes": [],
            "quotes": [],
            "topics": [],
        }
    )


OLD_REPORT = "CHECK RESULT: PASS Article: 1 sections, 1 paragraphs (the old draft's report)"

GOOD = ("The council approved the 8513 St. Vrain Road annexation 6-1.", ["c01"])
NEW_NUMBER = ("The annexation covers 40 acres.", ["c01"])


@pytest.fixture
def work(tmp_path):
    folder = tmp_path / "work" / "2026-10-20-city-council-uhfucfd5mvq"
    folder.mkdir(parents=True)
    save_recap(RECAP, folder / "recap.json")
    return tmp_path / "work"


def stage_story(db, city):
    return desk.stage_item(
        db,
        kind="article",
        meeting_id=RECAP.video_id,
        title=OLD_STORY["headline"],
        meeting_date="2026-10-20",
        body="City Council",
        checks_passed=True,
        checks_note=OLD_REPORT,
        article=OLD_STORY,
    )


def stand_in(answers):
    prompts: list[tuple[str, str, str]] = []

    def complete_for(task, body):
        def complete(prompt):
            prompts.append((task, body, prompt))
            return answers[len(prompts) - 1]

        return complete

    return prompts, complete_for


pytestmark = pytest.mark.usefixtures("agreeing_reader")


def test_redraft_writes_the_story_again_with_the_editors_note(work, tmp_path) -> None:
    db, city = tmp_path / "desk.db", tmp_path / "city"
    city.mkdir()
    item = stage_story(db, city)
    prompts, complete_for = stand_in([story(GOOD, headline="Council approves annexation 6-1")])
    writer = desk_writer(work, complete_for=complete_for)

    desk.redraft(ReviewStore(db), item.id, "Lead with the annexation vote.", writer)

    task, body, prompt = prompts[0]
    assert (task, body) == ("article", "City Council")
    assert "Lead with the annexation vote." in prompt
    assert OLD_STORY["headline"] in prompt  # the writer sees the draft it is changing
    after = ReviewStore(db).get_item(item.id)
    assert after.article["headline"] == "Council approves annexation 6-1"
    assert after.checks_passed is True
    assert after.status == "review"
    # The desk shows the new draft's report, not the old one's.
    assert after.checks_note != OLD_REPORT and "CHECK RESULT: PASS" in after.checks_note


def test_a_redraft_that_adds_a_fact_is_rewritten_once_then_cut_to_what_the_claims_back(
    work, tmp_path
) -> None:
    db, city = tmp_path / "desk.db", tmp_path / "city"
    city.mkdir()
    item = stage_story(db, city)
    bad = story(GOOD, NEW_NUMBER, headline="Council approves annexation 6-1")
    prompts, complete_for = stand_in([bad, bad])

    desk.redraft(
        ReviewStore(db), item.id, "Add the size.", desk_writer(work, complete_for=complete_for)
    )

    assert len(prompts) == 2
    assert "40" in prompts[1][2] and "Add the size." in prompts[1][2]
    after = ReviewStore(db).get_item(item.id)
    texts = [p["text"] for s in after.article["sections"] for p in s["paragraphs"]]
    assert texts == [GOOD[0]]
    assert after.checks_passed is True


def test_an_episode_redraft_writes_the_script_again_with_the_note(work, tmp_path) -> None:
    db, city = tmp_path / "desk.db", tmp_path / "city"
    city.mkdir()
    item = desk.stage_item(
        db,
        kind="episode",
        meeting_id=RECAP.video_id,
        title="City Council",
        meeting_date="2026-10-20",
        body="City Council",
        checks_passed=True,
        speakers={},
        recap="R",
        script="[S1] The old opening.\n",
    )
    answer = "\n".join(
        json.dumps(line)
        for line in [
            {"speaker": "CHAPTER", "text": "Annexation", "claim_ids": ["c01"]},
            {"speaker": "S1", "text": GOOD[0], "claim_ids": ["c01"]},
        ]
    )
    prompts, complete_for = stand_in([answer, answer])

    desk.redraft(
        ReviewStore(db),
        item.id,
        "Start with the vote.",
        desk_writer(work, complete_for=complete_for),
    )

    assert prompts[0][0] == "script"
    assert "Start with the vote." in prompts[0][2] and "The old opening." in prompts[0][2]
    after = ReviewStore(db).get_item(item.id)
    assert after.script == f"[CHAPTER Annexation]\n[S1] {GOOD[0]}\n"
    assert after.checks_passed is False  # no intro or outro: the script check says so


def test_an_item_with_no_run_folder_is_named_in_the_error(tmp_path) -> None:
    db, city = tmp_path / "desk.db", tmp_path / "city"
    city.mkdir()
    (tmp_path / "work").mkdir()
    item = stage_story(db, city)
    writer = desk_writer(tmp_path / "work", complete_for=stand_in([])[1])
    with pytest.raises(ReviewError, match="uHFuCfd5MVQ"):
        desk.redraft(ReviewStore(db), item.id, "Shorter.", writer)


def test_serve_connects_the_writers_when_given_the_weekly_work_folder(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(cli, "serve", lambda app, port: seen.update(w=app.state.desk.writer))
    city, work = tmp_path / "city", tmp_path / "work"
    city.mkdir()
    work.mkdir()
    base = ["serve", "--db", str(tmp_path / "d.db"), "--city", str(city)]
    assert cli.main(base) == 0
    assert seen["w"] is None
    assert cli.main([*base, "--work", str(work)]) == 0
    assert seen["w"] is not None
    assert cli.main([*base, "--work", str(tmp_path / "none")]) == 1


def test_an_editors_own_save_drops_the_old_drafts_check_report(tmp_path) -> None:
    db, city = tmp_path / "desk.db", tmp_path / "city"
    city.mkdir()
    item = stage_story(db, city)
    edited = json.loads(story(GOOD, headline="Council approves annexation"))

    ReviewStore(db).update_content(item.id, article=edited)

    after = ReviewStore(db).get_item(item.id)
    assert after.checks_passed is None and after.checks_note == ""


def test_a_redraft_uses_the_run_folder_the_weekly_state_names(tmp_path) -> None:
    # After a redo the earlier run folder is still there, with the earlier recap.
    work = tmp_path / "work"
    for name, topic in (("2026-10-20-council", "Old"), ("redo/2026-10-20-council-1", "New")):
        (work / name).mkdir(parents=True)
        claims = (replace(RECAP.claims[0], topic=topic),)
        save_recap(replace(RECAP, claims=claims), work / name / "recap.json")
    item = SimpleNamespace(meeting_id=RECAP.video_id)
    assert find_folder(work, item)[1].claims[0].topic == "Old"

    # A path relative to where the weekly run was started.
    entry = {"status": "done", "folder": str(Path("runs/weekly/redo/2026-10-20-council-1"))}
    state = {"format": 1, "meetings": {"youtube:x": entry}, "roundups": {}}
    (work / "weekly-state.json").write_text(json.dumps(state), encoding="utf-8")
    folder, recap = find_folder(work, item)
    assert folder == work / "redo" / "2026-10-20-council-1"
    assert recap.claims[0].topic == "New"


# ---------------------------------------------------------------- the second reader

POOL = "A speaker asked the council to keep the Sunset pool open."
HEADLINE = "Council approves annexation 6-1"


def _redrafted(work, monkeypatch, refuse: dict[str, str], *paragraphs, headline=HEADLINE):
    """A story redraft whose second reader finds the ``refuse`` lines so, and backs the rest."""
    seen: list[ground.Block] = []

    def read(blocks, _record, _complete, **_options):
        seen.extend(blocks)
        return [
            ground.Line(
                b.where,
                x,
                refuse.get(x, "supported"),
                "",
                "not so" if x in refuse else "",
                b.context,
            )
            for b in blocks
            for x in b.lines
        ]

    monkeypatch.setattr(ground, "check_claims", read)
    draft = story(*paragraphs, headline=headline)
    prompts, complete_for = stand_in([draft, draft])
    item = SimpleNamespace(meeting_id=RECAP.video_id, kind="article", script="", article=OLD_STORY)
    made = desk_writer(work, complete_for=complete_for)(item, "Again.")
    texts = [p["text"] for s in made["article"]["sections"] for p in s["paragraphs"]]
    return made, texts, prompts, seen


def test_a_story_redraft_is_read_against_the_record_and_cut_to_it(work, monkeypatch) -> None:
    made, texts, prompts, seen = _redrafted(
        work, monkeypatch, {POOL: "wrong"}, GOOD, (POOL, ["c02"])
    )
    assert len(prompts) == 2
    assert f"The story says: {POOL}" in prompts[1][2]
    assert (texts, made["checks_passed"]) == ([GOOD[0]], True)
    assert any(block.sources == ("0:10:00",) for block in seen)


def test_a_story_redraft_with_a_refused_headline_never_says_checks_passed(
    work, monkeypatch
) -> None:
    made, _, _, _ = _redrafted(work, monkeypatch, {HEADLINE: "wrong"}, GOOD)
    assert made["checks_passed"] is False
    assert "against the meeting record" in made["checks_note"]


def test_a_story_redraft_that_could_not_be_checked_never_says_checks_passed(
    work, monkeypatch
) -> None:
    made, texts, prompts, _ = _redrafted(work, monkeypatch, {GOOD[0]: "unchecked"}, GOOD)
    assert len(prompts) == 1
    assert texts == [GOOD[0]]
    assert made["checks_passed"] is False
    assert "could not be checked against the meeting record" in made["checks_note"]


def test_a_roundup_story_redraft_is_read_against_each_paragraphs_own_meeting(
    tmp_path, monkeypatch
) -> None:
    folder = tmp_path / "work" / "2026-11-10-roundup"
    paths = []
    for n in (1, 2):
        path = tmp_path / f"m{n}" / "recap.json"
        path.parent.mkdir()
        save_recap(replace(RECAP, meeting_date=f"October {n}, 2026"), path)
        paths.append(str(path))
    folder.mkdir(parents=True)
    claims = (replace(RECAP.claims[0], id="m1-c01"), replace(RECAP.claims[1], id="m2-c02"))
    days = "October 1, 2026 and October 2, 2026"
    roundup = replace(RECAP, video_id="roundup", meeting_date=days, claims=claims)
    save_recap(roundup, folder / "recap.json")
    (folder / "roundup-meetings.json").write_text(json.dumps(paths), "utf-8")
    headers = {}

    def read(blocks, record, _complete, **_options):
        headers.update({x: record.header for b in blocks for x in b.lines})
        return [
            ground.Line(b.where, x, "supported", "p", context=b.context)
            for b in blocks
            for x in b.lines
        ]

    monkeypatch.setattr(ground, "check_claims", read)
    draft = story((GOOD[0], ["m1-c01"]), (POOL, ["m2-c02"]), headline=HEADLINE)
    item = SimpleNamespace(
        meeting_id=f"roundup {days}", kind="article", script="", article=OLD_STORY
    )
    made = desk_writer(tmp_path / "work", complete_for=stand_in([draft, draft])[1])(item, "Again.")
    assert "October 1, 2026" in headers[GOOD[0]] and "October 2" not in headers[GOOD[0]]
    assert "October 2, 2026" in headers[POOL] and "October 1," not in headers[POOL]
    assert made["article"]["headline"] == HEADLINE
