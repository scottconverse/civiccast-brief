"""A story that fails its check repairs itself, or is held as "did not run".

The weekly run here uses the real ``article from-stories`` and ``article stage``. Only the
steps that need a video or a model are stand-ins: each writes the files the real one writes.
"""

import json
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import pytest

from civiccast_brief.article import roundup as roundup_mod
from civiccast_brief.article.__main__ import main as article_main
from civiccast_brief.article.terms import load_record
from civiccast_brief.article.writer import (
    Article,
    DocPage,
    Paragraph,
    Section,
    drop_unsupported,
    load_documents,
    save_article,
)
from civiccast_brief.review.store import DID_NOT_RUN, ReviewStore
from civiccast_brief.script.recap import Claim, Recap, save_recap
from civiccast_brief.weekly import run as run_module
from civiccast_brief.weekly.find import Found
from civiccast_brief.weekly.run import Settings, Steps, run_week

#: These tests are about repairs; tests/article/test_ground.py is about the second reader.
pytestmark = pytest.mark.usefixtures("agreeing_reader")

LAST = date(2026, 11, 10)
COUNCIL = "City Council"
PZ = "Planning Commission"
MEETINGS = [
    Found(COUNCIL, date(2026, 11, 3), "City Council", "p", "COUNCIL0001"),
    Found(PZ, date(2026, 11, 5), "Planning Commission", "p", "PLANNING001"),
]
ROUNDUP_ID = "roundup November 3, 2026 and November 5, 2026"


def _claim(number: int, text: str, quote: str = "") -> Claim:
    return Claim(f"c{number:02d}", "", text, f"0:0{number}:00", quote or text)


def _story(headline: str, claims: list[Claim]):
    paragraphs = tuple(Paragraph(c.text, (c.id,)) for c in claims)
    return (
        headline,
        tuple(claims),
        Article(headline=headline, dek="", sections=(Section(None, paragraphs),)),
    )


#: The roundup leads with the fire code story (its own words read as the stronger news), but
#: the week's biggest news by its claims is the annexation: the lead check fails.
NEWS_LEAD = {
    COUNCIL: _story(
        "Council divides over fire code", [_claim(1, "The council divided on the fire code.")]
    ),
    PZ: _story(
        "Board backs Baker farm annexation",
        [
            _claim(
                1,
                "The board backed the Baker farm annexation.",
                "We approved the annexation of the Baker farm.",
            )
        ],
    ),
}

#: "April" is backed by the fourth paragraph, which the roundup does not carry.
HEADLINE_NAME = {
    COUNCIL: _story(
        "Council divides over fire code due in April",
        [
            _claim(1, "The council divided on the fire code."),
            _claim(2, "The code covers new garages."),
            _claim(3, "The code covers old barns."),
            _claim(4, "The code takes effect in April."),
        ],
    ),
    PZ: _story("Board reviews the trail map", [_claim(1, "The board reviewed the trail map.")]),
}

#: Two ordinary stories, for the tests that spoil a saved story after its meeting staged it:
#: each passed alone and fails in the roundup.
PLAIN = {
    COUNCIL: _story(
        "Council divides over fire code", [_claim(1, "The council divided on the fire code.")]
    ),
    PZ: _story("Board reviews the trail map", [_claim(1, "The board reviewed the trail map.")]),
}


def _extra_paragraph(data):
    """A paragraph with a number its claim does not state."""
    paragraph = data["sections"][0]["paragraphs"][0]
    data["sections"][0]["paragraphs"].append({**paragraph, "text": "The board counted 400 trees."})


def _bad_headline(data):
    data["headline"] = data["headline"] + " and 400 trees"


#: No story's headline passes: nothing can lead the roundup.
BOTH_HEADLINES = {COUNCIL: _bad_headline, PZ: _bad_headline}


def _opt(argv, name):
    return argv[argv.index(name) + 1]


