"""The second reader: a skill story prints only what the meeting's own record says."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from civiccast_brief.article import ground, skill
from civiccast_brief.article.__main__ import main
from civiccast_brief.article.ground import Block, MeetingRecord, check_claims, evidence_for
from civiccast_brief.article.ground import second_reader as real_second_reader
from civiccast_brief.article.writer import (
    Article,
    DocPage,
    Paragraph,
    Section,
    load_article,
    news_value,
    printed_parts,
)
from civiccast_brief.episode.build import assemble_story, site_claims
from civiccast_brief.review.export import export_published
from civiccast_brief.review.store import ReviewStore
from civiccast_brief.script import llm
from civiccast_brief.script.llm import ModelCutOff, ModelTimeout, ModelUnreachable
from civiccast_brief.script.recap import Claim, Recap, load_recap, save_recap
from civiccast_brief.site.model import _load_story
from civiccast_brief.weekly.find import Found

CAPTIONS = [
    (0, "good evening and welcome to the meeting of the city council"),
    (600, "the motion to rezone the frontier avenue property carries six to one"),
    (1200, "we thank the parks crew for planting forty trees on main street"),
    (4000, "the second reading of the frontier avenue rezoning is set for january"),
]
REZONE = "The council voted 6 to 1 to rezone the Frontier Avenue property."
TREES = "The parks crew planted 40 trees on Main Street."
THEFT = "The council voted 7-0 to fire the city manager for theft."

#: What the record says about each line a test prints: (verdict, proof, problem).
FACTS = {
    REZONE: ("supported", "rezone the frontier avenue property carries six to one", ""),
    TREES: ("supported", "the parks crew for planting forty trees", ""),
    "Council rezones Frontier Avenue property": (
        "supported",
        "motion to rezone the frontier avenue property carries",
        "",
    ),
    "The vote was 6 to 1.": ("supported", "property carries six to one", ""),
}


def _asked(prompt: str) -> list[tuple[int, str]]:
    rows = json.loads(prompt.split("\nROWS\n", 1)[1])
    return [(line["index"], line["line"]) for row in rows for line in row["lines"]]


class Reader:
    """A second reader that knows ``FACTS`` and calls everything else missing."""

    def __init__(self, facts=FACTS):
        self.facts, self.prompts = facts, []

    def __call__(self, prompt: str):
        self.prompts.append(prompt)
        rows = []
        for index, line in _asked(prompt):
            verdict, proof, problem = self.facts.get(line, ("missing", "", "not in the record"))
            rows.append({"index": index, "verdict": verdict, "proof": proof, "problem": problem})
        return json.dumps({"rows": rows}), None


def _story(headline: str, dek: str, *paragraphs: str, claims: list[str] | None = None) -> str:
    body = "\n\n".join(paragraphs)
    entries = "\n\n".join(
        f"Claim: {c}\nSource (primary record): City Council captions, 0:10:00. Supplied."
        for c in (paragraphs if claims is None else claims)
    )
    return (
        f"{headline}\n\n{dek}\n\n{body}\n\nCLAIMS AND SOURCES\n\n{entries}\n\n"
        "EDITOR FILE: NOT FOR PUBLICATION\n\nCheck 1.\n"
    )


GOOD_TOP = ("Council rezones Frontier Avenue property", "The vote was 6 to 1.")


class Desk:
    """One meeting folder, with the writer's drafts and the second reader both faked."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        self.folder, self.patch = tmp_path, monkeypatch
        self.recap, self.out = tmp_path / "recap.json", tmp_path / "article"
        self.db = tmp_path / "desk.db"
        self.feedback: list[str] = []
        save_recap(Recap("Boulder", "City Council", "November 12, 2026", "v", ()), self.recap)
        blank = {"turn_start": False}
        segments = [{**blank, "start": at, "end": at + 5, "text": text} for at, text in CAPTIONS]
        (tmp_path / "transcript.json").write_text(
            json.dumps({"video_id": "v", "title": "Council", "segments": segments}), "utf-8"
        )

    def write(self, reader, *drafts: str) -> int:
        left = list(drafts)

        def run_skill(**kwargs):
            self.feedback.append(kwargs["feedback"])
            story = skill.parse_skill_story(left.pop(0) if len(left) > 1 else left[0])
            return skill.SkillRun(True, self.folder / "skill", story=story)

        self.patch.setattr(skill, "run_skill", run_skill)
        self.read_by(reader)
        return main(["skill", "--recap", str(self.recap), "--out", str(self.out)])

    def read_by(self, reader) -> None:
        self.patch.setattr(ground, "second_reader", lambda _body="": reader)

    def stage(self, *extra: str):
        argv = ["stage", "--db", str(self.db), "--recap", str(self.recap)]
        argv += ["--article", str(self.out.with_suffix(".json")), "--require-published", *extra]
        main(argv)
        with ReviewStore(self.db) as store:
            [item] = store.list_items()
        return item

    def texts(self) -> list[str]:
        return [p.text for p in load_article(self.out.with_suffix(".json")).paragraphs]

    def check(self) -> dict:
        return json.loads((self.folder / "story-check.json").read_text("utf-8"))


@pytest.fixture
def desk(tmp_path, monkeypatch) -> Desk:
    return Desk(tmp_path, monkeypatch)


# ---------------------------------------------------------------- the story


def test_a_story_that_backs_an_invented_firing_with_its_own_claim_is_refused(desk) -> None:
    draft = _story("Council fires city manager for theft", "The vote was 7-0.", THEFT)
    assert desk.write(Reader(), draft) == 1
    assert THEFT in desk.feedback[1], "the second draft is told the exact problem"
    item = desk.stage()
    assert item.status == "held"
    assert "not in the record" in item.note
    recap = load_recap(desk.folder / "story-recap.json")
    assert recap.claims == ()


def test_a_good_story_passes_and_its_evidence_is_the_records_words(desk) -> None:
    assert desk.write(Reader(), _story(*GOOD_TOP, REZONE, TREES)) == 0
    assert desk.stage().status == "published"
    claims = load_recap(desk.folder / "story-recap.json").claims
    assert [(c.text, c.quote) for c in claims] == [(t, FACTS[t][1]) for t in (REZONE, TREES)]
    saved = {line["text"]: line for line in desk.check()["lines"]}
    assert saved[TREES]["proof"] == FACTS[TREES][1]


def test_a_flipped_tally_in_a_later_paragraph_is_dropped(desk) -> None:
    flipped = "The council voted 1 to 6 on the Frontier Avenue rezoning."
    proof = "property carries six to one"
    reader = Reader({**FACTS, flipped: ("wrong", proof, "the tally was 6 to 1")})
    assert desk.write(reader, _story(*GOOD_TOP, REZONE, flipped)) == 0
    assert desk.texts() == [REZONE]
    assert "the tally was 6 to 1" in desk.feedback[1]


