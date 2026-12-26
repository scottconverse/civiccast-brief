"""Command line for the article writer.

    python -m civiccast_brief.article write --recap recap.json --city cities/longmont --out run/article
    python -m civiccast_brief.article check --recap recap.json --article run/article.json
    python -m civiccast_brief.article title --recap roundup/recap.json --city cities/longmont
    python -m civiccast_brief.article stage --db desk.db --recap recap.json --article run/article.json

``write`` picks the model from the city's ``models.json`` (task "article", the recap's body), or
from ``--model provider:model``. It writes, checks, and when the check fails it writes once more
with the report as feedback. A paragraph that still fails is dropped. It saves ``article.json``
(paragraphs with their video citations) and ``article.md``. Exit 0 when the saved article passes.

``write``, ``check`` and ``stage`` read the meeting's documents from ``--documents`` (default:
``documents.json`` next to the recap, when it is there). A paragraph may then cite document
pages as well as claims, and the check looks in the cited pages too.

``title`` writes a checked episode title (model task "roundup") to ``title.json`` next to the
recap. Exit 1 and no file when no draft passes; the episode then keeps its dated title.

``stage`` checks a saved story again and puts it on the editor desk as an article item. The
check result goes with it: a passing story is published at once, a failing one is held in
review; ``episode assemble --article`` then adds the published story to the episode.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from civiccast_brief import models
from civiccast_brief.article import golden, ground, skill
from civiccast_brief.article.introduce import introduce
from civiccast_brief.article.meeting_files import (
    _documents_data,
    _meeting_record,
    _pages,
    _people,
    _record_pages,
    _roster,
    _segments,
    _votes_and_members,
)
from civiccast_brief.article.names import (
    People,
    repair_article,
)
from civiccast_brief.article.terms import load_record, repair_terms
from civiccast_brief.article.title import save_title, write_title
from civiccast_brief.article.writer import (
    Article,
    ArticleFormatError,
    Dropped,
    Issue,
    article_to_dict,
    caption_windows,
    check_article,
    cited_recap,
    claim_speakers,
    condense_announcements,
    drop_unsupported,
    keeps_heading,
    keeps_headline,
    lead_is_routine,
    limit_interviews,
    load_article,
    merge_announcements,
    missing_money,
    printed_parts,
    save_article,
    story_too_short,
    story_words,
    top_news,
    write_article,
)
from civiccast_brief.review.desk import stage_item
from civiccast_brief.review.store import ReviewError, ReviewStore, first_failure
from civiccast_brief.script import llm
from civiccast_brief.script.checker import header_text
from civiccast_brief.script.recap import Recap, load_recap, named_bodies, save_recap
from civiccast_brief.script.writer import ROUNDUP_ID

#: The note for a story that passes the check but is thinner than the facts support.
LENGTH_NOTE = (
    "The story passed the check but is too thin. Write it again with two to four full sentences "
    "in every paragraph and the detail the claims and captions give (what each item does, who "
    "spoke, the numbers, who voted how), to 600 words or more. Add no fact the claims and "
    "captions do not state, and cite the claim for every detail."
)


def _complete(args: argparse.Namespace, body: str, task: str = "article") -> Callable[[str], str]:
    if args.model:
        provider, model = models.split_pick(args.model)
        inner = (
            models.claude_complete(model, task=task, body=body)
            if provider == "claude"
            else models.ollama_complete(model, task=task, body=body)
        )
    else:
        inner = models.complete_for(args.city, task, body)

    def complete(prompt: str) -> str:
        text, receipt = inner(prompt)
        print(f"model: {receipt}", file=sys.stderr)
        return text

    return complete


def _with_media(args: argparse.Namespace, recap):
    """The meeting's own media address, so a non-YouTube meeting's cites link to real video.

    The recap file may predate ``media_url``; the run's ``transcript.json`` source still holds it.
    """
    if recap.media_url or recap.video_id == ROUNDUP_ID:
        return recap
    path = args.transcript or args.recap.with_name("transcript.json")
    if not path.exists():
        return recap
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return recap
    media = str((data.get("source") or {}).get("media_url") or "")
    return replace(recap, media_url=media) if media else recap


def _recorded(
    args: argparse.Namespace, recap
) -> tuple[dict[str, str] | None, dict[str, str] | None]:
    """The caption windows and the record's names for the lines claims start on."""
    segments = None if recap.video_id == ROUNDUP_ID else _segments(args, recap)
    if not segments:
        return None, None
    roster = _roster(args, recap)
    # The names first: labelling the transcript in place also names the caption windows.
    speakers = claim_speakers(recap, segments, roster) if roster is not None else None
    return caption_windows(recap, segments), speakers


def _repair(
    article,
    people: People,
    record=None,
    recap=None,
    *,
    quiet: bool = False,
    add_seat_names: bool = True,
):
    """Print the record's spelling in place of each mangled name, and a role for a name the
    record does not hold. A garbled resolution number or item name takes the record's form.

    ``recap`` supplies the cited claims; a word they use is not rewritten as a garbled term.
    ``add_seat_names=False`` (the skill story path) never adds a roster name to a sentence
    that named only the seat; the seat stays as written."""
    article, changes = repair_article(article, people, add_seat_names=add_seat_names)
    if changes and not quiet:
        for change in changes:
            print(f"name check: {change}", file=sys.stderr)
    known = [text for claim in recap.claims for text in (claim.text, claim.topic)] if recap else []
    # The quoted transcript too: a word it prints in lower case is an ordinary word, not a
    # mis-heard name, even when the paraphrase beside it never repeats the word.
    spoken = [claim.quote for claim in recap.claims] if recap else []
    article, terms = repair_terms(article, record, known, spoken)
    if terms and not quiet:
        for change in terms:
            print(f"term check: {change}", file=sys.stderr)
    return article