class Run:
    """The stand-in steps. ``spoil`` changes a saved meeting story before the roundup is
    built from it. ``before_the_fix`` builds and stages the roundup as the run did before it
    repaired."""

    def __init__(self, stories, *, spoil=None, before_the_fix=False):
        self.stories, self.spoil, self.old = stories, spoil or {}, before_the_fix
        self.folders: dict[str, Path] = {}
        self.saved: dict[Path, str] = {}
        self.roundup_stage: list[str] = []

    def steps(self):
        ok = lambda argv: 0
        return Steps(self.meeting, self.script, ok, self.article, ok, ok, ok)

    def restore(self):
        for path, text in self.saved.items():
            path.write_text(text, encoding="utf-8")

    def meeting(self, argv):
        video = argv[argv.index("--") + 1]
        out = Path(_opt(argv, "--out"))
        body = COUNCIL if video == MEETINGS[0].video else PZ
        self.folders[body] = out
        day = "November 3, 2026" if body == COUNCIL else "November 5, 2026"
        save_recap(Recap("Lafayette", body, day, video, self.stories[body][1]), out / "recap.json")
        (out / "transcript.json").write_text(
            json.dumps({"video_id": video, "segments": []}), encoding="utf-8"
        )
        return 0

    def script(self, argv):
        out = Path(_opt(argv, "--out"))
        if argv[0] == "roundup":
            days = "November 3, 2026 and November 5, 2026"
            bodies = f"{COUNCIL} and {PZ}"
            save_recap(Recap("Lafayette", bodies, days, "roundup", self.stories[COUNCIL][1]), out)
            for body, change in self.spoil.items():
                path = self.folders[body] / "article.json"
                self.saved[path] = path.read_text(encoding="utf-8")
                data = json.loads(self.saved[path])
                change(data)
                path.write_text(json.dumps(data), encoding="utf-8")
            return 0
        out.write_text("[S1] hi\n", encoding="utf-8")
        out.with_suffix(".json").write_text("[]", encoding="utf-8")
        return 0

    def article(self, argv):
        if argv[0] == "title":
            return 0
        if argv[0] == "skill":
            recap = Path(_opt(argv, "--recap"))
            body = json.loads(recap.read_text(encoding="utf-8"))["body"]
            _, claims, story = self.stories[body]
            evidence = Recap("Lafayette", body, "November 3, 2026", "v", claims)
            save_recap(evidence, recap.with_name("story-recap.json"))
            save_article(evidence, story, Path(_opt(argv, "--out")))
            return 0
        roundup = "-roundup" in Path(_opt(argv, "--recap")).parent.name
        if argv[0] == "from-stories" and self.old:
            stories = [
                roundup_mod.load_story(Path(argv[i + 1]))
                for i, arg in enumerate(argv)
                if arg == "--story"
            ]
            article, merged = roundup_mod.build(stories)
            save_recap(merged, Path(_opt(argv, "--recap")).with_name("story-recap.json"))
            save_article(merged, article, Path(_opt(argv, "--out")))
            return 0
        if argv[0] == "stage" and roundup:
            self.roundup_stage = list(argv)
            if self.old:
                article_main([a for a in argv if a != "--require-published"])
                return 1
        return article_main(argv)


def _settings(tmp_path, **kw):
    city = tmp_path / "city"
    (city / "rosters").mkdir(parents=True, exist_ok=True)
    (city / "roster.json").write_text(
        json.dumps({"body": COUNCIL, "members": []}), encoding="utf-8"
    )
    (city / "rosters" / "planning-commission.json").write_text(
        json.dumps({"body": PZ, "members": []}), encoding="utf-8"
    )
    return Settings(city=city, work=tmp_path / "work", db=tmp_path / "desk.db", **kw)


def _week(settings, run):
    if not run.old:
        return run_week(settings, MEETINGS, LAST, run.steps())
    # The run as it was before the fix did not hold what it left waiting either.
    with mock.patch.object(run_module, "_hold_stopped_stories", lambda report, settings: None):
        return run_week(settings, MEETINGS, LAST, run.steps())


def _next_week(settings, run):
    return run_week(settings, [], LAST + timedelta(days=7), run.steps())


def _items(settings):
    with ReviewStore(settings.db) as store:
        return [i for i in store.list_items("published") if i.meeting_id == ROUNDUP_ID], [
            i for i in store.list_items() if i.meeting_id == ROUNDUP_ID
        ]


def _roundup(settings):
    _, items = _items(settings)
    assert len(items) == 1, "one roundup item, never a duplicate"
    return items[0]


