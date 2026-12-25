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
from civiccast_brief.article.names import (
    People,
    city_name_of,
    load_people,
    repair_article,
)
from civiccast_brief.article.terms import load_record, repair_terms
from civiccast_brief.article.title import save_title, write_title
from civiccast_brief.article.writer import (
    Article,
    ArticleFormatError,
    DocPage,
    Dropped,
    Issue,
    article_to_dict,
    caption_windows,
    check_article,
    cited_recap,
    claim_speakers,
    condense_announcements,
    drop_unsupported,
    heading_context,
    keeps_heading,
    keeps_headline,
    lead_is_routine,
    limit_interviews,
    load_article,
    load_documents,
    merge_announcements,
    missing_money,
    save_article,
    story_too_short,
    story_words,
    top_context,
    top_news,
    write_article,
)
from civiccast_brief.meeting import transcript as transcript_mod
from civiccast_brief.meeting.roster import MEETING_ROSTER_FILE, load_roster
from civiccast_brief.review.desk import stage_item
from civiccast_brief.review.store import ReviewError, ReviewStore, first_failure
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


def _segments(args: argparse.Namespace, recap) -> list[Any] | None:
    path = args.transcript or args.recap.with_name("transcript.json")
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return transcript_mod.from_json(data)


def _roster_paths(args: argparse.Namespace, recap) -> list[Path]:
    """The body's roster file, then every roster the city folder holds (``rosters/*.json``)."""
    if args.roster:
        return [args.roster] if args.roster.is_file() else []
    name = re.sub(r"[^a-z0-9]+", "-", recap.body.lower()).strip("-")
    first = args.city / "rosters" / f"{name}.json"
    if not first.is_file():
        first = args.city / "roster.json"
    sitting = args.recap.with_name(MEETING_ROSTER_FILE)
    primary = sitting if sitting.is_file() else first
    paths = [primary] if primary.is_file() else []
    paths += (
        sorted(path for path in (args.city / "rosters").glob("*.json") if path != first)
        if (args.city / "rosters").is_dir()
        else []
    )
    unique: dict[Path, None] = {}
    for path in paths:
        unique.setdefault(path, None)
    return list(unique)


def _rosters(args: argparse.Namespace, recap) -> list[tuple[Any, str]]:
    out = []
    for path in _roster_paths(args, recap):
        try:
            out.append((load_roster(path), str(path)))
        except (OSError, ValueError):
            continue
    return out


def _roster_path(args: argparse.Namespace, recap) -> Path | None:
    paths = _roster_paths(args, recap)
    return paths[0] if paths else None


def _roster(args: argparse.Namespace, recap):
    """The body's roster, for the transcript's roll call."""
    for roster, _ in _rosters(args, recap):
        if roster.body.lower() == recap.body.lower():
            return roster
    rosters = _rosters(args, recap)
    return rosters[0][0] if rosters else None


def _record_pages(args: argparse.Namespace, recap) -> dict[str, DocPage] | None:
    """The documents whose terms and names the story is checked against.

    A weekly roundup covers several meetings, so its record is every meeting's documents, not
    one meeting's. Each meeting's page ids start at d1p1, so they are prefixed to keep apart.
    """
    path = args.documents or args.recap.with_name("documents.json")
    merged: dict[str, DocPage] = {}
    if path.exists():
        merged.update(load_documents(path))
    if recap.video_id != ROUNDUP_ID:
        return merged or None
    # The weekly run keeps the roundup folder beside the meeting folders, not inside its own
    # folder; look in both places so the roundup checks names against every meeting's packet
    # and minutes. Without the documents, a company or a place was replaced with "a speaker"
    # ("A speaker program" for the co-responder program).
    dates = []
    for part in recap.meeting_date.split(" and "):
        try:
            dates.append(datetime.strptime(part.strip(), "%B %d, %Y").date().isoformat())
        except ValueError:
            continue
    found: dict[Path, None] = {}
    for root in (args.recap.parent, args.recap.parent.parent):
        for sibling in sorted(root.glob("*/documents.json")):
            if dates and not any(day in sibling.parent.name for day in dates):
                continue
            found.setdefault(sibling, None)
    for number, sibling in enumerate(found):
        try:
            loaded = load_documents(sibling)
        except (OSError, ValueError):
            continue
        for page_id, page in loaded.items():
            merged[f"m{number}-{page_id}"] = page
    return merged or None