def test_a_paragraph_no_claim_covers_is_read_itself(desk) -> None:
    draft = _story(*GOOD_TOP, REZONE, THEFT, claims=[REZONE])
    assert desk.write(Reader(), draft) == 0
    assert desk.texts() == [REZONE]


@pytest.mark.parametrize(
    ("headline", "dek", "lead"),
    [
        ("Council fires manager", GOOD_TOP[1], REZONE),
        (GOOD_TOP[0], "The manager stole money.", REZONE),
        (*GOOD_TOP, f"{REZONE} The manager stole money."),
    ],
)
def test_an_unbacked_headline_dek_or_lead_holds_the_story(desk, headline, dek, lead) -> None:
    assert desk.write(Reader(), _story(headline, dek, lead, TREES)) == 1
    assert desk.stage().status == "held"
    assert desk.stage("--recheck", "--repair").status == "held"


# ---------------------------------------------------------------- the model is down


def _down(_prompt):
    raise ModelUnreachable("model server unreachable")


def test_an_outage_holds_the_story_as_unchecked_and_a_later_recheck_publishes_it(desk) -> None:
    assert desk.write(_down, _story(*GOOD_TOP, REZONE, TREES)) == 1
    assert len(desk.feedback) == 1, "no second draft is written for an outage"
    item = desk.stage("--repair")
    assert item.status == "held"
    assert "could not be checked" in item.note
    assert "model server unreachable" in item.note
    assert desk.texts() == [REZONE, TREES], "nothing is dropped for an outage"

    desk.read_by(Reader())
    assert desk.stage("--recheck", "--repair").status == "published"
    assert load_recap(desk.folder / "story-recap.json").claims[0].quote == FACTS[REZONE][1]


def test_a_story_saved_before_the_check_existed_is_read_before_it_is_published(desk) -> None:
    desk.write(Reader(), _story(*GOOD_TOP, REZONE, THEFT, claims=[REZONE]))
    data = json.loads(desk.out.with_suffix(".json").read_text("utf-8"))
    data["sections"][0]["paragraphs"].append({"text": THEFT, "cites": ["s01"]})
    desk.out.with_suffix(".json").write_text(json.dumps(data), "utf-8")
    (desk.folder / "story-check.json").unlink()
    assert desk.stage().status == "published"
    assert desk.texts() == [REZONE]


def test_a_settled_story_is_not_read_again_at_the_stage_step(desk) -> None:
    desk.write(Reader(), _story(*GOOD_TOP, REZONE))
    desk.read_by(_down)
    assert desk.stage().status == "published"


def test_a_saved_story_file_goes_through_the_same_check(desk) -> None:
    path = desk.folder / "saved.txt"
    path.write_text(_story("Council fires manager", "It was 7-0.", THEFT), "utf-8")
    desk.read_by(Reader())
    argv = ["skill", "--recap", str(desk.recap), "--out", str(desk.out), "--story", str(path)]
    assert main(argv) == 1


# ---------------------------------------------------------------- the reading


RECORD = MeetingRecord(
    header="Boulder City Council meeting, November 12, 2026",
    date="November 12, 2026",
    captions=tuple((float(at), text) for at, text in CAPTIONS),
)


def _verdicts(reader, *lines: str, record=RECORD) -> list[str]:
    return [found.verdict for found in check_claims([Block("lead", lines)], record, reader)]


def test_a_proof_the_record_does_not_hold_is_not_support() -> None:
    invented = Reader({THEFT: ("supported", "the manager is fired for theft", "")})
    assert _verdicts(invented, THEFT) == [ground.UNPROVEN]


def test_a_proof_cannot_run_across_a_cut_or_quote_a_label() -> None:
    page = DocPage("d1p1", "packet", "u", 1, "alpha beta gamma. " + "x " * 30_000 + "omega.")
    record = MeetingRecord(pages={"d1p1": page})
    for proof in ("PART OF THE RECORD LEFT OUT", "OFFICIAL NAMES AND ROLES"):
        assert _verdicts(Reader({"Alpha.": ("supported", proof, "")}), "Alpha.", record=record) == [
            ground.UNPROVEN
        ]


@pytest.mark.parametrize("answer", ["not json", '{"rows": []}'])
def test_an_unreadable_answer_is_asked_once_more_then_unchecked(answer: str) -> None:
    calls = []

    def reader(prompt):
        calls.append(prompt)
        return answer, None

    assert _verdicts(reader, REZONE) == [ground.UNCHECKED]
    assert len(calls) == 2


def test_the_second_look_sees_a_wider_record_and_its_finding_stands() -> None:
    late = "The second reading is set for January."
    seen = []

    def reader(prompt):
        seen.append(prompt)
        if len(seen) == 1:
            row = {"index": 0, "verdict": "missing", "proof": "", "problem": "no date"}
        else:
            proof = "avenue rezoning is set for january"
            row = {"index": 0, "verdict": "supported", "proof": proof}
        return json.dumps({"rows": [row]}), None

    assert _verdicts(reader, late) == [ground.SUPPORTED]
    assert len(seen) == 2


def test_a_second_look_that_cannot_run_leaves_the_line_unchecked() -> None:
    def reader(prompt, seen=[]):  # noqa: B006 - counts the calls
        seen.append(1)
        if len(seen) > 1:
            raise ModelUnreachable("gone")
        return Reader()(prompt)

    assert _verdicts(reader, THEFT) == [ground.UNCHECKED]


# ---------------------------------------------------------------- the record shown


def test_every_caption_range_of_a_source_is_shown() -> None:
    source = "Source: captions, staff 0:10:00 to 0:10:05 and vote 1:06:40 to 1:06:45."
    shown = [text for label, text in evidence_for(Block("p", ("x",), (source,)), RECORD)]
    assert any("carries six to one" in text for text in shown)
    assert any("set for january" in text for text in shown)
    assert not any("forty trees" in text for text in shown)


def test_a_long_place_does_not_crowd_out_the_others_and_every_cut_is_marked() -> None:
    pages = {
        "d1p1": DocPage("d1p1", "packet", "u", 1, "filler words here " * 5000),
        "d1p2": DocPage("d1p2", "packet", "u", 2, "The grant is $4,000."),
    }
    block = Block("p", ("The grant is $4,000.",), ("Source: packet, pages 1 and 2",))
    shown = dict(evidence_for(block, MeetingRecord(pages=pages)))
    assert shown["packet page 2"] == "The grant is $4,000."
    assert "LEFT OUT" in shown["packet page 1"]
    assert sum(map(len, shown.values())) < 25_000


def test_a_document_only_line_is_read_beside_its_page() -> None:
    page = DocPage("d1p3", "agenda", "u", 3, "Consider a contract for snow removal.")
    record = MeetingRecord(pages={"d1p3": page})
    line = "The council is scheduled to consider a snow removal contract."
    reader = Reader({line: ("supported", "consider a contract for snow removal", "")})
    block = Block("lead", (line,), ("Source: agenda, page 3",))
    assert [found.verdict for found in check_claims([block], record, reader)] == ["supported"]
    assert "no captions" in reader.prompts[0]