def _write(args: argparse.Namespace) -> int:
    recap = _with_media(args, load_recap(args.recap))
    roundup = recap.video_id == ROUNDUP_ID
    complete = _complete(args, recap.body, task="roundup" if roundup else "article")
    windows, speakers = (None, None) if roundup else _recorded(args, recap)
    pages = None if roundup else _pages(args)
    record_pages = _record_pages(args, recap)
    record = load_record(record_pages)
    people = _people(args, recap, pages)
    try:
        article = write_article(
            recap,
            complete,
            windows=windows,
            pages=pages,
            roundup=roundup,
            speakers=speakers,
            people=people,
        )
        article = _repair(article, people, record, recap)
        report = check_article(recap, article, windows, pages, speakers, people, record)
        # Every draft is kept: a rewrite can be shorter and worse, and the first draft may
        # pass once its unsupported paragraphs are dropped.
        candidates = [article]
        routine = lead_is_routine(recap, article)
        if not report.passed:
            print("first draft failed the check; writing again with the report", file=sys.stderr)
            print(report.render(), file=sys.stderr)
            article = write_article(
                recap,
                complete,
                feedback=report.render(),
                windows=windows,
                pages=pages,
                roundup=roundup,
                speakers=speakers,
                people=people,
            )
            article = _repair(article, people, record, recap)
            candidates.append(article)
            report = check_article(recap, article, windows, pages, speakers, people, record)
            routine = lead_is_routine(recap, article)
        if routine is not None:
            # The story is valid but buries the news. Ask once more for the lead the record shows.
            print(f"the lead is routine; the news is {routine}", file=sys.stderr)
            note = (
                f"The lead rests on routine agenda items, but {routine} is the meeting's news. "
                "Rewrite so the first section leads with it, and move the routine items to "
                '"Also on the agenda". Every rule above still holds.'
            )
            article = write_article(
                recap,
                complete,
                feedback=note,
                windows=windows,
                pages=pages,
                roundup=roundup,
                speakers=speakers,
                people=people,
            )
            article = _repair(article, people, record, recap)
            candidates.append(article)
            report = check_article(recap, article, windows, pages, speakers, people, record)
        if report.passed and story_too_short(recap, article):
            # A valid but thin story. Ask once for the length the meeting supports.
            print("the story is too short; writing once more", file=sys.stderr)
            note = LENGTH_NOTE
            article = write_article(
                recap,
                complete,
                feedback=note,
                windows=windows,
                pages=pages,
                roundup=roundup,
                speakers=speakers,
                people=people,
            )
            article = _repair(article, people, record, recap)
            report = check_article(recap, article, windows, pages, speakers, people, record)
    except (models.ModelCallError, llm.ModelError, ArticleFormatError) as exc:
        print(f"write failed: {exc}", file=sys.stderr)
        return 1
    if not report.passed:
        # Trim every draft and take the longest that passes. A rewrite can lose the news the
        # first draft had; the first draft, minus its unsupported paragraphs, may still pass.
        attempts = []
        for candidate in candidates:
            kept, dropped = drop_unsupported(
                recap, candidate, windows, pages, speakers, people, record
            )
            attempts.append(
                (
                    kept,
                    dropped,
                    check_article(recap, kept, windows, pages, speakers, people, record),
                )
            )
        passing = [attempt for attempt in attempts if attempt[2].passed]
        article, dropped, report = (
            max(passing, key=lambda attempt: story_words(attempt[0])) if passing else attempts[-1]
        )
        for line in dropped.lines():
            print(line, file=sys.stderr)
        if report.passed and story_too_short(recap, article):
            # Dropping the unsupported parts can leave a thin story. Ask once for a longer one
            # that passes; keep the shorter passing story when the longer draft does not.
            print("the checked story is too short; writing once more", file=sys.stderr)
            try:
                longer = write_article(
                    recap,
                    complete,
                    feedback=LENGTH_NOTE,
                    windows=windows,
                    pages=pages,
                    roundup=roundup,
                    speakers=speakers,
                    people=people,
                )
            except (models.ModelCallError, llm.ModelError, ArticleFormatError) as exc:
                print(f"the longer rewrite failed: {exc}", file=sys.stderr)
            else:
                longer = _repair(longer, people, record, recap)
                longer_report = check_article(
                    recap, longer, windows, pages, speakers, people, record
                )
                if longer_report.passed and story_words(longer) > story_words(article):
                    article, report = longer, longer_report
    if report.passed:
        missing = missing_money(recap, article)
        if missing:
            # A dollar figure a claim states is a fact the story owes the reader. Ask once for
            # a draft that carries it; keep the checked story when the new draft does not.
            print(f"the story leaves out money facts: {', '.join(missing)}", file=sys.stderr)
            note = (
                "The story passed the check but left out money facts the meeting states. "
                "Write it again and include each of these with the claim that states it, "
                "in a full paragraph: " + "; ".join(missing) + ". " + LENGTH_NOTE
            )
            try:
                fuller = write_article(
                    recap,
                    complete,
                    feedback=note,
                    windows=windows,
                    pages=pages,
                    roundup=roundup,
                    speakers=speakers,
                    people=people,
                )
            except (models.ModelCallError, llm.ModelError, ArticleFormatError) as exc:
                print(f"the money rewrite failed: {exc}", file=sys.stderr)
            else:
                fuller = _repair(fuller, people, record, recap)
                fuller_report = check_article(
                    recap, fuller, windows, pages, speakers, people, record
                )
                if fuller_report.passed and len(missing_money(recap, fuller)) < len(missing):
                    article, report = fuller, fuller_report
    article, moved = merge_announcements(article, roundup)
    for line in moved:
        print(f"structure: {line}", file=sys.stderr)
    article, condensed = condense_announcements(article, roundup)
    for line in condensed:
        print(f"structure: {line}", file=sys.stderr)
    article, shortened = limit_interviews(article)
    for line in shortened:
        print(f"structure: {line}", file=sys.stderr)
    json_path, md_path = save_article(recap, article, args.out, pages, people)
    print(f"wrote {json_path} and {md_path}")
    print(report.render())
    return 0 if report.passed and article.paragraphs else 1


def _title(args: argparse.Namespace) -> int:
    recap = _with_media(args, load_recap(args.recap))
    complete = _complete(args, recap.body, task="roundup")
    try:
        title = write_title(recap, complete, log=lambda m: print(m, file=sys.stderr))
    except (models.ModelCallError, llm.ModelError) as exc:
        print(f"title failed: {exc}", file=sys.stderr)
        return 1
    if title is None:
        print("no title passed the check; the episode keeps its dated title", file=sys.stderr)
        return 1
    out = save_title(title, args.out or args.recap.with_name("title.json"))
    print(f"wrote {out}: {title.text}")
    return 0