def _people(args: argparse.Namespace, recap, pages: dict[str, DocPage] | None) -> People:
    """Every person the city rosters and this meeting's documents name."""
    documents = args.documents or args.recap.with_name("documents.json")
    if recap.video_id == ROUNDUP_ID:
        pages = _record_pages(args, recap)
    # The body's roster comes first; the city's other bodies are matched only by exact name.
    rosters = _rosters(args, recap)
    city = getattr(args, "city", None)
    return load_people(
        rosters[:1],
        pages,
        str(documents) if documents.exists() else "",
        rosters[1:],
        city_name=city_name_of(city),
    )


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


def _pages(args: argparse.Namespace) -> dict[str, DocPage] | None:
    path = args.documents or args.recap.with_name("documents.json")
    if not path.exists():
        return None
    return load_documents(path)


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
    except (models.ModelCallError, ArticleFormatError) as exc:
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
            except (models.ModelCallError, ArticleFormatError) as exc:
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
            except (models.ModelCallError, ArticleFormatError) as exc:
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
    except models.ModelCallError as exc:
        print(f"title failed: {exc}", file=sys.stderr)
        return 1
    if title is None:
        print("no title passed the check; the episode keeps its dated title", file=sys.stderr)
        return 1
    out = save_title(title, args.out or args.recap.with_name("title.json"))
    print(f"wrote {out}: {title.text}")
    return 0


#: What the writer is told when no vote could be read. It is the desk's note, not the record.
NO_VOTES = "No official minutes or readable clerk's roll call for this meeting."


def _votes_and_members(
    args: argparse.Namespace, recap, data: dict[str, Any], segments, people: People, pages
) -> tuple[str, list[str]]:
    """The recorded votes as text (or that there are none), and the members' names."""
    from civiccast_brief.weekly import rollcall

    minutes_votes = votes_text_from(data)
    member_names = rollcall.record_members(_roster(args, recap), people, pages)
    calls = rollcall.read_roll_call(segments, people, member_names)
    roll_text = rollcall.roll_call_text(calls)
    if minutes_votes:
        votes = minutes_votes
        if roll_text:
            votes += "\n\nClerk's roll calls in the video (corroboration only):\n" + roll_text
    elif roll_text:
        votes = (
            "Official minutes: not published yet. The only record of who voted is the "
            "clerk's roll call in the video:\n" + roll_text
        )
    else:
        votes = NO_VOTES
    print(
        f"minutes: {'official votes' if minutes_votes else 'not published'}; "
        f"roll calls with certain names: {len(calls)}",
        file=sys.stderr,
    )
    return votes, member_names


def _meeting_record(
    args: argparse.Namespace, recap, votes: str, people: People, pages, *, brief: bool
) -> ground.MeetingRecord:
    """What the second reader may read: the meeting's own records, none of the writer's words."""
    # Loaded apart from the run's own segments: naming the speakers labels them in place.
    segments = [] if brief else (_segments(args, recap) or [])
    roster = _roster(args, recap)
    if segments and roster is not None:
        claim_speakers(recap, segments, roster)
    captions = []
    previous = ""
    for segment in segments:
        text = str(getattr(segment, "text", "") or "")
        name = str(getattr(segment, "speaker", None) or "").strip()
        named = name and name.lower() != "unknown" and name != previous
        captions.append((float(segment.start), f"{name}: {text}" if named else text))
        previous = name
    names = [
        f"- {p.name}{f', {p.role}' if p.role else ''}{' (another body)' if p.other_body else ''}"
        for p in people.persons
    ]
    return ground.MeetingRecord(
        header=header_text(recap),
        date=recap.meeting_date,
        names="\n".join(names),
        votes="" if votes == NO_VOTES else votes,
        captions=tuple(captions),
        pages=pages or {},
    )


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
    """A story, what the second reader found in it, and the evidence it may cite."""

    article: Article
    check: ground.StoryCheck
    evidence: Recap


_Read = Callable[[_Draft], _Draft]