@pytest.mark.parametrize(
    ("source", "wanted"),
    [
        ("council meeting packet, item K slide, packet page 2. https://x.gov/Item/82", ("d1p2",)),
        ("meeting packet, Dec. 1, item D, page 1 and 2", ("d1p1", "d2p1", "d1p2", "d2p2")),
        ("staff memorandum, page 2. https://x.gov/Item/820", ("d2p2",)),
        ("Finance Committee report, document, page 2", ("d3p2",)),
        ("staff memorandum, page 2", ()),
    ],
)
def test_a_source_line_names_its_document_by_address_or_by_kind(source, wanted) -> None:
    kinds = (("agenda", "https://x.gov/Item/82"), ("agenda", "https://x.gov/Item/820"))
    pages = {
        f"d{d}p{n}": DocPage(f"d{d}p{n}", kind, url, n, "text")
        for d, (kind, url) in enumerate((*kinds, ("document", "https://x.gov/f.pdf")), 1)
        for n in (1, 2)
    }
    assert skill._source_pages([source], pages) == wanted


# ---------------------------------------------------------------- the roundup


def _roundup(desk: Desk) -> int:
    folder = desk.folder / "roundup"
    folder.mkdir()
    save_recap(
        Recap("Boulder", "City Council", "November 12, 2026", "roundup", ()), folder / "recap.json"
    )
    argv = ["from-stories", "--recap", str(folder / "recap.json"), "--out", str(folder / "article")]
    main([*argv, "--story", str(desk.out.with_suffix(".json"))])
    argv = ["stage", "--db", str(folder / "desk.db"), "--recap", str(folder / "recap.json")]
    return main([*argv, "--article", str(folder / "article.json"), "--require-published"])


def test_a_roundup_reads_text_its_meetings_check_never_saw(desk) -> None:
    desk.write(Reader(), _story(*GOOD_TOP, REZONE, TREES))
    path = desk.out.with_suffix(".json")
    data = json.loads(path.read_text("utf-8"))
    data["sections"][0]["paragraphs"].append({"text": THEFT, "cites": ["s01"]})
    path.write_text(json.dumps(data), "utf-8")
    assert _roundup(desk) == 0
    saved = (desk.folder / "roundup" / "article.json").read_text("utf-8")
    assert "Frontier Avenue" in saved
    assert "theft" not in saved


def test_an_unread_meeting_story_holds_the_roundup_as_unchecked(desk) -> None:
    desk.write(_down, _story(*GOOD_TOP, REZONE))
    assert _roundup(desk) == 1
    with ReviewStore(desk.folder / "roundup" / "desk.db") as store:
        [item] = store.list_items()
    assert item.status == "held"
    assert "could not be checked" in item.note


def test_a_roundup_title_the_proven_lines_do_not_back_is_not_used(desk) -> None:
    desk.write(Reader(), _story(*GOOD_TOP, REZONE))
    folder = desk.folder / "roundup"
    patched = "Frontier Avenue property voted"
    desk.patch.setattr(
        "civiccast_brief.article.roundup.checked_title_headline", lambda *_a: patched
    )
    assert _roundup(desk) == 0
    saved = load_article(folder / "article.json")
    assert saved.headline == GOOD_TOP[0]
    assert not re.search(patched, saved.headline)


def test_a_second_look_at_an_approval_is_shown_the_consent_agenda_vote() -> None:
    filler = [(100.0 + n, f"an unrelated remark number {n}") for n in range(200)]
    vote = "motion to approve the consent agenda second all in favor aye motion carries"
    page = DocPage("d1p4", "packet", "u", 4, "Consent item C: camera contract with Axon.")
    record = MeetingRecord(captions=(*filler, (900.0, vote)), pages={"d1p4": page})
    block = Block("p", ("The council approved the Axon camera contract.",), ("packet, page 4",))
    assert any(vote in text for _, text in evidence_for(block, record, wide=True))


def test_a_dek_is_read_again_where_the_body_line_that_tells_it_was_proven() -> None:
    dek, body = "A gift to a museum may face a vote.", "A museum gift waits for a December vote."
    said = "let us hold the three hundred dollars until december"
    filler = [(100.0 + n, f"the gift museum vote remark {n}") for n in range(400)]
    record = MeetingRecord(captions=((0.0, said), *filler))
    reader = Reader({body: ("supported", said, "")})
    blocks = [Block("dek", (dek,)), Block("lead", (body,), ("captions 0:00:00",))]
    check_claims(blocks, record, reader)
    assert said in reader.prompts[-1], "the second look at the dek"


def test_the_records_words_do_not_change_how_a_story_claim_ranks_as_news() -> None:
    said = Claim("s01", skill.STORY_CLAIM, "A resident opposed a trail.", "0:01:00", "")
    voted = replace(said, quote="before the council voted to approve the $5 million contract")
    assert news_value(said) == news_value(voted)


def test_a_proof_is_found_in_a_page_whose_words_the_pdf_broke_apart() -> None:
    line = "The board backs the route."
    record = MeetingRecord(
        pages={
            "d1p7": DocPage("d1p7", "packet", "u", 7, "1) O\nSBT supports the ro\nute by 17 to 0")
        }
    )
    for proof, verdict in (
        ("OSBT supports the route", ground.SUPPORTED),
        ("OSBT opposes the route", ground.UNPROVEN),
        ("7 to 0", ground.UNPROVEN),
    ):
        reader = Reader({line: ("supported", proof, "")})
        assert _verdicts(reader, line, record=record) == [verdict]


def test_a_search_finds_the_same_word_in_another_form() -> None:
    record = MeetingRecord(
        captions=((0.0, "good evening everyone"), (5000.0, "passes six to zero, i recuse myself")),
    )
    [(_, found)] = record.best_passages("One member recused; it passed 6 to 0.", 1)
    assert "recuse myself" in found


# ---------------------------------------------------------------- a line in its context

PASSED = "It passed 6 to 1."
FIRING = "The council took up a plan to fire the city manager."


class InPlace(Reader):
    """A reader that takes "It passed 6 to 1." for what the words around it say it is about."""

    def __call__(self, prompt: str):
        self.prompts.append(prompt)
        rows = []
        for row in json.loads(prompt.split("\nROWS\n", 1)[1]):
            for line in row["lines"]:
                found = self.facts.get(line["line"], ("missing", "", "not in the record"))
                if line["line"] == PASSED:
                    before = row["context"].split(PASSED)[0]
                    true = "Frontier Avenue" in before.strip().split("\n")[-1]
                    said = "property carries six to one"
                    found = (
                        ("supported", said, "")
                        if true
                        else ("wrong", said, "the 6 to 1 vote was on the rezoning")
                    )
                rows.append(
                    {
                        "index": line["index"],
                        "verdict": found[0],
                        "proof": found[1],
                        "problem": found[2],
                    }
                )
        return json.dumps({"rows": rows}), None