def _skill(args: argparse.Namespace) -> int:
    """Write the story by running the vendored report-local-news skill, TownReporter's way."""
    recap = _with_media(args, load_recap(args.recap))
    roundup = recap.video_id == ROUNDUP_ID
    if roundup:
        print(
            "skill write is for one meeting; a roundup is built from its stories", file=sys.stderr
        )
        return 1
    data = _documents_data(args)
    pages = _pages(args)
    brief = str(getattr(args, "brief", "") or "")
    # A document brief has no video and no transcript: its only record is documents.txt.
    segments = [] if brief else (_segments(args, recap) or [])
    lines = [
        skill.TranscriptLine(float(getattr(s, "start", 0)), str(getattr(s, "text", "")))
        for s in segments
    ]
    media = getattr(recap, "video_url", None) or recap.media_url or ""
    people = _people(args, recap, pages)
    record = load_record(_record_pages(args, recap))
    windows, speakers = (None, None) if brief else _recorded(args, recap)
    votes, member_names = _votes_and_members(args, recap, data, segments, people, pages)
    roster_txt = (
        "Members (the record's spellings):\n"
        + "\n".join(f"- {name}" for name in member_names)
        + "\n"
    )
    shown = _meeting_record(args, recap, votes, people, pages, brief=bool(brief))
    read = _reading(shown, ground.second_reader(recap.body))

    def drop(draft: _Draft) -> tuple[Article, Dropped]:
        return drop_unsupported(
            draft.evidence,
            draft.article,
            windows,
            pages,
            speakers,
            people,
            record,
            skill_evidence=True,
            document_brief=bool(brief),
            grounding=draft.check,
        )

    work = args.work or args.out.parent / "skill"
    today = args.today or datetime.now().strftime("%A, %b. %d, %Y")
    desk_rules = skill_desk_rules(recap)
    if brief:
        desk_rules = "\n".join(
            [
                desk_rules,
                (
                    "- This meeting has no video. Write only from documents.txt; every paragraph "
                    "must end its CLAIMS AND SOURCES Source line with the document name and page "
                    '(for example "agenda, page 3" or "minutes, page 2").'
                ),
                (
                    "- The agenda shows what the body is SCHEDULED to consider. Never say it "
                    "approved, passed, voted, denied, adopted or decided anything."
                    if brief == "agenda"
                    else "- The minutes record what the body decided; give each vote's tally "
                    "exactly as the minutes print it."
                ),
            ]
        )
    attempts = 0
    feedback = ""
    run = None
    article = None
    report = None
    candidates = []
    evidence_recap = recap
    chosen_story = None
    check = ground.StoryCheck()
    # A saved story reads the same the second time.
    limit = 1 if args.story is not None else 2
    while attempts < limit:
        attempts += 1
        print(f"skill run {attempts} in {work}", file=sys.stderr)
        if args.story is not None:
            text = args.story.read_text(encoding="utf-8")
            run = skill.SkillRun(
                True,
                work,
                story=skill.parse_skill_story(text),
                version=skill.skill_version(),
            )
        else:
            run = skill.run_skill(
                folder=work,
                title=str(data_meta(args, "title", recap.body)),
                date=recap.meeting_date,
                media=media,
                segments=lines,
                documents=skill.documents_text(data),
                minutes_votes=votes,
                roster=roster_txt,
                today=today,
                model=args.model,
                feedback=feedback,
                desk_rules=desk_rules,
                brief=brief,
            )
        fell_back = run.model and run.model != args.model
        receipt = (
            f", model {run.model} fallback_from=claude:{args.model} reason={run.fallback_reason}"
            if fell_back
            else ""
        )
        print(
            f"skill run {attempts}: {'ok' if run.ok else run.error} "
            f"({run.seconds:.0f}s, skill {run.version or '?'}{receipt})",
            file=sys.stderr,
        )
        if not run.ok or run.story is None:
            print(f"skill write failed: {run.error}", file=sys.stderr)
            return 1
        article, story_claims = skill.article_from_skill(run.story, recap, segments, pages)
        if brief:
            article = replace(
                article, brief="From the agenda" if brief == "agenda" else "From the minutes"
            )
        # Each run restarts the skill's claim ids at s01, so a draft keeps its own recap: the
        # fallback below must judge a draft against the claims it was written with.
        evidence_recap = replace(recap, claims=(*recap.claims, *story_claims))
        # A person's name prints only when the roster or the documents hold it. The skill's
        # captions-only names are replaced with a role, and a record name takes the record's
        # spelling; the sentence and its facts stay. A seat-only mention is never filled in
        # from the roster here: the roster may be stale after an election.
        article = _repair(article, people, record, evidence_recap, add_seat_names=False)
        # Shaped before it is read: a paragraph moved later would stand beside other words.
        article = _structured(article)
        # The story's claims are the writer's word. A second reader checks every printed line
        # against the record, and only what it finds there becomes the story's evidence.
        entries = skill.parse_claims(run.story.claims)
        prior = ground.StoryCheck(
            claims=tuple(
                (claim.id, claim.text, entry.sources)
                for claim, entry in zip(story_claims, entries, strict=True)
            )
        )
        draft = read(_Draft(article, prior, evidence_recap))
        article, check, evidence_recap = draft.article, draft.check, draft.evidence
        report = check_article(
            evidence_recap,
            article,
            windows,
            pages,
            speakers,
            people,
            record,
            skill_evidence=True,
            document_brief=bool(brief),
            agenda_only=brief == "agenda",
            grounding=check,
        )
        check.tell_once(report)
        if check.unread(article):
            # The model could not answer. Another draft would not change that: the story is
            # saved and held, and the stage step (or the next run) asks again.
            print(report.render(), file=sys.stderr)
            break
        candidates.append((draft, run.story))
        if report.passed and args.fixture is not None:
            fixture = golden.load_fixture_file(args.fixture)
            scored = golden.score(
                golden.StoryText(
                    headline=article.headline,
                    dek=article.dek,
                    body="\n\n".join(p.text for p in article.paragraphs),
                ),
                fixture,
            )
            if not scored.pass_:
                print(golden.format_verdicts(scored), file=sys.stderr)
                feedback = (
                    "The golden-fact check failed on facts the record requires. Fix each "
                    "one from the minutes-votes and the packet, and write the whole "
                    "deliverable again:\n" + "\n".join(scored.failures)
                )
                continue
        if report.passed:
            break
        print(report.render(), file=sys.stderr)
        feedback = report.render()
    if not report.passed:
        # The skill's prose may state facts the checked claims do not hold. Drop those
        # paragraphs rather than publish them; the longest passing draft is kept.
        passing = []
        for original, story in candidates:
            draft, dropped = _trim(original, drop, read)
            kept_report = check_article(
                draft.evidence,
                draft.article,
                windows,
                pages,
                speakers,
                people,
                record,
                skill_evidence=True,
                document_brief=bool(brief),
                agenda_only=brief == "agenda",
                grounding=draft.check,
            )
            # A later paragraph can go. The headline, dek and lead are what the story says.
            kept_report.issues.extend(original.check.top_issues(original.article))
            if (
                kept_report.passed
                and _enough_left(original.article, draft.article)
                and (not brief or keeps_headline(original.article, draft.article))
            ):
                passing.append((draft, dropped, kept_report, story))
        if passing:
            draft, dropped, report, chosen_story = max(
                passing, key=lambda a: story_words(a[0].article)
            )
            article, check, evidence_recap = draft.article, draft.check, draft.evidence
            for line in dropped.lines():
                print(line, file=sys.stderr)
    evidence_recap = cited_recap(evidence_recap, article)
    check.save(args.out.with_name(ground.CHECK_NAME))
    story_recap_path = args.out.with_name("story-recap.json")
    save_recap(evidence_recap, story_recap_path)
    print(f"wrote {story_recap_path}", file=sys.stderr)
    json_path, md_path = save_article(evidence_recap, article, args.out, pages, people)
    editor_story = chosen_story if chosen_story is not None else (run.story if run else None)
    if editor_story is not None:
        editor = args.out.with_suffix(".editor.txt")
        editor.write_text(
            (editor_story.editor_file + "\n\n" + editor_story.claims).strip() + "\n",
            encoding="utf-8",
        )
        print(f"wrote {editor}", file=sys.stderr)
    print(f"wrote {json_path} and {md_path}")
    print(report.render())
    return 0 if report.passed and article.paragraphs else 1