def _article(item):
    assert item.article is not None
    return item.article


def _every_line_is_from_a_story(article, stories):
    said = {c.text for _, claims, _ in stories.values() for c in claims}
    headlines = {headline for headline, _, _ in stories.values()}
    assert article["headline"] in headlines
    for section in article["sections"]:
        for paragraph in section["paragraphs"]:
            assert paragraph["text"] in said


def _texts(article):
    return [p["text"] for s in article["sections"] for p in s["paragraphs"]]


def test_a_roundup_that_buries_the_news_leads_with_the_story_that_has_it(tmp_path):
    settings = _settings(tmp_path)
    report = _week(settings, Run(NEWS_LEAD))
    assert report.failed == 0, report.lines
    item = _roundup(settings)
    assert item.status == "published"
    assert _article(item)["headline"] == "Board backs Baker farm annexation"
    assert len(_texts(item.article)) == 2
    _every_line_is_from_a_story(item.article, NEWS_LEAD)


def test_a_headline_name_backed_by_a_later_paragraph_carries_that_paragraph(tmp_path):
    before = _settings(tmp_path / "before")
    _week(before, Run(HEADLINE_NAME, before_the_fix=True))
    assert "headline name: name 'April'" in _roundup(before).checks_note
    settings = _settings(tmp_path)
    report = _week(settings, Run(HEADLINE_NAME))
    assert report.failed == 0, report.lines
    item = _roundup(settings)
    assert item.status == "published"
    assert "The code takes effect in April." in _texts(item.article)
    _every_line_is_from_a_story(item.article, HEADLINE_NAME)


def test_a_paragraph_that_fails_in_the_roundup_is_dropped(tmp_path):
    settings = _settings(tmp_path)
    report = _week(settings, Run(PLAIN, spoil={PZ: _extra_paragraph}))
    assert report.failed == 0, report.lines
    item = _roundup(settings)
    assert item.status == "published"
    assert _texts(item.article) == [
        "The council divided on the fire code.",
        "The board reviewed the trail map.",
    ]
    _every_line_is_from_a_story(item.article, PLAIN)


def test_a_paragraph_the_record_check_refuses_is_dropped():
    pages = {"d1p1": DocPage("d1p1", "agenda", "u", 1, "Resolution R-12 concerns the trail.")}
    story = PLAIN[PZ][2]
    paragraph = Paragraph("The board passed Resolution R-99.", ("c01",))
    story = replace(story, sections=(*story.sections, Section(None, (paragraph,))))
    claim = _claim(1, "The board reviewed the trail map. It passed Resolution R-99.")
    recap = Recap("Lafayette", PZ, "November 5, 2026", "v", (claim,))
    kept, dropped = drop_unsupported(recap, story, record=load_record(pages))
    assert [p.text for p in dropped.paragraphs] == [paragraph.text]
    assert [p.text for p in kept.paragraphs] == ["The board reviewed the trail map."]
    # It is the record check that refuses it.
    assert drop_unsupported(recap, story)[1].paragraphs == []


def test_an_unfixable_roundup_is_held_not_public_and_retried(tmp_path):
    settings = _settings(tmp_path)
    run = Run(PLAIN, spoil=BOTH_HEADLINES)
    report = _week(settings, run)
    assert report.failed == 1
    line = next(line for line in report.lines if line.startswith("roundup: failed:"))
    assert '" did not run: headline number: number 400' in line, line
    item = _roundup(settings)
    assert item.status == "held" and item.checks_passed is False
    assert item.note.startswith(DID_NOT_RUN)
    assert _items(settings)[0] == []
    with ReviewStore(settings.db) as store:
        latest = store.history(item.id)[0]
    assert (latest.action, latest.note.startswith(DID_NOT_RUN)) == ("held", True)

    # Still failing next week: still held, the same item.
    again = _next_week(settings, Run(PLAIN))
    assert any("did not run" in line for line in again.lines), again.lines
    assert _roundup(settings).status == "held"
    with ReviewStore(settings.db) as store:
        assert store.history(item.id)[0].action == "held"

    # The cause goes away: the retry publishes that same item.
    run.restore()
    repaired = run_week(settings, [], LAST + timedelta(days=14), Run(PLAIN).steps())
    assert repaired.failed == 0, repaired.lines
    after = _roundup(settings)
    assert (after.id, after.status, after.note) == (item.id, "published", "")


