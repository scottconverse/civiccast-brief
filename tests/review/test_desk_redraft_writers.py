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
from civiccast_brief.script.recap import Claim, Recap, load_recap, save_recap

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


def test_a_redraft_of_a_story_script_uses_the_desks_story_and_not_the_recap(work, tmp_path):
    db = tmp_path / "desk.db"
    folder = work / "2026-10-20-city-council-uhfucfd5mvq"
    line = {"speaker": "S1", "text": "Old.", "claim_ids": ["p01-1"]}
    (folder / "script.json").write_text(json.dumps([line]), encoding="utf-8")
    story_item = stage_story(db, tmp_path)
    item = desk.stage_item(
        *(db,), kind="episode", meeting_id=RECAP.video_id, title="t", meeting_date="2026-10-20",
        body="City Council", checks_passed=True, recap="R", script="[S1] Old.\n",
    )  # fmt: skip
    new = {"text": "A speaker asked the council to keep the pool open.", "claim_ids": ["p01-1"]}
    answer = json.dumps({"speaker": "S1", **new})
    prompts, complete_for = stand_in([answer, answer])
    writer = desk_writer(work, complete_for=complete_for, db=db)

    desk.redraft(ReviewStore(db), item.id, "Shorter.", writer)

    assert "Sunset pool" in prompts[0][2]
    assert "8513" not in prompts[0][2]  # in the recap only
    after = ReviewStore(db).get_item(item.id)
    assert after.script.endswith("keep the pool open.\n") and "p01-1" not in after.checks_note
    ReviewStore(db).kill(story_item.id)
    with pytest.raises(ReviewError, match="killed"):
        desk.redraft(ReviewStore(db), item.id, "Shorter.", writer)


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
    item = SimpleNamespace(meeting_id=RECAP.video_id, kind="article")
    assert find_folder(work, item)[1].claims[0].topic == "Old"

    # A path relative to where the weekly run was started.
    entry = {"status": "done", "folder": str(Path("runs/weekly/redo/2026-10-20-council-1"))}
    state = {"format": 1, "meetings": {"youtube:x": entry}, "roundups": {}}
    (work / "weekly-state.json").write_text(json.dumps(state), encoding="utf-8")
    folder, recap = find_folder(work, item)
    assert folder == work / "redo" / "2026-10-20-council-1"
    assert recap.claims[0].topic == "New"

    # A redo without --audio made a new story only: the script is still the earlier run's.
    entry["episode_folder"] = str(Path("runs/weekly/2026-10-20-council"))
    (work / "weekly-state.json").write_text(json.dumps(state), encoding="utf-8")
    assert find_folder(work, item)[1].claims[0].topic == "New"
    item.kind = "episode"
    assert find_folder(work, item)[1].claims[0].topic == "Old"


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


def test_a_redraft_cut_to_too_little_never_says_checks_passed(work, monkeypatch) -> None:
    more = "The council approved the annexation."
    refuse = {POOL: "wrong", more: "wrong"}
    made, texts, _, _ = _redrafted(
        work, monkeypatch, refuse, GOOD, (POOL, ["c02"]), (more, ["c01"])
    )
    assert texts == [GOOD[0]]
    assert made["checks_passed"] is False
    assert "too little is left to print" in made["checks_note"]


def test_a_redraft_cut_off_from_its_headline_never_says_checks_passed(work, monkeypatch) -> None:
    headline = "Council approves annexation 6-1 and hears plea for Sunset pool"
    made, _, _, _ = _redrafted(
        work, monkeypatch, {POOL: "wrong"}, GOOD, (POOL, ["c02"]), headline=headline
    )
    assert made["checks_passed"] is False
    assert "the repair dropped what it is about" in made["checks_note"]


# ---------------------------------------------------------------- the evidence of a redraft


OLD_LINE = "The mayor opened the meeting."