def test_a_vote_line_cannot_move_to_the_paragraph_before_a_dropped_one(desk) -> None:
    draft = _story(*GOOD_TOP, REZONE, TREES, FIRING, PASSED)
    assert desk.write(InPlace(), draft) == 0
    assert desk.texts() == [REZONE, TREES]


def test_a_true_line_is_read_again_after_a_cut_and_dropped_when_it_changes_meaning(desk) -> None:
    rezoning = "The Frontier Avenue property had been before the council twice."
    reader = InPlace({**FACTS, FIRING: ("missing", "", "no such plan")})
    # "It" is the rezoning until the paragraph that says so is cut; then it would be the trees.
    draft = _story(*GOOD_TOP, REZONE, TREES, rezoning, PASSED)
    assert desk.write(reader, draft) == 0
    assert desk.texts() == [REZONE, TREES]
    last = json.loads(reader.prompts[-1].split("\nROWS\n", 1)[1])
    assert [row["context"] for row in last] == [f"{REZONE}\n\n{TREES}\n\n{PASSED}"]


def test_a_repair_before_staging_reads_the_new_neighbours_too(desk) -> None:
    rezoning = "The Frontier Avenue property had been before the council twice."
    desk.write(_down, _story(*GOOD_TOP, REZONE, TREES, rezoning, PASSED))
    desk.read_by(InPlace())
    assert desk.stage().status == "published", "the first stage call trims too"
    assert desk.texts() == [REZONE, TREES]


def test_a_chain_of_paragraphs_that_lean_on_a_cut_one_goes_to_its_end(desk) -> None:
    chain = [f"Then item {n} came up." for n in range(8)]
    calls = []

    def reader(prompt):
        # Each of the chain is backed only while the one before it is still there.
        calls.append(prompt)
        rows = []
        for row in json.loads(prompt.split("\nROWS\n", 1)[1]):
            for line in row["lines"]:
                n = next((i for i, text in enumerate(chain) if text == line["line"]), None)
                good = n is None or (n > 0 and chain[n - 1] in row["context"])
                verdict, proof, _ = FACTS.get(line["line"], ("supported", CAPTIONS[0][1], ""))
                rows.append(
                    {
                        "index": line["index"],
                        "verdict": verdict if good else "missing",
                        "proof": proof if good else "",
                    }
                )
        return json.dumps({"rows": rows}), None

    assert desk.write(reader, _story(*GOOD_TOP, REZONE, TREES, *chain)) == 0
    assert desk.texts() == [REZONE, TREES]


def test_the_dek_never_borrows_a_finding_from_the_body(desk) -> None:
    dek = "The vote was 6 to 1."
    lead = "The council approved a stadium tax."
    renamed = f"{REZONE} {dek}"

    def reader(prompt):
        rows = []
        for row in json.loads(prompt.split("\nROWS\n", 1)[1]):
            for line in row["lines"]:
                top = "stadium tax\n" in row["context"]
                bad = line["line"] == dek and top
                verdict, proof, _ = FACTS.get(line["line"], ("supported", CAPTIONS[0][1], ""))
                rows.append(
                    {
                        "index": line["index"],
                        "verdict": "wrong" if bad else verdict,
                        "proof": proof,
                        "problem": "that was the rezoning" if bad else "",
                    }
                )
        return json.dumps({"rows": rows}), None

    assert desk.write(reader, _story("Council approves stadium tax", dek, lead, renamed)) == 1
    assert "that was the rezoning" in desk.stage().note


def test_the_saved_check_holds_the_words_each_line_was_read_with(desk) -> None:
    desk.write(Reader(), _story(*GOOD_TOP, REZONE, TREES))
    saved = {line["text"]: line["context"] for line in desk.check()["lines"]}
    assert saved[TREES] == f"{REZONE}\n\n{TREES}"
    assert saved[GOOD_TOP[1]] == "\n\n".join(GOOD_TOP)


def test_a_check_saved_without_contexts_is_read_again(desk) -> None:
    desk.write(Reader(), _story(*GOOD_TOP, REZONE, TREES))
    data = desk.check()
    for line in data["lines"]:
        line.pop("context")
    (desk.folder / "story-check.json").write_text(json.dumps(data), "utf-8")
    reader = Reader()
    desk.read_by(reader)
    assert desk.stage().status == "published"
    assert reader.prompts


def test_a_roundup_reads_a_paragraph_again_beside_its_new_neighbour(desk) -> None:
    desk.write(InPlace(), _story(*GOOD_TOP, REZONE, PASSED, TREES))
    assert desk.texts() == [REZONE, PASSED, TREES]
    path = desk.out.with_suffix(".json")
    data = json.loads(path.read_text("utf-8"))
    data["sections"][0]["paragraphs"].insert(1, {"text": FIRING, "cites": ["s01"]})
    path.write_text(json.dumps(data), "utf-8")
    assert _roundup(desk) == 0
    texts = [p.text for p in load_article(desk.folder / "roundup" / "article.json").paragraphs]
    assert FIRING not in texts
    assert texts[0] == REZONE


# ---------------------------------------------------------------- answers and outages


@pytest.mark.parametrize("index", [[0, 1], {"a": 1}, None, True, 0.0, "zero", -1])
def test_an_index_that_is_not_a_whole_number_leaves_the_line_unread(index) -> None:
    def reader(_prompt):
        row = {"index": index, "verdict": "supported", "proof": FACTS[REZONE][1]}
        return json.dumps({"rows": [row]}), None

    assert _verdicts(reader, REZONE) == [ground.UNCHECKED]


def test_an_index_written_as_digits_counts() -> None:
    def reader(_prompt):
        row = {"index": "0", "verdict": "supported", "proof": FACTS[REZONE][1]}
        return json.dumps({"rows": [row]}), None

    assert _verdicts(reader, REZONE) == [ground.SUPPORTED]


def test_an_answer_that_is_not_text_leaves_the_line_unread() -> None:
    assert _verdicts(lambda _prompt: (None, None), REZONE) == [ground.UNCHECKED]


def _blocks_of(*lines: str) -> list[Block]:
    return [Block(f"paragraph {n}", (line,)) for n, line in enumerate(lines, 1)]


def test_one_answer_that_runs_too_long_leaves_only_its_own_lines_unread() -> None:
    long = "This line makes the model run on."

    def reader(prompt):
        if long in [line for _, line in _asked(prompt)]:
            raise ModelCutOff("model answer hit the output cap")
        return Reader()(prompt)

    lines = [long, *[REZONE, TREES] * 10]
    found = check_claims(_blocks_of(*lines), RECORD, reader)
    assert [line.verdict for line in found] == [ground.UNCHECKED, *[ground.SUPPORTED] * 20]
    assert "output cap" in found[0].problem