def test_a_retry_repairs_an_old_review_roundup_in_place(tmp_path):
    settings = _settings(tmp_path)
    _week(settings, Run(NEWS_LEAD, before_the_fix=True))
    old = _roundup(settings)
    assert (old.status, old.checks_passed) == ("review", False)
    assert "lead news_lead: " in old.checks_note and "claim m" in old.checks_note

    run = Run(NEWS_LEAD)
    report = _next_week(settings, run)
    assert report.failed == 0, report.lines
    assert "--recheck" in run.roundup_stage and "--repair" in run.roundup_stage
    item = _roundup(settings)
    assert (item.id, item.status) == (old.id, "published")
    assert item.title == _article(item)["headline"] == "Board backs Baker farm annexation"


def test_a_retry_leaves_an_item_an_editor_touched(tmp_path):
    for touch in ("edit", "hold", "kill"):
        settings = _settings(tmp_path / touch)
        _week(settings, Run(NEWS_LEAD, before_the_fix=True))
        old = _roundup(settings)
        with ReviewStore(settings.db) as store:
            if touch == "edit":
                store.update_content(old.id, article={**_article(old), "headline": "My headline"})
            elif touch == "hold":
                store.hold(old.id)
            else:
                store.kill(old.id)
        before = _roundup(settings)
        _next_week(settings, Run(NEWS_LEAD))
        after = _roundup(settings)
        assert (after.status, after.article) == (before.status, before.article), touch


def test_an_editor_hold_after_the_systems_is_not_retried(tmp_path):
    settings = _settings(tmp_path)
    run = Run(PLAIN, spoil=BOTH_HEADLINES)
    _week(settings, run)
    item = _roundup(settings)
    with ReviewStore(settings.db) as store:
        store.update_content(item.id, article={**_article(item), "headline": "My headline"})
        store.hold(item.id)
    before = _roundup(settings)
    run.restore()
    _next_week(settings, Run(PLAIN))
    after = _roundup(settings)
    assert (after.status, after.article) == ("held", before.article)


def test_a_review_only_roundup_still_waits_in_review(tmp_path):
    settings = replace(_settings(tmp_path), review_only=True)
    _week(settings, Run(PLAIN, spoil=BOTH_HEADLINES))
    item = _roundup(settings)
    assert (item.status, item.checks_passed) == ("review", False)


# ----- a document brief -------------------------------------------------------------------


def _brief(tmp_path, cited_pages: list[bool], subject: str = "trail"):
    folder = tmp_path / "meeting"
    folder.mkdir()
    texts = [
        "The council is set to consider the trail plan.",
        "The council is set to consider the park plan.",
        "The council is set to consider the barn plan.",
    ]
    claims = tuple(_claim(n, text) for n, text in enumerate(texts, 1))
    recap = Recap("Longmont", COUNCIL, "November 3, 2026", "brief-1", claims)
    save_recap(recap, folder / "recap.json")
    page = {"page": 1, "text": " ".join(texts)}
    documents = [{"kind": "agenda", "url": "u", "sha256": "x", "pages": [page]}]
    (folder / "documents.json").write_text(
        json.dumps({"format": 1, "documents": documents}), encoding="utf-8"
    )
    paragraphs = tuple(
        Paragraph(c.text, (c.id,), ("d1p1",) if paged else ())
        for c, paged in zip(claims, cited_pages, strict=True)
    )
    article = Article(
        headline=f"Council to consider {subject} plan",
        dek="",
        sections=(Section(None, paragraphs),),
        brief="From the agenda",
    )
    save_recap(recap, folder / "story-recap.json")
    save_article(recap, article, folder / "article", load_documents(folder / "documents.json"))
    argv = [
        "stage",
        "--db",
        str(tmp_path / "desk.db"),
        "--recap",
        str(folder / "recap.json"),
        "--article",
        str(folder / "article.json"),
        "--documents",
        str(folder / "documents.json"),
        "--require-published",
    ]
    return folder, argv