@pytest.fixture
def published(work, tmp_path):
    """A skill story on the desk and in its run folder, redrafted and published by a person."""
    from civiccast_brief.episode.build import assemble_story
    from civiccast_brief.review.export import export_published

    folder = find_folder(work, SimpleNamespace(meeting_id=RECAP.video_id, kind="article"))[0]
    (folder / "transcript.json").write_text(
        json.dumps({"video_id": RECAP.video_id, "segments": []}), "utf-8"
    )
    old = json.loads(story((OLD_LINE, ["s01"]), headline="Old story"))
    own = replace(RECAP, claims=(Claim("s01", "", OLD_LINE, "0:01:00", "call to order"),))
    save_recap(own, folder / "story-recap.json")
    (folder / "article.json").write_text(json.dumps(old), "utf-8")
    db = tmp_path / "desk.db"
    staged = desk.stage_item(
        db,
        kind="article",
        meeting_id=RECAP.video_id,
        title="Old story",
        meeting_date=RECAP.meeting_date,
        body=RECAP.body,
        checks_passed=True,
        article=old,
    )

    def redraft(*paragraphs, votes=()) -> None:
        draft = json.loads(story(*paragraphs, headline=HEADLINE)) | {"votes": list(votes)}
        writer = desk_writer(work, complete_for=stand_in([json.dumps(draft)] * 2)[1])
        with ReviewStore(db) as store:
            desk.redraft(store, staged.id, "Again.", writer)
            store.publish(staged.id)

    def edit(change) -> None:
        with ReviewStore(db) as store:
            article = store.get_item(staged.id).article
            change(article)
            store.update_content(staged.id, article=article)
            store.publish(staged.id)

    def build() -> tuple[list[str], list[list[str]]]:
        """The claims the site file lists, and the ones each paragraph cites."""
        export_published(db, tmp_path / "out")
        [meta] = (tmp_path / "out").rglob("item.json")
        made = assemble_story(
            article_dir=meta.parent,
            meeting_dir=folder,
            city_slug="longmont",
            published="2026-12-25T00:00:00+00:00",
        )
        claims = [claim["text"] for claim in made["recap"]["claims"]]
        rows = [p for s in made["article"]["sections"] for p in s["paragraphs"]]
        return claims, [[claims[c["claim"]] for c in p["cites"]] for p in rows]

    return SimpleNamespace(folder=folder, redraft=redraft, edit=edit, build=build)


ANNEXED = RECAP.claims[0].text
VOTE = {"motion": "Annexation", "result": "approved", "tally": "6-1", "claim_id": "c01"}


def test_a_published_redraft_is_built_with_its_own_evidence(published) -> None:
    published.redraft(GOOD, votes=[VOTE])
    assert published.build() == ([ANNEXED], [[ANNEXED]])
    # A later run of the meeting has other claims under the same ids.
    other = replace(RECAP, claims=(replace(RECAP.claims[0], text="Another run's claim."),))
    save_recap(other, published.folder / "recap.json")
    assert published.build() == ([ANNEXED], [[ANNEXED]])


def test_an_edit_of_a_redraft_keeps_the_redrafts_evidence(published) -> None:
    published.redraft(GOOD, (POOL, ["c02"]))
    save_recap(replace(RECAP, claims=()), published.folder / "recap.json")

    def fix(article) -> None:
        del article["sections"][0]["paragraphs"][1]
        article["headline"] = "Fixed"

    published.edit(fix)
    assert published.build() == ([ANNEXED], [[ANNEXED]])


def test_an_edit_of_the_runs_own_story_keeps_its_evidence(published) -> None:
    published.edit(
        lambda a: a["sections"][0]["paragraphs"][0].update(text="Mayor opened the meeting.")
    )
    assert published.build() == ([OLD_LINE], [[OLD_LINE]])


LONG_LINE = (
    "Larsen told the Nederland Board of Trustees meeting that room would have to be found in the "
    "general, wastewater and water treatment funds. The board took no vote on the purchase at the "
    "regular meeting."
)


def test_one_changed_word_in_a_long_paragraph_keeps_its_source(published) -> None:
    ran = json.loads(story((LONG_LINE, ["s01"]), headline="Old story"))
    (published.folder / "article.json").write_text(json.dumps(ran), "utf-8")
    edited = LONG_LINE.replace("Larsen", "changed")
    published.edit(lambda a: a["sections"][0]["paragraphs"][0].update(text=edited))
    assert published.build() == ([OLD_LINE], [[OLD_LINE]])