def test_an_unreachable_model_stops_the_calls_that_wait() -> None:
    calls = []

    def reader(prompt):
        calls.append(prompt)
        return _down(prompt)

    found = check_claims(_blocks_of(*[f"Line {n}." for n in range(100)]), RECORD, reader)
    assert {line.verdict for line in found} == {ground.UNCHECKED}
    assert all("reach" in line.problem for line in found)
    assert len(calls) <= 2 * ground.PARALLEL


# ---------------------------------------------------------------- what counts as proof


@pytest.mark.parametrize(
    "proof",
    [
        "RECORDS HELD: captions from",
        "captions from 0:00:00 to 1:06:40",
        "Boulder City Council meeting",
        "Jane Roe, Mayor of Boulder",
        "none could be read",
    ],
)
def test_labels_the_header_and_the_names_do_not_prove_an_act(proof: str) -> None:
    record = replace(RECORD, names="- Jane Roe, Mayor of Boulder")
    reader = Reader({THEFT: ("supported", proof, "")})
    assert _verdicts(reader, THEFT, record=record) == [ground.UNPROVEN]


def test_the_header_and_the_names_prove_who_and_when() -> None:
    record = replace(RECORD, names="- Jane Roe, Mayor of Boulder")
    facts = {
        "The City Council met Thursday, Nov. 12.": "City Council meeting, November 12, 2026",
        "Jane Roe is the mayor.": "Jane Roe, Mayor of Boulder",
    }
    reader = Reader({line: ("supported", proof, "") for line, proof in facts.items()})
    assert _verdicts(reader, *facts, record=record) == [ground.SUPPORTED] * 2


@pytest.mark.parametrize(
    ("said", "proof", "held"),
    [
        ("it will cost $1,250,000 for park work", "250,000 for park", False),
        ("it will cost $1,250,000 for park work", "$1,250,000 for park", True),
        ("we spend 1.5 million for the road", "5 million for the road", False),
        ("we spend 1.5 million for the road", "1.5 million for the road", True),
        ("it was 5 0 in favor of it", "50 in favor of it", False),
        ("it was 5-0 in favor of it", "5 0 in favor of it", True),
    ],
)
def test_a_number_is_found_whole_or_not_at_all(said: str, proof: str, held: bool) -> None:
    assert ground._Said(said).holds(proof) is held


def test_the_reader_is_the_checking_model_and_never_the_writer(monkeypatch) -> None:
    built = []
    monkeypatch.setattr(
        ground.models, "ollama_complete", lambda model, **kw: built.append((model, kw))
    )
    real_second_reader("City Council")
    assert built == [(llm.DEFAULT_MODEL, {"task": "judge", "body": "City Council"})]


# ---------------------------------------------------------------- evidence and what is left


def test_a_proven_paragraph_stands_whatever_its_private_claim_says(desk) -> None:
    claims = ["Council OKs rezoning of the Frontier Avenue property after a very long talk.", TREES]
    assert desk.write(Reader(), _story(*GOOD_TOP, REZONE, TREES, claims=claims)) == 0
    assert desk.texts() == [REZONE, TREES]
    assert len(desk.feedback) == 1
    found = load_recap(desk.folder / "story-recap.json").claims
    assert [(c.text, c.quote) for c in found] == [(t, FACTS[t][1]) for t in (REZONE, TREES)]


def test_a_story_cut_down_to_a_stub_is_held(desk) -> None:
    bad = [f"Bad paragraph number {n} here." for n in range(6)]
    assert desk.write(Reader(), _story(*GOOD_TOP, REZONE, *bad)) == 1
    assert desk.stage("--repair").status == "held"


def test_a_story_held_unchecked_is_owed_and_published_by_a_later_weekly_run(desk) -> None:
    from civiccast_brief.weekly import run as weekly

    folder = desk.folder / "2026-11-12-city-council-v"
    draft = skill.parse_skill_story(_story(*GOOD_TOP, REZONE, TREES))
    ran = skill.SkillRun(True, folder / "skill", story=draft)
    desk.patch.setattr(skill, "run_skill", lambda **_kw: ran)
    desk.patch.setattr(weekly, "folder_for", lambda _meeting: folder.name)
    folder.mkdir()
    for name in ("recap.json", "transcript.json"):
        (folder / name).write_bytes((desk.folder / name).read_bytes())
    day = date(2026, 11, 12)
    meeting = Found("City Council", day, "Council", source_id="v", video="v")
    settings = weekly.Settings(city=desk.folder, work=desk.folder, db=desk.db)
    state = weekly.State(desk.folder / weekly.STATE_NAME)
    entry = state.meeting(meeting.key)
    entry["done"] = ["documents", "roster", "recap", "script", "episode"]
    state.save()
    steps = weekly.Steps()
    desk.read_by(_down)
    weekly.run_week(settings, [meeting], date(2026, 11, 15), steps=steps)
    state = weekly.State(desk.folder / weekly.STATE_NAME)
    assert "could not be checked" in state.data["meetings"][meeting.key]["error"]
    assert list(weekly.owed_meetings(state, date(2026, 11, 29))) == [meeting.key]

    desk.read_by(Reader())
    weekly.run_week(settings, [], date(2026, 11, 29), steps=steps, late=[meeting])
    with ReviewStore(desk.db) as store:
        assert store.item_for("v", "article").status == "published"


# ---------------------------------------------------------------- one bad sentence among good ones

ASKED = "The council thanked the crew."
THANKS = {**FACTS, ASKED: ("supported", "we thank the parks crew for planting", "")}


@pytest.mark.parametrize(
    ("sentences", "left"),
    [
        ((TREES, THEFT, ASKED), f"{TREES} {ASKED}"),
        ((THEFT, TREES, ASKED), f"{TREES} {ASKED}"),
        ((TREES, THEFT, PASSED), TREES),
    ],
)
def test_only_the_bad_sentence_goes_when_the_rest_still_stands(desk, sentences, left) -> None:
    draft = _story(*GOOD_TOP, REZONE, " ".join(sentences))
    assert desk.write(InPlace(THANKS), draft) == 0
    assert desk.texts() == [REZONE, left]


def test_the_note_that_no_vote_could_be_read_is_not_proof(desk) -> None:
    proof = "No official minutes or readable clerk's roll call for this meeting"
    reader = Reader({**FACTS, THEFT: ("supported", proof, "")})
    desk.write(reader, _story(*GOOD_TOP, REZONE, TREES, THEFT))
    assert desk.texts() == [REZONE, TREES]


# ---------------------------------------------------------------- the whole section before a line


class Placed(Reader):
    """A reader whose answer comes from ``rule(line, text before it)``."""

    def __init__(self, rule):
        super().__init__()
        self.rule = rule

    def __call__(self, prompt: str):
        self.prompts.append(prompt)
        rows = []
        for row in json.loads(prompt.split("\nROWS\n", 1)[1]):
            for line in row["lines"]:
                before = row["context"].rsplit(line["line"], 1)[0]
                verdict, proof, problem = self.rule(line["line"], before)
                found = {"verdict": verdict, "proof": proof, "problem": problem}
                rows.append({"index": line["index"], **found})
        return json.dumps({"rows": rows}), None