def _only_item(tmp_path):
    with ReviewStore(tmp_path / "desk.db") as store:
        (item,) = store.list_items()
    return item


def test_a_briefs_uncited_paragraph_is_dropped_on_retry(tmp_path):
    folder, argv = _brief(tmp_path, [True, False, True])
    assert article_main(argv) == 1
    held = _only_item(tmp_path)
    assert held.status == "held" and "uncited_page" in held.note

    assert article_main([*argv, "--recheck", "--repair"]) == 0
    item = _only_item(tmp_path)
    assert (item.id, item.status) == (held.id, "published")
    assert len(_texts(item.article)) == 2
    saved = json.loads((folder / "article.json").read_text(encoding="utf-8"))
    assert len(saved["sections"][0]["paragraphs"]) == 2


def test_a_brief_with_too_little_left_does_not_run(tmp_path):
    _, argv = _brief(tmp_path, [True, False, False])
    assert article_main(argv) == 1
    assert article_main([*argv, "--recheck", "--repair"]) == 1
    item = _only_item(tmp_path)
    assert item.status == "held" and len(_texts(item.article)) == 3


# ----- a repair must not leave a heading over other news ------------------------------------

#: Neither story is the bigger news, so the council's leads. Each has a second paragraph on
#: something else.
TWO_TOPICS = {
    COUNCIL: _story(
        "Council reviews the barns",
        [
            _claim(1, "The council reviewed the barns."),
            _claim(2, "The council toured the depot."),
        ],
    ),
    PZ: _story(
        "Board reviews the trail map",
        [
            _claim(1, "The board reviewed the trail map."),
            _claim(2, "The board toured the library."),
        ],
    ),
}


def _bad_lead(data):
    paragraph = data["sections"][0]["paragraphs"][0]
    paragraph["text"] = "It counted 400. " + paragraph["text"]


def test_a_roundup_whose_lead_paragraph_is_dropped_leads_with_another_story(tmp_path):
    settings = _settings(tmp_path)
    report = _week(settings, Run(TWO_TOPICS, spoil={COUNCIL: _bad_lead}))
    assert report.failed == 0, report.lines
    item = _roundup(settings)
    assert item.status == "published"
    assert _article(item)["headline"] == "Board reviews the trail map"
    # The council's heading would now stand over the depot, which it is not about.
    assert [s["heading"] for s in _article(item)["sections"]] == [""]
    assert "The council toured the depot." not in _texts(_article(item))


def test_a_section_whose_heading_lost_its_paragraph_is_dropped(tmp_path):
    settings = _settings(tmp_path)
    report = _week(settings, Run(TWO_TOPICS, spoil={PZ: _bad_lead}))
    assert report.failed == 0, report.lines
    item = _roundup(settings)
    assert item.status == "published"
    assert _article(item)["headline"] == "Council reviews the barns"
    assert "Board reviews the trail map" not in [s["heading"] for s in _article(item)["sections"]]
    assert "The board toured the library." not in _texts(_article(item))


@pytest.mark.parametrize(
    ("subject", "pages"),
    [("trail", [False, True, True]), ("barn", [True, True, False])],
    ids=["lead dropped", "the headline's paragraph dropped"],
)
def test_a_brief_that_loses_what_its_headline_says_does_not_run(tmp_path, subject, pages):
    _, argv = _brief(tmp_path, pages, subject)
    assert article_main(argv) == 1
    assert article_main([*argv, "--recheck", "--repair"]) == 1
    item = _only_item(tmp_path)
    assert item.status == "held" and len(_texts(_article(item))) == 3


# ----- the editor's word, the end of a run, and a retry with nothing to build ----------------


def _failed_draft(settings, meeting_id, **kw):
    """A failing article put on the desk as an automatic run stages one, not yet held."""
    note = "CHECK RESULT: FAIL\nArticle: 1 sections\n  lead news_lead: no news\n"
    fields = {
        "kind": "article",
        "meeting_id": meeting_id,
        "title": meeting_id,
        "meeting_date": "November 3, 2026",
        "article": {"headline": meeting_id, "sections": [{"paragraphs": [{"text": "x"}]}]},
        "checks_passed": False,
        "checks_note": note,
        "auto_publish": True,
    }
    with ReviewStore(settings.db) as store:
        return store.add_item(**{**fields, **kw})