def test_the_runs_story_a_person_published_keeps_every_fact_of_the_run(published) -> None:
    """Longmont's roundup of Nov 17 2026: facts the text does not cite were on its page, and a
    topic page rested on them."""
    spare = Claim("s02", "", "The board meets again in May.", "0:09:00", "in May")
    path = published.folder / "story-recap.json"
    run = load_recap(path)
    save_recap(replace(run, claims=(*run.claims, spare, RECAP.claims[0])), path)
    published.edit(lambda a: a.update(headline="Old story, by a person"))
    facts = [OLD_LINE, spare.text, ANNEXED]
    assert published.build() == (facts, [[OLD_LINE]])

    # A paragraph added by hand, on a fact of the meeting.
    more = {"text": ANNEXED, "claim_ids": [RECAP.claims[0].id]}
    published.edit(lambda a: a["sections"][0]["paragraphs"].append(more))
    assert published.build() == (facts, [[OLD_LINE], [ANNEXED]])


def test_a_source_added_to_a_paragraph_of_the_run_is_the_runs(published) -> None:
    """Longmont, Nov 17 2026: m5-c08 was one fact in the roundup and another in its recap, and
    the page would have shown the recap's."""
    path = published.folder / "story-recap.json"
    run = load_recap(path)
    named = Claim(RECAP.claims[0].id, "", "Mayor Lee opened the meeting.", "0:01:05", "I am Lee")
    save_recap(replace(run, claims=(*run.claims, named)), path)
    published.edit(lambda a: a["sections"][0]["paragraphs"][0]["cites"].append(named.id))
    assert published.build() == ([OLD_LINE, named.text], [[OLD_LINE, named.text]])


def test_a_story_that_published_itself_is_built_again_as_it_was(published) -> None:
    """Superior and a roundup, Dec 2026: the run folder's story had changed since."""
    new = json.loads(story(("Trustees hired a town engineer.", ["s02"]), headline="New"))
    (published.folder / "article.json").write_text(json.dumps(new), "utf-8")
    assert published.build() == ([OLD_LINE], [[OLD_LINE]])


def test_a_text_never_gets_the_claims_of_another_story_and_still_builds(published) -> None:
    published.edit(lambda a: a.update(headline="Edited", votes=[{**VOTE, "claim_id": "s01"}]))
    # The run was made again: its new story has other claims under the same ids.
    new = json.loads(story(("Trustees hired a town engineer.", ["s01"]), headline="New"))
    (published.folder / "article.json").write_text(json.dumps(new), "utf-8")
    hired = Claim("s01", "", "Trustees hired a town engineer.", "0:09:00", "hired")
    save_recap(replace(RECAP, claims=(hired,)), published.folder / "story-recap.json")
    assert published.build() == ([], [[]])


def test_an_export_drops_the_evidence_of_an_earlier_text(published, tmp_path) -> None:
    published.redraft(GOOD)
    published.build()
    [saved] = (tmp_path / "out").rglob("story-recap.json")
    assert saved.with_name("story-check.json").is_file()
    from civiccast_brief.review.export import _write_item

    with ReviewStore(tmp_path / "desk.db") as store:
        [item] = store.list_items()
    _write_item(saved.parent.parent, saved.parent.name, item)
    assert not saved.exists() and not saved.with_name("story-check.json").exists()


@pytest.mark.parametrize("killed", [False, True])
def test_a_story_draft_whose_script_file_is_gone_is_never_redrafted_from_the_recap(
    work, tmp_path, killed
):
    """A failed rewrite after a story edit leaves no script.json in the run folder."""
    db = tmp_path / "desk.db"
    story_item = stage_story(db, tmp_path)
    item = desk.stage_item(
        *(db,), kind="episode", meeting_id=RECAP.video_id, title="t", meeting_date="2026-10-20",
        body="City Council", checks_passed=True, recap="R", script="[S1] Old.\n",
        story_hash="the story before the edit",
    )  # fmt: skip
    new = {"text": "A speaker asked the council to keep the pool open.", "claim_ids": ["p01-1"]}
    answer = json.dumps({"speaker": "S1", **new})
    prompts, complete_for = stand_in([answer, answer])
    writer = desk_writer(work, complete_for=complete_for, db=db)
    store = ReviewStore(db)
    if killed:
        store.kill(story_item.id)
        with pytest.raises(ReviewError, match="killed"):
            desk.redraft(store, item.id, "Shorter.", writer)
        assert prompts == []
        return
    desk.redraft(store, item.id, "Shorter.", writer)
    assert "Sunset pool" in prompts[0][2] and "8513" not in prompts[0][2]
    assert store.script_story(item.id) == store.get_item(story_item.id).content_hash