@dataclass(frozen=True)
class _Draft:
    """A story, what the second reader found in it, and the evidence it may cite. The one place
    these are kept: each step takes a draft and gives back the next."""

    article: Article
    #: None for a story whose evidence is the meeting's own checked claims.
    check: ground.StoryCheck | None
    evidence: Recap

    @property
    def unread(self) -> str:
        """Why a line has not been read, or "" when all are."""
        return self.check.unread(self.article) if self.check is not None else ""


_Read = Callable[[_Draft], _Draft]

#: A cut story is read again until nothing more fails. One that takes more than this many times its
#: own lines is held as it is: cutting what was not read would throw good paragraphs away.
TRIM_READS = 6


def _log(message: str) -> None:
    print(message, file=sys.stderr)


def _reading(shown: ground.MeetingRecord, reader: models.Complete) -> _Read:
    """Reads every line a draft's check has not settled against one meeting's record."""

    def read(draft: _Draft) -> _Draft:
        article, evidence = draft.article, draft.evidence
        check = ground.check_story(article, evidence.claims, shown, reader, draft.check, log=_log)
        claims = tuple(check.proven_claims(article, evidence.claims))
        return _Draft(ground.rest_on(article, claims), check, replace(evidence, claims=claims))

    return read


def _trim(
    draft: _Draft, drop: Callable[[_Draft], tuple[Article, Dropped]], read: _Read
) -> tuple[_Draft, Dropped]:
    """Drop what fails until nothing does, reading what is left in its new place each time:
    "It passed 6 to 1." must not come to be about the paragraph that now stands before it. Each
    round only shortens the story, so this ends.

    Stops as it is when lines stay unread, since an outage is no reason to drop them, and past
    ``TRIM_READS``. The caller's check then fails, and the story is held.

    A surname whose introduction was cut is given in full, or its sentence goes; a changed line
    is read again like any other."""
    assert draft.check is not None
    cut, whole = Dropped(), draft.article
    start = len(draft.check.lines)
    most = start + TRIM_READS * draft.check.count(draft.article)
    while not draft.unread:
        kept, dropped = drop(draft)
        if kept == draft.article or len(draft.check.lines) > most:
            break
        cut.add(dropped)
        kept, named = introduce(draft.article, kept, whole)
        cut.add(named)
        draft = read(replace(draft, article=kept))
    return draft, cut


def _structured(article: Article, *, roundup: bool = False, quiet: bool = False) -> Article:
    article, moved = merge_announcements(article, roundup)
    article, condensed = condense_announcements(article, roundup)
    article, shortened = limit_interviews(article)
    if not quiet:
        for line in [*moved, *condensed, *shortened]:
            _log(f"structure: {line}")
    return article


def skill_desk_rules(recap: Any) -> str:
    """The desk's own rules for a skill-written story, added to the skill's prompt."""
    rules = [
        (
            "- Never name the person or seat who resigned, recused or is not running again "
            "unless the meeting's documents (packet, minutes) name them for that act. The "
            "captions do not say who is speaking; write 'a council member'."
        ),
        "- Never write 'the same speaker'. Say who spoke only when the record names them.",
    ]
    if recap.body_label:
        rules.append(f"- Refer to the governing body as {named_bodies(recap)}.")
    news = top_news(recap)
    if news is not None:
        claim = recap.claim(news)
        rules.insert(
            0,
            "- The biggest news of this meeting must be stated in the headline and the first "
            f"paragraph: {claim.text}",
        )
    return "\n".join(rules)


def data_meta(args: argparse.Namespace, key: str, fallback: str) -> str:
    path = args.documents or args.recap.with_name("documents.json")
    if not path.exists():
        return fallback
    try:
        return str(json.loads(path.read_text(encoding="utf-8")).get(key) or fallback)
    except (OSError, ValueError):
        return fallback


#: A document brief, or a story that had more than two paragraphs, must keep a lead and at least
#: one paragraph more when it is cut down.
MIN_REPAIRED_PARAGRAPHS = 2