def test_an_editors_hold_on_a_system_hold_is_recorded_and_stops_every_retry(tmp_path):
    settings = _settings(tmp_path)
    run = Run(PLAIN, spoil=BOTH_HEADLINES)
    _week(settings, run)
    item = _roundup(settings)
    with ReviewStore(settings.db) as store:
        assert store.hold(item.id, "not this one")
        latest = store.history(item.id)[0]
        assert (latest.action, latest.note) == ("held", "not this one")
        assert not store.hold(item.id), "a second editor hold changes nothing"
    run.restore()
    _next_week(settings, Run(PLAIN))
    after = _roundup(settings)
    assert (after.status, after.note, after.article) == ("held", "not this one", item.article)


def test_a_redo_does_not_publish_over_an_editors_hold_of_a_system_hold(tmp_path):
    settings = _settings(tmp_path)
    item = _failed_draft(settings, "m-1")
    with ReviewStore(settings.db) as store:
        store.hold_did_not_run(item.id, "lead news_lead: no news")
        store.hold(item.id)
        redone = store.replace_staged(
            "m-1", kind="article", passed=True, report="ok", article=item.article
        )
    assert redone.status == "held"


def test_a_system_hold_is_refused_for_an_item_an_editor_saved(tmp_path):
    settings = _settings(tmp_path)
    item = _failed_draft(settings, "m-1")
    with ReviewStore(settings.db) as store:
        store.update_content(item.id, article={**_article(item), "headline": "Mine"}, note="my fix")
        before = store.get_item(item.id)
        after = store.hold_did_not_run(item.id, "too late")
    assert before is not None
    assert (after.status, after.note, after.article) == ("review", "my fix", before.article)


def test_the_end_of_a_run_holds_what_is_left_waiting(tmp_path):
    settings = _settings(tmp_path)
    _week(settings, Run(NEWS_LEAD, before_the_fix=True))
    state = settings.work / "weekly-state.json"
    data = json.loads(state.read_text(encoding="utf-8"))
    data["roundups"][LAST.isoformat()]["attempts"] = 3
    state.write_text(json.dumps(data), encoding="utf-8")
    old = _roundup(settings)
    cut_off = _failed_draft(settings, "cut-off")  # the run stopped between staging and holding
    review_only = _failed_draft(settings, "review-only", auto_publish=False)
    passed = _failed_draft(settings, "passed", auto_publish=False, checks_passed=True)
    edited = _failed_draft(settings, "edited")
    episode = _failed_draft(settings, "ep", kind="episode", article=None)
    with ReviewStore(settings.db) as store:
        store.update_content(edited.id, article={**_article(edited), "headline": "Mine"})

    def statuses(*items):
        with ReviewStore(settings.db) as store:
            return [store.get_item(i.id).status for i in items]  # type: ignore[union-attr]

    for skipped in (
        run_week(settings, [], LAST + timedelta(days=7), Run(PLAIN).steps(), limit=1),
        _next_week(replace(settings, review_only=True), Run(PLAIN)),
        _next_week(replace(settings, redo=("nothing",)), Run(PLAIN)),
    ):
        assert statuses(old, cut_off) == ["review", "review"], skipped.lines

    report = _next_week(settings, Run(PLAIN))
    assert statuses(old, cut_off) == ["held", "held"]
    assert statuses(review_only, passed, edited, episode) == ["review"] * 4
    said = [line for line in report.lines if "did not run" in line]
    assert len(said) == 2, report.lines
    assert '"cut-off" did not run: lead news_lead: no news' in said


def test_a_retry_with_no_meeting_stories_fails_like_any_step(tmp_path):
    settings = _settings(tmp_path)
    _week(settings, Run(NEWS_LEAD, before_the_fix=True))
    state = settings.work / "weekly-state.json"
    data = json.loads(state.read_text(encoding="utf-8"))
    for entry in data["meetings"].values():
        del entry["article"]
    state.write_text(json.dumps(data), encoding="utf-8")
    report = _next_week(settings, Run(NEWS_LEAD))
    assert any("no saved meeting stories" in line for line in report.lines), report.lines