HEARD = ("supported", CAPTIONS[0][1], "")
UNBACKED = ("missing", "", "not in the record")


def test_a_cut_two_paragraphs_up_makes_a_vote_line_unread_again(desk) -> None:
    firing = "The council discussed firing the city manager."
    bad = "A plan to rezone the Frontier Avenue property for $9 came next."

    def rule(line, before):
        if line == bad:
            return UNBACKED
        if line == PASSED and before.rfind("Frontier") < before.rfind("firing"):
            return "wrong", "property carries six to one", "that was the rezoning"
        return FACTS.get(line, HEARD)

    draft = _story(*GOOD_TOP, REZONE, firing, bad, "Two residents spoke.", PASSED)
    assert desk.write(Placed(rule), draft) == 0
    assert desk.texts() == [REZONE, firing, "Two residents spoke."]


def test_a_line_is_read_with_its_section_only_and_a_long_one_says_what_is_left_out() -> None:
    long = [f"Paragraph {n} of the section. " + "word " * 100 for n in range(20)]
    first = Section("First", tuple(Paragraph(text, ()) for text in long))
    second = Section("Second", (Paragraph("It passed.", ()),))

    def contexts(section):
        article = Article("H", (section, second))
        return [part.context for part in printed_parts(article) if part.paragraph]

    whole = contexts(first)
    assert whole[1] == f"First\n\n{long[0]}\n\n{long[1]}"
    assert whole[-1] == "Second\n\nIt passed."
    assert "characters of this section's earlier text are not shown" in whole[19]
    assert len(whole[19]) < 6_000
    shorter = contexts(replace(first, paragraphs=(first.paragraphs[0], *first.paragraphs[2:])))
    assert shorter[18] != whole[19], "a cut above the part shown still makes the line unread"


def _chain(count: int):
    """Lines each backed only while the one before it is there, and a rule that says so."""
    chain = [f"Then item {n} came up." for n in range(count)]

    def rule(line, before):
        if line in chain:
            n = chain.index(line)
            return HEARD if n and chain[n - 1] in before else UNBACKED
        return FACTS.get(line, HEARD)

    return chain, rule


def test_a_long_run_of_cuts_keeps_every_good_paragraph(desk) -> None:
    chain, rule = _chain(5)
    good = [f"Good item number {n} was heard." for n in range(10)]
    assert desk.write(Placed(rule), _story(*GOOD_TOP, REZONE, TREES, *chain, *good)) == 0
    assert desk.texts() == [REZONE, TREES, *good]


def test_a_story_that_takes_too_many_calls_to_cut_is_held_whole(desk, monkeypatch) -> None:
    monkeypatch.setattr("civiccast_brief.article.__main__.TRIM_READS", 1)
    chain, rule = _chain(5)
    good = [f"Good item number {n} was heard." for n in range(10)]
    assert desk.write(Placed(rule), _story(*GOOD_TOP, REZONE, TREES, *chain, *good)) == 1
    assert desk.stage().status == "held"
    assert desk.texts() == [REZONE, TREES, *chain, *good]


# ---------------------------------------------------------------- a model that hangs


def _hangs(_prompt):
    raise ModelTimeout("model call failed: timed out")


def test_two_timeouts_in_a_row_on_different_blocks_stop_the_calls_that_wait() -> None:
    calls = []

    def reader(prompt):
        calls.append(prompt)
        return _hangs(prompt)

    found = check_claims(_blocks_of(*[REZONE, TREES] * 40), RECORD, reader)
    assert {line.verdict for line in found} == {ground.UNCHECKED}
    assert len(calls) <= 2 * ground.PARALLEL


def test_one_block_that_times_out_does_not_stop_the_others() -> None:
    slow = "This line takes the model forever."

    def reader(prompt):
        return _hangs(prompt) if slow in [s for _, s in _asked(prompt)] else Reader()(prompt)

    lines = [*[REZONE, TREES] * 4, slow, *[REZONE, TREES] * 4]
    verdicts = [line.verdict for line in check_claims(_blocks_of(*lines), RECORD, reader)]
    assert verdicts.count(ground.SUPPORTED) == 16


# ---------------------------------------------------------------- a damaged check


@pytest.mark.parametrize(
    "damage",
    [
        lambda d: d["lines"][0].update(text=None),
        lambda d: d["lines"][0].update(verdict="fine"),
        lambda d: d["claims"][0].update(sources=[7]),
        lambda d: d.update(lines="x"),
    ],
)
def test_a_damaged_check_is_no_check_and_the_story_is_read_again(desk, damage) -> None:
    desk.write(Reader(), _story(*GOOD_TOP, REZONE, TREES))
    data = desk.check()
    damage(data)
    (desk.folder / "story-check.json").write_text(json.dumps(data), "utf-8")
    reader = Reader()
    desk.read_by(reader)
    assert _roundup(desk) == 0
    assert reader.prompts
    (desk.folder / "story-check.json").write_text(json.dumps(data), "utf-8")
    assert desk.stage().status == "published"


# ---------------------------------------------------------------- a person's Publish


def _on_the_site(desk: Desk, folder: Path) -> dict:
    """The story a person publishes from the desk, built and loaded as the site loads it."""
    with ReviewStore(desk.db) as store:
        [item] = store.list_items()
        assert item.status == "held"
        store.publish(item.id)
    export_published(desk.db, folder / "export")
    [meta] = (folder / "export").rglob("item.json")
    story = assemble_story(
        article_dir=meta.parent,
        meeting_dir=desk.folder,
        city_slug="boulder",
        published="2026-12-25T00:00:00+00:00",
    )
    path = folder / "story.json"
    path.write_text(json.dumps(story), "utf-8")
    problems: list[str] = []
    assert _load_story(path, problems) is not None, problems
    return story


UNSOURCED = "Residents asked about the library roof."


@pytest.mark.parametrize("roundup_first", [False, True])
@pytest.mark.parametrize(
    ("reader", "headline", "paragraphs"),
    [
        (Reader(), GOOD_TOP[0], (UNSOURCED, REZONE, TREES)),
        (Reader(), "Council fires manager", (REZONE, TREES)),
        (_down, GOOD_TOP[0], (REZONE, UNSOURCED, TREES)),
    ],
    ids=["held for its lead", "held for its headline", "held after an outage"],
)
def test_a_held_story_a_person_publishes_reaches_the_site_whole(
    desk, tmp_path, reader, headline, paragraphs, roundup_first
) -> None:
    desk.write(reader, _story(headline, GOOD_TOP[1], *paragraphs))
    desk.stage()
    if roundup_first:
        # The week's roundup reads the story again and saves what it finds beside it.
        desk.read_by(Reader())
        _roundup(desk)
    story = _on_the_site(desk, tmp_path)
    printed = [p["text"] for s in story["article"]["sections"] for p in s["paragraphs"]]
    assert (story["article"]["headline"], printed) == (headline, list(paragraphs))
    assert ground.NOT_CHECKED_QUOTE not in json.dumps(story)