class _StageCheck:
    """The stage step's own preparation and check of one story, so that a repair made before
    staging, or on a retry, is judged exactly as staging judges it."""

    def __init__(self, args: argparse.Namespace, recap, *, read: _Read | None = None):
        self.args, self.recap = args, recap
        self.roundup = recap.video_id == ROUNDUP_ID
        self.windows, self.speakers = _recorded(args, recap)
        self.pages = _pages(args)
        self.record = load_record(_record_pages(args, recap))
        self.people = _people(args, recap, self.pages)
        #: How lines are read. A roundup's are read beside its meetings' records, which only the
        #: step that builds it has; without them a changed roundup stays unread, and is held.
        self._read = read or (self._read_meeting if not self.roundup else lambda d: d)
        self._shown: ground.MeetingRecord | None = None

    def shape(self, draft: _Draft, *, quiet: bool = False) -> _Draft:
        # An older saved story may print a caption's spelling. Staging is the last chance to
        # fix it. A skill-written story keeps the skill path's rule: the seat is not named
        # from the roster, and its own claims are the words the term repair must not rewrite.
        article = _repair(
            draft.article,
            self.people,
            self.record,
            draft.evidence,
            quiet=quiet,
            add_seat_names=draft.check is None,
        )
        return replace(draft, article=_structured(article, roundup=self.roundup, quiet=quiet))

    def shown(self, *, brief: bool = False) -> ground.MeetingRecord:
        """The meeting's own records, as the second reader sees them."""
        if self._shown is None:
            data = _documents_data(self.args)
            segments = _segments(self.args, self.recap) or []
            votes, _ = _votes_and_members(
                self.args, self.recap, data, segments, self.people, self.pages
            )
            self._shown = _meeting_record(
                self.args, self.recap, votes, self.people, self.pages, brief=brief
            )
        return self._shown

    def _read_meeting(self, draft: _Draft) -> _Draft:
        shown = self.shown(brief=bool(draft.article.brief))
        return _reading(shown, ground.second_reader(self.recap.body))(draft)

    def settle(self, draft: _Draft) -> _Draft:
        """Read every line the saved check left unread: the model was down when the story was
        written, or the story is older than the check. Asks nothing when all are settled."""
        assert draft.check is not None
        if not draft.check.claims and (claims := ground.saved_claims(draft.evidence.claims)):
            draft = replace(draft, check=replace(draft.check, claims=claims))
        return self._read(draft)

    def check(self, draft: _Draft):
        article = draft.article
        # A document-only brief carries its own label; its checks follow from it.
        report = check_article(
            draft.evidence,
            article,
            self.windows,
            self.pages,
            self.speakers,
            self.people,
            self.record,
            skill_evidence=draft.check is not None,
            document_brief=bool(article.brief),
            agenda_only=article.brief == "From the agenda",
            grounding=draft.check,
        )
        if draft.check is not None:
            draft.check.tell_once(report)
        return report

    def drop(self, draft: _Draft):
        """The story without the parts that fail, its check, and what was dropped. The check
        fails when too little is left to print."""
        before = draft.article
        if draft.check is None:
            article, dropped = self._cut(draft)
            while article != draft.article:
                article, named = introduce(draft.article, article, before, reread=False)
                dropped.add(named)
                draft = replace(draft, article=article)
                if not named.named and not named.sentences and not named.paragraphs:
                    break
                article, more = self._cut(draft)  # the changed line must pass too
                dropped.add(more)
            report = self.check(draft)
        else:
            draft, dropped = _trim(draft, self._cut, self._read)
            report = self.check(draft)
            report.issues.extend(draft.check.top_issues(before))
        report.issues.extend(_cut_too_far(before, draft.article))
        return draft, report, dropped

    def _cut(self, draft: _Draft) -> tuple[Article, Dropped]:
        kept, dropped = drop_unsupported(
            draft.evidence,
            draft.article,
            self.windows,
            self.pages,
            self.speakers,
            self.people,
            self.record,
            skill_evidence=draft.check is not None,
            document_brief=bool(draft.article.brief),
            headings=not self.roundup,
            grounding=draft.check,
        )
        if self.roundup:
            kept = _without_orphaned_sections(draft, kept)
        return kept, dropped


def _without_orphaned_sections(draft: _Draft, after: Article) -> Article:
    """A roundup section is another meeting's story under its headline. Once the paragraphs
    that headline is about are dropped, or the record does not back it, the whole section goes."""
    from civiccast_brief.article.roundup import ALSO_HEADING

    before = draft.article
    sources = {s.heading: s.paragraphs for s in before.sections if s.heading}
    if draft.check is not None:
        unbacked = {
            part.text
            for part in printed_parts(before)
            if part.kind == "heading" and draft.check.issues(part.where, part.text, part.context)
        }
        after = replace(
            after, sections=tuple(s for s in after.sections if s.heading not in unbacked)
        )
    sections = tuple(
        section
        for section in after.sections
        if not section.heading
        or section.heading == ALSO_HEADING
        or section.paragraphs == sources.get(section.heading)
        or keeps_heading(section.heading, sources.get(section.heading, ()), section.paragraphs)
    )
    return replace(after, sections=sections)


def _enough_left(before, after) -> bool:
    """Whether a cut story is still a story, and not one paragraph left out of many."""
    least = MIN_REPAIRED_PARAGRAPHS if after.brief or len(before.paragraphs) > 2 else 1
    return len(after.paragraphs) >= least


def _cut_too_far(before, after) -> list[Issue]:
    """Why the story left after a cut may not be printed as the story it was."""
    out = []
    if not keeps_headline(before, after):
        out.append(Issue("headline", "lost_support", "the repair dropped what it is about"))
    if not _enough_left(before, after):
        out.append(Issue("story", "too_short", "too little is left to print"))
    return out


def _repaired_roundup(judge: _StageCheck, stories, draft: _Draft, report):
    """A version of a failing roundup that passes the stage check, with what changed, or
    None. The second reader is asked only about lines that get new neighbours.

    First the same roundup without its failing paragraphs. Then each meeting story as the
    lead (the one holding the claim the check names first), with its own headline: its first
    paragraphs or all of them, and only then with its dek. A version that no longer carries
    what its headline is about is not accepted."""
    from civiccast_brief.article import roundup as roundup_mod

    kept, kept_report, dropped = judge.drop(judge.shape(draft, quiet=True))
    if kept_report.passed:
        return kept, dropped.lines()
    named = frozenset(
        int(number) - 1
        for issue in report.issues
        for number in re.findall(r"claim m(\d+)-", issue.message)
    )
    order = roundup_mod.lead_order(stories, named)
    # A story's dek is the last resort, for news it states nowhere else, and it is printed
    # only over the whole of that story: every paragraph it may rest on.
    for dek in (False, True):
        for lead in order:
            source = judge.shape(replace(draft, article=stories[lead].article), quiet=True).article
            passing = []
            for depth in (None,) if dek else (3, None):
                article, _ = roundup_mod.build(stories, lead=lead, depth=depth, dek=dek)
                other = judge.settle(judge.shape(replace(draft, article=article), quiet=True))
                # What was read for one version is not asked again for the next.
                draft = replace(draft, check=other.check)
                lines: list[str] = []
                other_report = judge.check(other)
                if not other_report.passed:
                    other, other_report, dropped = judge.drop(other)
                    lines = dropped.lines()
                # Against the meeting's own story too: a shallow roundup can leave out the
                # paragraph another lead's headline rests on.
                article = other.article
                whole = {p.text for p in source.paragraphs} <= {p.text for p in article.paragraphs}
                if other_report.passed and keeps_headline(source, article) and (whole or not dek):
                    passing.append((other, lines))
            if passing:
                best, lines = max(passing, key=lambda pair: story_words(pair[0].article))
                return best, [f"leads with: {best.article.headline}", *lines]
    return None