def _news_only_in_the_dek():
    """NEWS_LEAD, but the annexation story states its news in the dek alone."""
    _, claims, story = NEWS_LEAD[PZ]
    claims = (_claim(1, "The board met."), replace(claims[0], id="c02"))
    paragraphs = tuple(Paragraph(c.text, (c.id,)) for c in claims)
    story = replace(
        story,
        headline="Board meets",
        dek="The board backed the Baker farm annexation.",
        sections=(Section(None, paragraphs),),
    )
    return {COUNCIL: NEWS_LEAD[COUNCIL], PZ: ("Board meets", claims, story)}


def test_news_stated_only_in_a_dek_prints_it_over_that_whole_story(tmp_path):
    stories = _news_only_in_the_dek()
    settings = _settings(tmp_path)
    report = _week(settings, Run(stories))
    assert report.failed == 0, report.lines
    article = _article(_roundup(settings))
    assert article["dek"] == "The board backed the Baker farm annexation."
    assert {c.text for c in stories[PZ][1]} <= set(_texts(article))


def test_a_dek_is_not_printed_once_its_story_lost_a_paragraph(tmp_path):
    def bad_first(data):
        paragraph = data["sections"][0]["paragraphs"][1]
        paragraph["text"] = "It counted 400. " + paragraph["text"]

    settings = _settings(tmp_path)
    _week(settings, Run(_news_only_in_the_dek(), spoil={PZ: bad_first}))
    assert _roundup(settings).status == "held"


# ----- a story the editor killed, met again by the weekly retry ------------------------------


@pytest.mark.parametrize("first_held", [True, False])
def test_a_killed_story_stays_killed_through_the_weekly_retry(tmp_path, first_held):
    settings = _settings(tmp_path)
    if first_held:  # the system held it as "did not run", then the editor killed it
        run = Run(PLAIN, spoil=BOTH_HEADLINES)
        _week(settings, run)
        assert _roundup(settings).note.startswith(DID_NOT_RUN)
        run.restore()
    else:
        _week(settings, Run(NEWS_LEAD, before_the_fix=True))
    old = _roundup(settings)
    with ReviewStore(settings.db) as store:
        assert store.kill(old.id)
    report = _next_week(settings, Run(PLAIN if first_held else NEWS_LEAD))
    assert report.failed == 0, report.lines
    after = _roundup(settings)
    assert (after.id, after.status, after.article) == (old.id, "killed", old.article)


def _kill_a_story_that_did_not_run_then_run_again(tmp_path):
    settings = _settings(tmp_path)

    class Spoiled(Run):
        def article(self, argv):
            done = super().article(argv)
            recap = Path(_opt(argv, "--recap")) if argv[0] == "skill" else None
            if recap and json.loads(recap.read_text(encoding="utf-8"))["body"] == COUNCIL:
                path = Path(_opt(argv, "--out")).with_suffix(".json")
                data = json.loads(path.read_text(encoding="utf-8"))
                _bad_headline(data)
                path.write_text(json.dumps(data), encoding="utf-8")
            return done

    first = _week(settings, Spoiled(PLAIN))
    assert first.failed, first.lines
    with ReviewStore(settings.db) as store:
        held = store.item_for(MEETINGS[0].video, "article")
        assert held is not None and held.note.startswith(DID_NOT_RUN), first.lines
        assert store.kill(held.id)
    report = run_week(settings, MEETINGS, LAST, Run(PLAIN).steps())
    with ReviewStore(settings.db) as store:
        after = store.get_item(held.id)
    assert after is not None
    return held, after, report


def test_a_killed_meeting_story_stays_killed_when_its_meeting_is_run_again(tmp_path):
    held, after, report = _kill_a_story_that_did_not_run_then_run_again(tmp_path)
    assert (after.status, after.article) == ("killed", held.article)
    assert not any(line.startswith("2026-11-03") and "failed" in line for line in report.lines)


@pytest.mark.xfail(
    strict=True,
    reason="Known defect: the roundup is built from a killed story's saved file, and fails on it",
)
def test_a_killed_meeting_story_does_not_fail_the_run_that_meets_it(tmp_path):
    _, _, report = _kill_a_story_that_did_not_run_then_run_again(tmp_path)
    assert report.failed == 0, report.lines