def test_a_held_roundup_a_person_publishes_prints_no_note_to_the_desk(desk) -> None:
    desk.write(_down, _story(*GOOD_TOP, REZONE, TREES))
    _roundup(desk)
    evidence = load_recap(desk.folder / "roundup" / "story-recap.json")
    assert evidence.claims
    assert ground.NOT_CHECKED_QUOTE not in json.dumps(site_claims(evidence))


# ---------------------------------------------------------------- a line about our own records

NO_MINUTES = "Official minutes were not available to confirm the count."


@pytest.mark.parametrize(
    ("line", "verdict"),
    [
        (NO_MINUTES, "supported"),
        (
            "Official minutes, which would list each member's vote, were not available for this story.",
            "supported",
        ),
        ("No official minutes were available for this story.", "supported"),
        ("The captions were not available for this story.", "wrong"),
        ("The agenda was not available.", "wrong"),
        # Anything more than which records were held is for the record itself to prove.
        ("Official minutes were not available to show that the council fired Lee.", "missing"),
        ("Official minutes were not available, and the council fired the manager.", "missing"),
        ("Official minutes have not been published.", "missing"),
        ("The council was not available.", "missing"),
    ],
)
def test_code_answers_a_line_about_which_records_were_held(line, verdict) -> None:
    page = DocPage("d1p1", "agenda", "u", 1, "Consider a contract for snow removal.")
    record = replace(RECORD, pages={"d1p1": page})
    assert _verdicts(Reader(), line, record=record) == [verdict]


def test_a_line_about_our_records_stands_and_is_never_printed_as_a_quote(desk, tmp_path) -> None:
    assert desk.write(Reader(), _story(*GOOD_TOP, REZONE, NO_MINUTES)) == 0
    assert desk.texts() == [REZONE, NO_MINUTES]
    assert desk.stage().status == "published"
    claims = site_claims(load_recap(desk.folder / "story-recap.json"))
    assert [claim["quote"] for claim in claims] == [FACTS[REZONE][1], ""]


# ---------------------------------------------------------------- a record that disagrees with itself

INCREASE = "The contract grows by $439,679."
MEMO = "The increase in the contract from the original amount is $439,670 for close-out."
TABLE = "Cost as Recommended: contract increase $439,679. Balance available: $1,000,000."
FENCE = "The fence replacement at the depot cost $439,679 last year."


def _two_pages(second: str, captions=RECORD.captions) -> MeetingRecord:
    """A memo that goes against the line, and a page far from it that the first look misses."""
    filler = "The contract increase for close-out is described in this memo. " * 40
    pages = {
        f"d1p{n}": DocPage(f"d1p{n}", "packet", "u", n, text)
        for n, text in enumerate([MEMO, *[filler] * 8, second], 1)
    }
    return replace(RECORD, pages=pages, captions=captions)


def _second_look(record: MeetingRecord, line: str = INCREASE):
    """The finding, and the places the second look was shown for the line's own number."""
    prompts = []

    def reader(prompt):
        prompts.append(prompt)
        good = TABLE in prompt and "(holds" in prompt
        proof = "contract increase $439,679" if good else "from the original amount is $439,670"
        verdict = "supported" if good else "wrong"
        row = {
            "index": 0,
            "verdict": verdict,
            "proof": proof,
            "problem": "" if good else "$439,670",
        }
        return json.dumps({"rows": [row]}), None

    source = ("Source: packet, page 1",)
    [found] = check_claims([Block("paragraph 1", (line,), source)], record, reader)
    [row] = json.loads(prompts[-1].split("\nROWS\n", 1)[1])
    return found, [p["text"] for p in row["record"] if "holds" in p["place"]]


def test_a_line_that_follows_one_of_two_figures_in_the_documents_is_supported() -> None:
    found, shown = _second_look(_two_pages(TABLE))
    assert (found.verdict, found.proof) == ("supported", "contract increase $439,679")
    assert shown == [TABLE]


def test_the_same_number_about_another_thing_is_shown_and_does_not_count() -> None:
    found, shown = _second_look(_two_pages(FENCE))
    assert found.verdict == "wrong"
    assert shown == [FENCE]


def test_captions_that_hold_the_lines_number_are_shown_and_do_not_undo_a_wrong_alone() -> None:
    said = ((900.0, "so the contract increase is $439,679 i think"),)
    found, shown = _second_look(_two_pages("Nothing here.", captions=said))
    assert found.verdict == "wrong"
    assert shown == [said[0][1]]


@pytest.mark.parametrize(
    ("line", "wanted"),
    [
        ("Edwardo Perea owns it.", ["Edwardo Perea"]),
        ("The vote on Nov. 12 cost $1,250.50.", ["Nov. 12", "1,250.50"]),
        ("The council met.", []),
        ("The Frontier Avenue grant passed.", ["Frontier Avenue"]),
    ],
)
def test_the_exact_names_numbers_and_dates_of_a_line(line, wanted) -> None:
    assert ground.exact_terms(line) == wanted


GRANT = "The council approved $500,000 for the library."
STAFF = "Staff recommends $500,000 for the library grant."
AMENDED = "motion to amend the library grant to three hundred thousand dollars carries"


def _two_looks(line: str, record: MeetingRecord, first: tuple, second: tuple) -> str:
    """The verdict when the reader answers ``first``, then ``second``: (verdict, proof, problem)."""
    looks = iter([first, second])

    def reader(_prompt):
        row = dict(zip(("verdict", "proof", "problem"), next(looks), strict=True), index=0)
        return json.dumps({"rows": [row]}), None

    [found] = check_claims([Block("paragraph 1", (line,), ("0:10:00",))], record, reader)
    return found.verdict


def _library(said: str, *pages: str) -> MeetingRecord:
    held = {f"d1p{n}": DocPage(f"d1p{n}", "packet", "u", n, t) for n, t in enumerate(pages, 1)}
    return replace(RECORD, captions=((600.0, said),), pages=held)