def _read_story(args: argparse.Namespace, path: Path):
    """One meeting's saved story with every line read against that meeting's own record.

    A story checked when it was written is not read again. One saved before the check existed,
    or while the model was down, is read now: its meeting's captions and documents are here."""
    from civiccast_brief.article import roundup as roundup_mod

    story = roundup_mod.load_story(path)
    recap_path = path.with_name("recap.json")
    if not recap_path.is_file():
        recap_path = path.with_name("story-recap.json")
    meeting = argparse.Namespace(
        recap=recap_path, city=args.city, transcript=None, documents=None, roster=None
    )
    judge = _StageCheck(meeting, load_recap(recap_path))
    check = ground.load_check(path.with_name(ground.CHECK_NAME))
    return judge, _settled_on_disk(judge, _Draft(story.article, check, story.recap), path)


def _reading_roundup(stories, judges: list[_StageCheck], merged, reader: models.Complete) -> _Read:
    """Reads a roundup's unread lines, each part against the record of the meeting it came from.
    A title written for the whole week has no one meeting: it is read against the lines the
    meetings' own records prove."""
    headlines = [story.article.headline for story in stories]

    def of_meeting(number: int, block: ground.Block, check: ground.StoryCheck) -> ground.Block:
        """The block with this meeting's sources only: another one's times mean nothing here."""
        sources = {claim_id: named for claim_id, _, named in check.claims}
        mine = [i for i in block.claim_ids if i.startswith(f"m{number + 1}-")]
        return replace(block, sources=tuple(s for i in mine for s in sources.get(i, ())))

    def read(draft: _Draft) -> _Draft:
        article, check = draft.article, draft.check
        lead = headlines.index(article.headline) if article.headline in headlines else None

        def meeting_of(block: ground.Block) -> int | None:
            if block.where == ground.TOP_PART:
                return lead
            # "m2-s01" is a claim of the second story.
            return int(block.claim_ids[0].split("-")[0][1:]) - 1

        blocks = ground.unread_blocks(article, {}, check)
        for number, judge in enumerate(judges):
            theirs = [of_meeting(number, b, check) for b in blocks if meeting_of(b) == number]
            if theirs:
                lines = ground.check_claims(theirs, judge.shown(), reader, log=_log)
                check = ground.with_findings(check, lines)
        if title := [block for block in blocks if meeting_of(block) is None]:
            proven = ground.MeetingRecord(
                header=header_text(merged),
                date=merged.meeting_date,
                captions=tuple(enumerate(check.proven_lines(article))),
            )
            lines = ground.check_claims(title, proven, reader, log=_log)
            check = ground.with_findings(check, lines)
        return replace(draft, check=check)

    return read


def _headline_stands(draft: _Draft) -> bool:
    """False when the record does not back the headline. One still unread is not refused here."""
    assert draft.check is not None
    found = draft.check.issues_in(draft.article, "headline")
    return all(issue.code == "could_not_check" for issue in found)


def _from_stories(args: argparse.Namespace) -> int:
    """Build the week's roundup from the new meeting stories, not from their recaps again."""
    from civiccast_brief.article import roundup as roundup_mod

    base = _with_media(args, load_recap(args.recap))
    try:
        read = [_read_story(args, path) for path in args.story]
        # A story whose headline the record does not back is not news the week can carry.
        used = [(judge, draft) for judge, draft in read if _headline_stands(draft)]
        judges = [judge for judge, _ in used]
        stories = [roundup_mod.Story(article=d.article, recap=d.evidence) for _, d in used]
        article, merged = roundup_mod.build(stories)
    except (OSError, ValueError) as exc:
        print(f"roundup failed: {exc}", file=sys.stderr)
        return 1
    merged = replace(
        merged,
        city=base.city,
        body=base.body,
        body_label=base.body_label,
        meeting_date=base.meeting_date,
        video_id=ROUNDUP_ID,
        media_url=None,
    )
    # The roundup's own checked title (title.json) is its headline only when the story's own
    # evidence backs it: the article is checked against the merged story claims, not the
    # meetings' recaps the title was written from (Boulder, Dec 3 2026). Without a title that
    # passes, the lead story's headline is kept.
    headline = roundup_mod.checked_title_headline(merged, args.recap.parent, article.headline)
    checks = [draft.check for _, draft in used]
    check = ground.StoryCheck(
        tuple(line for check in checks for line in check.lines),
        # The merged recap names the second story's claim s01 "m2-s01".
        tuple(
            (f"m{number}-{claim_id}", text, sources)
            for number, check in enumerate(checks, 1)
            for claim_id, text, sources in check.claims
        ),
    )
    reading = _reading_roundup(stories, judges, merged, ground.second_reader(merged.body))
    judge = _StageCheck(args, base, read=reading)
    own = _Draft(article, check, merged)
    draft = replace(own, article=replace(article, headline=headline))
    shaped = judge.settle(judge.shape(draft, quiet=True))
    if headline != article.headline and (shaped.unread or not _headline_stands(shaped)):
        # The title is a model's own line. One that is not proven gives way to the lead story's.
        draft = own
        shaped = judge.settle(judge.shape(replace(own, check=shaped.check), quiet=True))
    draft = replace(draft, check=shaped.check)
    evidence = args.recap.with_name("story-recap.json")
    save_recap(merged, evidence)
    report = judge.check(shaped)
    if not report.passed:
        print(report.render(), file=sys.stderr)
        # Lines no one could read are not false lines: the roundup is held whole.
        repaired = None if shaped.unread else _repaired_roundup(judge, stories, draft, report)
        if repaired is None:
            print("roundup repair: no version of the roundup passes", file=sys.stderr)
        else:
            draft, lines = repaired
            for line in ["the roundup failed its check and was repaired", *lines]:
                print(f"roundup repair: {line}", file=sys.stderr)
    article = draft.article
    draft.check.save(evidence.with_name(ground.CHECK_NAME))
    json_path, md_path = save_article(merged, article, args.out, None, None)
    print(f"wrote {json_path} and {md_path}")
    print(f"wrote {evidence}", file=sys.stderr)
    print(
        f"ROUNDUP: {len(article.sections)} sections, {len(article.paragraphs)} paragraphs, "
        f"{story_words(article)} words"
    )
    return 0