#: How often a cut story is read again beside its new neighbours. Past this, a paragraph whose
#: neighbour went is dropped unread.
TRIM_ROUNDS = 3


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
    """Drop what fails until nothing does, reading what is left beside its new neighbours each
    time: "It passed 6 to 1." must not come to be about the paragraph that now stands before it.
    Stops as it is when lines stay unread, since an outage is no reason to drop them."""
    cut = Dropped()
    for _ in range(TRIM_ROUNDS):
        if draft.check.unread(draft.article):
            return draft, cut
        kept, dropped = drop(draft)
        if kept == draft.article:
            return draft, cut
        cut.add(dropped)
        draft = read(replace(draft, article=kept))
    if draft.check.unread(draft.article):
        return draft, cut
    while True:
        # Nothing more is read, so a line beside a new neighbour fails like a false one.
        kept, dropped = drop(draft)
        if kept == draft.article:
            return draft, cut
        cut.add(dropped)
        draft = replace(draft, article=kept)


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


def _documents_data(args: argparse.Namespace) -> dict[str, Any]:
    path = args.documents or args.recap.with_name("documents.json")
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def data_meta(args: argparse.Namespace, key: str, fallback: str) -> str:
    path = args.documents or args.recap.with_name("documents.json")
    if not path.exists():
        return fallback
    try:
        return str(json.loads(path.read_text(encoding="utf-8")).get(key) or fallback)
    except (OSError, ValueError):
        return fallback


def votes_text_from(data: dict[str, Any]) -> str:
    from civiccast_brief.weekly.minutes import votes_from_documents

    return votes_from_documents(data)


#: A document brief, or a story that had more than two paragraphs, must keep a lead and at least
#: one paragraph more when it is cut down.
MIN_REPAIRED_PARAGRAPHS = 2


class _StageCheck:
    """The stage step's own preparation and check of one story, so that a repair made before
    staging, or on a retry, is judged exactly as staging judges it."""

    def __init__(
        self,
        args: argparse.Namespace,
        recap,
        evidence,
        *,
        skill_evidence: bool,
        grounding: ground.StoryCheck | None = None,
        read: _Read | None = None,
    ):
        self.recap, self.evidence, self.skill_evidence = recap, evidence, skill_evidence
        #: The second reader's findings. A skill story without them has not been checked.
        self.grounding = (grounding or ground.StoryCheck()) if skill_evidence else None
        self.args = args
        self.windows, self.speakers = _recorded(args, recap)
        self.pages = _pages(args)
        self.record = load_record(_record_pages(args, recap))
        self.people = _people(args, recap, self.pages)
        #: How lines are read. A roundup's are read beside its meetings' records, which only the
        #: step that builds it has; without them a changed roundup stays unread, and is held.
        self._read = read or (self._read_meeting if recap.video_id != ROUNDUP_ID else lambda d: d)
        self._shown: ground.MeetingRecord | None = None

    def shape(self, article, *, quiet: bool = False):
        # An older saved story may print a caption's spelling. Staging is the last chance to
        # fix it. A skill-written story keeps the skill path's rule: the seat is not named
        # from the roster, and its own claims are the words the term repair must not rewrite.
        article = _repair(
            article,
            self.people,
            self.record,
            self.evidence,
            quiet=quiet,
            add_seat_names=not self.skill_evidence,
        )
        return _structured(article, roundup=self.recap.video_id == ROUNDUP_ID, quiet=quiet)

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

    def settle(self, article):
        """Read every line the saved check left unread: the model was down when the story was
        written, or the story is older than the check. Asks nothing when all are settled."""
        assert self.grounding is not None
        prior = self.grounding
        if not prior.claims and (claims := ground.saved_claims(self.evidence.claims)):
            prior = replace(prior, claims=claims)
        draft = self._read(_Draft(article, prior, self.evidence))
        self.grounding, self.evidence = draft.check, draft.evidence
        return draft.article

    def check(self, article):
        report = self._check(article)
        if self.grounding is not None:
            self.grounding.tell_once(report)
        return report

    def _check(self, article):
        # A document-only brief carries its own label; its checks follow from it.
        return check_article(
            self.evidence,
            article,
            self.windows,
            self.pages,
            self.speakers,
            self.people,
            self.record,
            skill_evidence=self.skill_evidence,
            document_brief=bool(article.brief),
            agenda_only=article.brief == "From the agenda",
            grounding=self.grounding,
        )

    def drop(self, article):
        """The story without the parts that fail, its check, and what was dropped. The check
        fails when too little is left to print."""
        if self.grounding is None:
            kept, dropped = self._cut(article)
            report = self.check(kept)
        else:
            draft = _Draft(article, self.grounding, self.evidence)
            draft, dropped = _trim(draft, self._cut_draft, self._read)
            kept, self.grounding, self.evidence = draft.article, draft.check, draft.evidence
            report = self.check(kept)
            report.issues.extend(self.grounding.top_issues(article))
        if not keeps_headline(article, kept):
            report.issues.append(
                Issue("headline", "lost_support", "the repair dropped what it is about")
            )
        if not _enough_left(article, kept):
            report.issues.append(Issue("story", "too_short", "too little is left to print"))
        return kept, report, dropped

    def _cut_draft(self, draft: _Draft) -> tuple[Article, Dropped]:
        self.grounding, self.evidence = draft.check, draft.evidence
        return self._cut(draft.article)

    def _cut(self, article) -> tuple[Article, Dropped]:
        roundup = self.recap.video_id == ROUNDUP_ID
        kept, dropped = drop_unsupported(
            self.evidence,
            article,
            self.windows,
            self.pages,
            self.speakers,
            self.people,
            self.record,
            skill_evidence=self.skill_evidence,
            document_brief=bool(article.brief),
            headings=not roundup,
            grounding=self.grounding,
        )
        if roundup:
            kept = _without_orphaned_sections(article, kept, self.grounding)
        return kept, dropped