@pytest.mark.parametrize(
    ("line", "wrong", "proof", "verdict"),
    [
        # The proof must hold the disputed number itself.
        (GRANT, '"$500,000": it was amended', "Staff recommends $500,000 for the library", "supported"),
        (GRANT, '"$500,000": it was amended', "for the library grant.", "wrong"),
        ("The rezoning passed 6 to 1.", '"6 to 1": it failed', "Item 6. Section 1 of the code", "wrong"),
        ("The rezoning passed 6 to 1.", '"6 to 1": it failed', "carried six to one that night", "supported"),
        ("The rezoning passed six to one.", '"six to one": no', "The vote was 6-1 in favor", "supported"),
        ("The rezoning passed 6 to 1.", "it failed", "Item 6. Section 1 of the code", "wrong"),
        # What was disputed is no number, date or name: the second finding stands.
        ("The council denied $500,000 on Nov. 12.", '"denied": approved', "for the library grant.", "supported"),
    ],
)  # fmt: skip
def test_a_second_look_undoes_a_wrong_only_with_the_disputed_words(
    line, wrong, proof, verdict
) -> None:
    record = _library(
        AMENDED,
        STAFF,
        "Item 6. Section 1 of the code. It carried six to one that night. The vote was 6-1 in favor.",
    )
    first = ("wrong", "grant to three hundred thousand dollars", wrong)
    assert _two_looks(line, record, first, ("supported", proof, "")) == verdict


@pytest.mark.parametrize(
    ("problem", "proof", "verdict"),
    [
        # The finding is about the money: the proof need not name the street or the day too.
        ("the record says $300,000", "library grant at $500,000", "supported"),
        ("the record says $300,000", "library grant on Oct. 27", "wrong"),
        # What the finding says instead names no kind of term, so all it quotes is disputed.
        ("it failed", "library grant at $500,000", "wrong"),
        ("page 3 at 1:20:00 says it failed", "library grant at $500,000", "wrong"),
        # A number word or a count is no other amount, and a name may be anyone's.
        ("the record says one other person got it", "library grant at $500,000", "wrong"),
        ("30 people said it was $300,000", "library grant at $500,000", "wrong"),
        ("2 speakers said it failed", "library grant at $500,000", "wrong"),
        ("the Planning Commission denied it", "library grant at $500,000", "wrong"),
        ("the record says 300,000", "library grant at $500,000", "wrong"),
    ],
)
def test_a_proof_need_hold_only_what_the_finding_is_about(problem, proof, verdict) -> None:
    line = "The Frontier Avenue library grant was approved at $500,000 on Oct. 27."
    record = _library(
        AMENDED, "Approved: library grant at $500,000. Heard: library grant on Oct. 27."
    )
    first = ("wrong", "grant to three hundred thousand dollars", f'"{line}": {problem}')
    assert _two_looks(line, record, first, ("supported", proof, "")) == verdict


def test_an_amendment_only_the_captions_have_is_shown_against_a_document() -> None:
    prompts = []

    def reader(prompt):
        prompts.append(prompt)
        good = len(prompts) > 1
        proof = "library grant to $300,000" if good else "Staff recommends $500,000 for the library"
        row = {"index": 0, "verdict": "supported" if good else "wrong", "proof": proof}
        return json.dumps({"rows": [{**row, "problem": "$300,000"}]}), None

    said = "motion to amend the library grant to $300,000 carries"
    line = "The council approved $300,000 for the library."
    block = Block("paragraph 1", (line,), ("packet, page 1",))
    [found] = check_claims([block], _library(said, STAFF), reader)
    assert found.verdict == "supported"
    assert 'holds \\"300,000\\"' in prompts[1] or 'holds \\"$300,000' in prompts[1]


def test_the_disputed_words_are_searched_for_first() -> None:
    names = ["Summit Tacos", "Two Pints", "Pine Street", "Oak Room", "Elm Hall"]
    line = f"{', '.join(names)} and Edwardo Perea were named."
    pages = [f"{name} is on page {n}." for name in names for n in range(3)]
    prompts = []

    def reader(prompt):
        prompts.append(prompt)
        row = {"index": 0, "verdict": "wrong", "proof": "Summit Tacos is on page"}
        return json.dumps({"rows": [{**row, "problem": '"Edwardo Perea": it is Edward'}]}), None

    record = _library(AMENDED, *pages, "The owner is Edwardo Perea.")
    check_claims([Block("paragraph 1", (line,))], record, reader)
    [row] = json.loads(prompts[-1].split("\nROWS\n", 1)[1])
    assert row["record"][0]["place"].endswith('(holds "Edwardo Perea")')


# ---------------------------------------------------------------- what the site can hold


def test_a_long_paragraph_on_one_claim_still_fits_the_site(desk, tmp_path) -> None:
    sides = [
        "north",
        "south",
        "east",
        "west",
        "front",
        "back",
        "upper",
        "lower",
        "inner",
        "outer",
        "near",
        "far",
        "left",
        "right",
    ]
    lines = [
        f"The council talked about the {side} side of the Frontier Avenue property and how it "
        "would change the traffic there."
        for side in sides
    ]
    proof = FACTS[REZONE][1]

    def reader(prompt):
        rows = [
            {"index": i, "verdict": "supported", "proof": proof, "problem": ""}
            for i, _ in _asked(prompt)
        ]
        return json.dumps({"rows": rows}), None

    desk.write(reader, _story(*GOOD_TOP, " ".join(lines), claims=[lines[0]]))
    [claim] = site_claims(load_recap(desk.folder / "story-recap.json"))
    assert 900 < len(claim["text"]) <= 1000
    assert claim["text"].endswith("there.")


def test_a_long_run_of_proofs_is_cut_between_two_of_them() -> None:
    proofs = [f"proof number {n} " + "word " * 25 + "end" for n in range(30)]
    claim = Claim("s01", "Trees", TREES, "0:20:00", " ... ".join(proofs))
    [made] = site_claims(Recap("Boulder", "City Council", "November 12, 2026", "v", (claim,)))
    assert len(made["quote"]) <= 2000
    assert made["quote"].endswith("end")


# -------------------------------------------- a person whose introduction was cut (Dec 18 2026)

COCHAIR = (
    "Larry Dorsey, who introduced himself as the commission's co-chair, welcomed the audience."
)
PRESENTER = "The presenter was Gail Beaton, who, {} said, has written books."


def _superior(*unbacked: str):
    return Placed(lambda line, _before: UNBACKED if line in unbacked else FACTS.get(line, HEARD))


def test_a_person_whose_introduction_was_cut_is_named_in_full_at_the_next_mention(desk) -> None:
    named = PRESENTER.format("Larry Dorsey")
    reader = _superior(COCHAIR)
    draft = _story(*GOOD_TOP, REZONE, COCHAIR, PRESENTER.format("Dorsey"), "Dorsey thanked them.")
    assert desk.write(reader, draft) == 0
    assert desk.texts() == [REZONE, named, "Dorsey thanked them."]
    # The second reader was asked about the line as it is printed.
    assert any(named in line for prompt in reader.prompts for _, line in _asked(prompt))


def test_a_line_that_fails_with_the_full_name_goes_and_the_next_one_gets_it(desk) -> None:
    reader = _superior(COCHAIR, PRESENTER.format("Larry Dorsey"))
    draft = _story(*GOOD_TOP, REZONE, COCHAIR, PRESENTER.format("Dorsey"), "Dorsey thanked them.")
    assert desk.write(reader, draft) == 0
    assert desk.texts() == [REZONE, "Larry Dorsey thanked them."]