def _golden(args: argparse.Namespace) -> int:
    """Score a story against a golden fixture: every fact, the sentence that decided it."""
    fixture = golden.load_fixture_file(args.fixture)
    story = (
        golden.parse_story_text(args.story.read_text(encoding="utf-8"))
        if args.story
        else golden.StoryText(
            headline=args.headline or "",
            dek=args.dek or "",
            body=args.body.read_text(encoding="utf-8") if args.body else "",
        )
    )
    if not (story.headline or story.dek or story.body):
        print("the story is empty", file=sys.stderr)
        return 1
    score = golden.score(story, fixture)
    print(golden.format_verdicts(score))
    print(
        f"GOLDEN: {'PASS' if score.pass_ else 'FAIL'} "
        f"({score.counts['correct']} correct, {score.counts['wrong']} wrong, "
        f"{score.counts['not-stated']} not stated of {score.fixture_facts})"
    )
    for failure in score.failures:
        print(f"  {failure}")
    return 0 if score.pass_ else 1


def _story_recap_path(args: argparse.Namespace) -> Path | None:
    """The evidence a skill run saved: beside the story, else in the recap's folder.

    A skill run writes it beside ``--out``, next to the article it describes; the recap's
    folder is the older layout the weekly run uses, where both paths are the same folder.
    """
    for path in (
        args.article.with_name("story-recap.json"),
        args.recap.with_name("story-recap.json"),
    ):
        if path.is_file():
            return path
    return None


def _evidence_recap(args: argparse.Namespace, recap):
    """The recap the story's own CLAIMS AND SOURCES adds, when a skill run wrote one."""
    path = _story_recap_path(args)
    if path is None:
        return recap
    try:
        return load_recap(path)
    except (OSError, ValueError):
        return recap


def _skill_evidence(args: argparse.Namespace) -> bool:
    return _story_recap_path(args) is not None


def _saved_check(args: argparse.Namespace) -> ground.StoryCheck | None:
    """The second reader's findings saved beside the story's evidence; None for a story that is
    not skill-written."""
    path = _story_recap_path(args)
    return None if path is None else ground.load_check(path.with_name(ground.CHECK_NAME))


def _check(args: argparse.Namespace) -> int:
    recap = _with_media(args, load_recap(args.recap))
    windows, speakers = _recorded(args, recap)
    pages = _pages(args)
    record = load_record(_record_pages(args, recap))
    evidence = _evidence_recap(args, recap)
    article = load_article(args.article)
    report = check_article(
        evidence,
        article,
        windows,
        pages,
        speakers,
        _people(args, recap, pages),
        record,
        skill_evidence=_skill_evidence(args),
        document_brief=bool(article.brief),
        agenda_only=article.brief == "From the agenda",
        grounding=_saved_check(args),
    )
    print(report.render())
    return 0 if report.passed else 1


def _item_exists(db: Path, meeting_id: str, kind: str) -> bool:
    with ReviewStore(db) as store:
        return store.item_for(meeting_id, kind) is not None


def _save_read(judge: _StageCheck, draft: _Draft, path: Path) -> None:
    """Keep a story with its findings and its evidence: they are only good together."""
    draft.check.save(path.with_name(ground.CHECK_NAME))
    save_recap(draft.evidence, path.with_name("story-recap.json"))
    save_article(draft.evidence, draft.article, path.with_suffix(""), judge.pages, judge.people)


def _settled_on_disk(judge: _StageCheck, draft: _Draft, path: Path) -> _Draft:
    """``draft`` with every line read, and the findings saved beside it when any were new."""
    settled = judge.settle(draft)
    if settled.check is not draft.check:
        _save_read(judge, settled, path)
    return settled