def _without_orphaned_sections(before, after, check: ground.StoryCheck | None):
    """A roundup section is another meeting's story under its headline. Once the paragraphs
    that headline is about are dropped, or the record does not back it, the whole section goes."""
    from civiccast_brief.article.roundup import ALSO_HEADING

    sources = {s.heading: s.paragraphs for s in before.sections if s.heading}
    if check is not None:
        unbacked = {
            s.heading
            for s in before.sections
            if s.heading and check.issues("heading", s.heading, heading_context(s))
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


def _repaired_roundup(judge: _StageCheck, stories, article, report):
    """A version of a failing roundup that passes the stage check, with what changed, or
    None. The second reader is asked only about lines that get new neighbours.

    First the same roundup without its failing paragraphs. Then each meeting story as the
    lead (the one holding the claim the check names first), with its own headline: its first
    paragraphs or all of them, and only then with its dek. A version that no longer carries
    what its headline is about is not accepted."""
    from civiccast_brief.article import roundup as roundup_mod

    kept, kept_report, dropped = judge.drop(judge.shape(article, quiet=True))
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
            source = judge.shape(stories[lead].article, quiet=True)
            passing = []
            for depth in (None,) if dek else (3, None):
                draft, _ = roundup_mod.build(stories, lead=lead, depth=depth, dek=dek)
                draft = judge.settle(judge.shape(draft, quiet=True))
                lines: list[str] = []
                draft_report = judge.check(draft)
                if not draft_report.passed:
                    draft, draft_report, dropped = judge.drop(draft)
                    lines = dropped.lines()
                # Against the meeting's own story too: a shallow roundup can leave out the
                # paragraph another lead's headline rests on.
                whole = {p.text for p in source.paragraphs} <= {p.text for p in draft.paragraphs}
                if draft_report.passed and keeps_headline(source, draft) and (whole or not dek):
                    passing.append((draft, lines))
            if passing:
                draft, lines = max(passing, key=lambda pair: story_words(pair[0]))
                return draft, [f"leads with: {draft.headline}", *lines]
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
    judge = _StageCheck(
        meeting,
        load_recap(recap_path),
        story.recap,
        skill_evidence=True,
        grounding=ground.load_check(path.with_name(ground.CHECK_NAME)),
    )
    article = _settled_on_disk(judge, story.article, path)
    return roundup_mod.Story(article=article, recap=judge.evidence), judge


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


def _headline_stands(check: ground.StoryCheck, article) -> bool:
    """False when the record does not back the headline. One still unread is not refused here."""
    found = check.issues("headline", article.headline, top_context(article))
    return all(issue.code == "could_not_check" for issue in found)


def _from_stories(args: argparse.Namespace) -> int:
    """Build the week's roundup from the new meeting stories, not from their recaps again."""
    from civiccast_brief.article import roundup as roundup_mod

    base = _with_media(args, load_recap(args.recap))
    try:
        read = [_read_story(args, path) for path in args.story]
        # A story whose headline the record does not back is not news the week can carry.
        used = [(s, judge) for s, judge in read if _headline_stands(judge.grounding, s.article)]
        stories, judges = [story for story, _ in used], [judge for _, judge in used]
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
    checks = [story_judge.grounding for story_judge in judges]
    judge = _StageCheck(
        args,
        base,
        merged,
        skill_evidence=True,
        grounding=ground.StoryCheck(
            tuple(line for check in checks for line in check.lines),
            # The merged recap names the second story's claim s01 "m2-s01".
            tuple(
                (f"m{number}-{claim_id}", text, sources)
                for number, check in enumerate(checks, 1)
                for claim_id, text, sources in check.claims
            ),
        ),
        read=_reading_roundup(stories, judges, merged, ground.second_reader(merged.body)),
    )
    own = article
    article = replace(own, headline=headline)
    shaped = judge.settle(judge.shape(article, quiet=True))
    if headline != own.headline and (
        judge.grounding.unread(shaped) or not _headline_stands(judge.grounding, shaped)
    ):
        # The title is a model's own line. One that is not proven gives way to the lead story's.
        article = own
        shaped = judge.settle(judge.shape(article, quiet=True))
    evidence = args.recap.with_name("story-recap.json")
    save_recap(merged, evidence)
    report = judge.check(shaped)
    if not report.passed:
        print(report.render(), file=sys.stderr)
        # Lines no one could read are not false lines: the roundup is held whole.
        unread = judge.grounding.unread(shaped)
        repaired = None if unread else _repaired_roundup(judge, stories, article, report)
        if repaired is None:
            print("roundup repair: no version of the roundup passes", file=sys.stderr)
        else:
            article, lines = repaired
            for line in ["the roundup failed its check and was repaired", *lines]:
                print(f"roundup repair: {line}", file=sys.stderr)
    judge.grounding.save(evidence.with_name(ground.CHECK_NAME))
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


def _save_read(judge: _StageCheck, article, path: Path) -> None:
    """Keep a story with its findings and its evidence: they are only good together."""
    judge.grounding.save(path.with_name(ground.CHECK_NAME))
    save_recap(judge.evidence, path.with_name("story-recap.json"))
    save_article(judge.evidence, article, path.with_suffix(""), judge.pages, judge.people)


def _settled_on_disk(judge: _StageCheck, article, path: Path):
    """``article`` with every line read, and the findings saved beside it when any were new."""
    before = judge.grounding
    article = judge.settle(article)
    if judge.grounding is not before:
        _save_read(judge, article, path)
    return article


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
    evidence = _evidence_recap(args, recap)
    judge = _StageCheck(
        args,
        recap,
        evidence,
        skill_evidence=_skill_evidence(args),
        grounding=_saved_check(args),
    )
    article = judge.shape(article)
    meeting_story = judge.skill_evidence and recap.video_id != ROUNDUP_ID
    if meeting_story:
        # A roundup is read as its meetings' stories, where the captions and documents are.
        article = _settled_on_disk(judge, article, args.article)
    report = judge.check(article)
    unread = any(issue.code == "could_not_check" for issue in report.issues)
    # A meeting story read only now, after an outage, was never cut down by the step that wrote it.
    repair = args.repair or (meeting_story and not args.recheck)
    # A line nobody could read is not a false line: nothing is dropped for it.
    if repair and not report.passed and not unread:
        kept, kept_report, dropped = judge.drop(article)
        if kept_report.passed:
            for line in dropped.lines():
                print(f"repair: {line}", file=sys.stderr)
            article, report = kept, kept_report
            # Kept on disk too: a later roundup is built from this file.
            if meeting_story:
                _save_read(judge, article, args.article)
            else:
                out = args.article.with_suffix("")
                save_article(judge.evidence, article, out, judge.pages, judge.people)
    meeting_id = f"roundup {recap.meeting_date}" if recap.video_id == ROUNDUP_ID else recap.video_id
    try:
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