def _stage(args: argparse.Namespace) -> int:
    if args.recheck and args.review_only:
        print("stage failed: a review-only article cannot retry auto-publish", file=sys.stderr)
        return 1
    if args.recheck and args.redo:
        print("stage failed: a redo cannot also be a recheck", file=sys.stderr)
        return 1
    recap = _with_media(args, load_recap(args.recap))
    try:
        article = load_article(args.article)
    except (OSError, ValueError) as exc:
        print(f"stage failed: {exc}", file=sys.stderr)
        return 1
    judge = _StageCheck(args, recap)
    check = (_saved_check(args) or ground.StoryCheck()) if _skill_evidence(args) else None
    draft = judge.shape(_Draft(article, check, _evidence_recap(args, recap)))
    meeting_story = check is not None and not judge.roundup
    if meeting_story:
        # A roundup is read as its meetings' stories, where the captions and documents are.
        draft = _settled_on_disk(judge, draft, args.article)
    report = judge.check(draft)
    unread = any(issue.code == "could_not_check" for issue in report.issues)
    # A meeting story read only now, after an outage, was never cut down by the step that wrote it.
    repair = args.repair or (meeting_story and not args.recheck)
    # A line nobody could read is not a false line: nothing is dropped for it.
    if repair and not report.passed and not unread:
        kept, kept_report, dropped = judge.drop(draft)
        if kept_report.passed:
            for line in dropped.lines():
                print(f"repair: {line}", file=sys.stderr)
            draft, report = kept, kept_report
            # Kept on disk too: a later roundup is built from this file.
            if meeting_story:
                _save_read(judge, draft, args.article)
            else:
                out = args.article.with_suffix("")
                save_article(draft.evidence, draft.article, out, judge.pages, judge.people)
    meeting_id = f"roundup {recap.meeting_date}" if recap.video_id == ROUNDUP_ID else recap.video_id
    try:
        article = draft.article
        content = article_to_dict(article)
        if args.recheck:
            if not args.db.is_file():
                raise ReviewError(f"review database not found: {args.db}")
            with ReviewStore(args.db) as store:
                item = store.recheck_staged(
                    meeting_id,
                    kind="article",
                    passed=report.passed,
                    report=report.render(),
                    article=content,
                    title=article.headline,
                    replace=args.repair,
                )
        elif args.redo and args.db.is_file() and _item_exists(args.db, meeting_id, "article"):
            with ReviewStore(args.db) as store:
                item = store.replace_staged(
                    meeting_id,
                    kind="article",
                    passed=report.passed,
                    report=report.render(),
                    title=article.headline,
                    body=named_bodies(recap),
                    article=content,
                    auto_publish=not args.review_only,
                )
        else:
            item = stage_item(
                args.db,
                kind="article",
                meeting_id=meeting_id,
                title=article.headline,
                meeting_date=recap.meeting_date,
                body=named_bodies(recap),
                checks_passed=report.passed,
                checks_note=report.render(),
                article=content,
                auto_publish=not args.review_only,
            )
        if args.require_published and not report.passed:
            # An automatic story that still fails does not run; nobody has to review it.
            with ReviewStore(args.db) as store:
                item = store.hold_did_not_run(item.id, first_failure(report.render()))
    except ReviewError as exc:
        print(f"stage failed: {exc}", file=sys.stderr)
        return 1
    print(report.render())
    print(f"staged article item {item.id} ({item.status})")
    return 1 if args.require_published and item.status != "published" else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m civiccast_brief.article")
    sub = parser.add_subparsers(dest="command", required=True)
    write = sub.add_parser("write", help="write and check the article for one meeting")
    write.add_argument("--recap", type=Path, required=True)
    write.add_argument("--out", type=Path, required=True, help="path without suffix")
    write.add_argument("--city", type=Path, default=Path("."), help="city folder (models.json)")
    write.add_argument("--model", help="provider:model, overrides models.json")
    write.add_argument("--transcript", type=Path, help="default: transcript.json next to the recap")
    write.add_argument("--documents", type=Path, help="default: documents.json next to the recap")
    write.add_argument("--roster", type=Path, help="default: the city roster for the recap's body")
    write.set_defaults(func=_write)
    title = sub.add_parser("title", help="write and check an episode title (title.json)")
    title.add_argument("--recap", type=Path, required=True)
    title.add_argument("--out", type=Path, help="default: title.json next to the recap")
    title.add_argument("--city", type=Path, default=Path("."), help="city folder (models.json)")
    title.add_argument("--model", help="provider:model, overrides models.json")
    title.set_defaults(func=_title)
    check = sub.add_parser("check", help="check a saved article against its recap")
    check.add_argument("--recap", type=Path, required=True)
    check.add_argument("--city", type=Path, default=Path("."), help="city folder (roster.json)")
    check.add_argument("--article", type=Path, required=True)
    check.add_argument("--transcript", type=Path, help="default: transcript.json next to the recap")
    check.add_argument("--documents", type=Path, help="default: documents.json next to the recap")
    check.add_argument("--roster", type=Path, help="default: the city roster for the recap's body")
    check.set_defaults(func=_check)
    skill_write = sub.add_parser(
        "skill", help="write the story by running the vendored report-local-news skill"
    )
    skill_write.add_argument("--recap", type=Path, required=True)
    skill_write.add_argument("--out", type=Path, required=True, help="path without suffix")
    skill_write.add_argument("--city", type=Path, default=Path("."), help="city folder")
    skill_write.add_argument("--transcript", type=Path, help="default: transcript.json")
    skill_write.add_argument("--documents", type=Path, help="default: documents.json")
    skill_write.add_argument("--roster", type=Path, help="default: the city roster")
    skill_write.add_argument("--work", type=Path, help="the skill run folder")
    skill_write.add_argument("--today", help="today's date, as the desk says it")
    skill_write.add_argument("--model", default="opus", help="the claude CLI model or alias")
    skill_write.add_argument(
        "--brief",
        choices=("agenda", "minutes"),
        help="write a document-only brief from this meeting's agenda or minutes (no video)",
    )
    skill_write.add_argument(
        "--fixture", type=Path, help="a golden fixture: one rewrite when a required fact fails"
    )
    skill_write.add_argument(
        "--story", type=Path, help="reuse an existing story.txt instead of running the agent"
    )
    skill_write.set_defaults(func=_skill)
    from_stories = sub.add_parser(
        "from-stories", help="build the weekly roundup from the new meeting stories"
    )
    from_stories.add_argument("--recap", type=Path, required=True, help="the roundup recap")
    from_stories.add_argument("--out", type=Path, required=True, help="path without suffix")
    from_stories.add_argument(
        "--story", type=Path, action="append", required=True, help="a meeting's article.json"
    )
    from_stories.add_argument("--city", type=Path, default=Path("."), help="city folder")
    # The stage check reads these; the roundup's check must read the same ones.
    from_stories.set_defaults(func=_from_stories, transcript=None, documents=None, roster=None)
    golden_cmd = sub.add_parser("golden", help="score a story against a golden fixture")
    golden_cmd.add_argument("--fixture", type=Path, required=True)
    golden_cmd.add_argument("--story", type=Path, help="a file with HEADLINE/DEK/BODY markers")
    golden_cmd.add_argument("--headline")
    golden_cmd.add_argument("--dek")
    golden_cmd.add_argument("--body", type=Path, help="a plain body file")
    golden_cmd.set_defaults(func=_golden)
    stage = sub.add_parser("stage", help="check a saved article and put it on the editor desk")
    stage.add_argument("--db", type=Path, required=True, help="desk database")
    stage.add_argument("--recap", type=Path, required=True)
    stage.add_argument("--city", type=Path, default=Path("."), help="city folder (roster.json)")
    stage.add_argument("--article", type=Path, required=True)
    stage.add_argument("--transcript", type=Path, help="default: transcript.json next to the recap")
    stage.add_argument("--documents", type=Path, help="default: documents.json next to the recap")
    stage.add_argument("--roster", type=Path, help="default: the city roster for the recap's body")
    stage.add_argument("--recheck", action="store_true", help="retry an unchanged failed article")
    stage.add_argument(
        "--repair",
        action="store_true",
        help="drop the parts that fail the check; with --recheck, replace the failed article",
    )
    stage.add_argument(
        "--redo",
        action="store_true",
        help="replace the content of the meeting's existing article instead of skipping it",
    )
    stage_mode = stage.add_mutually_exclusive_group()
    stage_mode.add_argument(
        "--review-only",
        action="store_true",
        help="put the item in review even if its checks pass",
    )
    stage_mode.add_argument(
        "--require-published",
        action="store_true",
        help="report a failure if the article does not auto-publish",
    )
    stage.set_defaults(func=_stage)
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
