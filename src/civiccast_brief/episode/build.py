"""Stage a meeting for review, and assemble an approved item into a site episode."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from civiccast_brief.article.ground import DESK_NOTES, rest_on
from civiccast_brief.article.names import (
    People,
    city_name_of,
    fixes,
    load_people,
    ordinary_words,
    seat_name_fixes,
)
from civiccast_brief.article.terms import split_sentences
from civiccast_brief.article.title import check_title, load_title
from civiccast_brief.article.writer import (
    Article,
    ArticleFormatError,
    Paragraph,
    caption_windows,
    check_article,
    cited_recap,
    claim_speakers,
    load_article,
    load_documents,
    merge_announcements,
    site_article,
)
from civiccast_brief.audio.ffmpeg import probe_duration
from civiccast_brief.meeting import transcript as transcript_mod
from civiccast_brief.meeting.roster import load_roster
from civiccast_brief.record.video.vimeo import watch_url_from_meeting_id
from civiccast_brief.review.desk import stage_item
from civiccast_brief.review.store import ReviewStore, compute_content_hash, published_by_person
from civiccast_brief.script.checker import check_script, states_a_fact
from civiccast_brief.script.recap import (
    Claim,
    Recap,
    channel_place,
    load_recap,
    named_bodies,
    named_place,
)
from civiccast_brief.script.story import load_story
from civiccast_brief.script.writer import ROUNDUP_ID, load_script, parse_txt, render_txt
from civiccast_brief.site.model import CLAIM_QUOTE_MAX, CLAIM_TEXT_MAX, SLUG_MAX_LENGTH
from civiccast_brief.site.titles import roundup_title

UNKNOWN = "unknown"
#: How alike two paragraphs are, of 1, when one is an edit of the other.
SAME_PARAGRAPH = 0.6


class EpisodeError(ValueError):
    """The inputs do not fit together; the message says which file and why."""


def recap_text(recap: Recap) -> str:
    """The recap as the producer reads it: one claim per line, with its id and time."""
    lines = [f"{named_place(recap)}, {recap.meeting_date}"]
    lines += [f"{c.id} [{c.timestamp}] {c.topic}: {c.text}" for c in recap.claims]
    return "\n".join(lines) + "\n"


def voice_map(meeting_dir: Path) -> dict[str, str]:
    """Voice labels for the producer to name. Every voice starts as "unknown"."""
    path = meeting_dir / "speakers.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    labels = (data.get("diarization") or {}).get("labels") or {}
    return {voice: UNKNOWN for voice in sorted(labels.values())}


def _meeting(meeting_dir: Path) -> tuple[Recap, dict[str, Any]]:
    """The recap and the transcript. A roundup has no single transcript, so it gets none."""
    recap_path = meeting_dir / "recap.json"
    if not recap_path.exists():
        raise EpisodeError(f"missing {recap_path}")
    recap = load_recap(recap_path)
    if recap.video_id == ROUNDUP_ID:
        return recap, {}
    transcript_path = meeting_dir / "transcript.json"
    if not transcript_path.exists():
        raise EpisodeError(f"missing {transcript_path}")
    data = json.loads(transcript_path.read_text(encoding="utf-8"))
    # A meeting outside YouTube (CivicClerk, eScribe, Vimeo) has its own media address. Saving it
    # on the recap makes every cite a real time link instead of a youtube.com address that 404s.
    media = _media_url(data)
    if media:
        recap = replace(recap, media_url=media)
    return recap, data


def _meeting_id(recap: Recap, data: dict[str, Any]) -> str:
    if recap.video_id == ROUNDUP_ID:
        return f"roundup {recap.meeting_date}"
    return str(data["video_id"])


def _item_exists(db: Path, meeting_id: str, kind: str) -> bool:
    with ReviewStore(db) as store:
        return store.item_for(meeting_id, kind) is not None


def stage(
    db: Path,
    meeting_dir: Path,
    script_json: Path,
    *,
    auto_publish: bool = True,
    roster_path: Path | None = None,
    recheck: bool = False,
    require_published: bool = False,
    redo: bool = False,
    story: Path | None = None,
) -> int:
    """Add the meeting to the desk. Returns the new item id.

    The script is checked against the recap again, or against the finished ``story`` it was
    written from. A script that passes is published at once;
    one that fails is held in review. With ``auto_publish=False`` a passing script waits in
    review too. ``recheck`` retries an unchanged failed draft already on the desk. ``redo``
    replaces the content of an existing item for this meeting and settles it as above; with
    no item there, it adds one as a normal run does.
    """
    if not auto_publish and (recheck or require_published):
        raise EpisodeError("a review-only episode cannot require publication or retry auto-publish")
    if recheck and redo:
        raise EpisodeError("a redo cannot also be a recheck")
    recap, data = _meeting(meeting_dir)
    script = load_script(script_json)
    if roster_path is None:
        recorded = _roster_of(meeting_dir)
        roster = recorded[0] if recorded else None
    else:
        roster = load_roster(roster_path)
    source = load_story(recap, story, db) if story else recap
    report = check_script(source, script, roster=roster)
    passed, note = report.passed, report.render()
    # An episode that tells nothing about the meeting waits for the editor.
    if not states_a_fact(script):
        passed = False
        note = (
            f"HELD: the script states no fact from the meeting "
            f"({len(recap.claims)} claim(s) in the recap).\n{note}"
        )
    meeting_id = _meeting_id(recap, data)
    recap_content, script_content = recap_text(recap), render_txt(script)
    if recheck:
        if not db.is_file():
            raise EpisodeError(f"review database not found: {db}")
        with ReviewStore(db) as store:
            item = store.recheck_staged(
                meeting_id,
                kind="episode",
                recap=recap_content,
                script=script_content,
                passed=passed,
                report=note,
                story_hash=source.story_hash,
            )
    elif redo and db.is_file() and _item_exists(db, meeting_id, "episode"):
        with ReviewStore(db) as store:
            item = store.replace_staged(
                meeting_id,
                kind="episode",
                passed=passed,
                report=note,
                title=str(data.get("title") or f"{named_bodies(recap)} {recap.meeting_date}"),
                body=named_bodies(recap),
                speakers=voice_map(meeting_dir),
                recap=recap_content,
                script=script_content,
                auto_publish=auto_publish,
                story_hash=source.story_hash,
            )
    else:
        item = stage_item(
            db,
            kind="episode",
            meeting_id=meeting_id,
            title=str(data.get("title") or f"{named_bodies(recap)} {recap.meeting_date}"),
            meeting_date=recap.meeting_date,
            body=named_bodies(recap),
            checks_passed=passed,
            checks_note=note,
            speakers=voice_map(meeting_dir),
            recap=recap_content,
            script=script_content,
            auto_publish=auto_publish,
            story_hash=source.story_hash,
        )
    if require_published and item.status != "published":
        raise EpisodeError(f"episode {item.id} ({meeting_id}) needs script repair:\n{note}")
    return item.id


def _same(label: str, exported: str, expected: str) -> None:
    if exported.replace("\r\n", "\n").strip() != expected.replace("\r\n", "\n").strip():
        raise EpisodeError(
            f"the approved {label} differs from the one that would be published; "
            "stage and publish the item again"
        )


def _iso_date(long_date: str) -> str:
    """ISO date of a recap date; for a roundup ("A and B"), the last meeting's date."""
    last = long_date.split(" and ")[-1].strip()
    return datetime.strptime(last, "%B %d, %Y").date().isoformat()


def _headline(recap: Recap, meeting_dir: Path, roundup: bool) -> str:
    """The written title from title.json when there is one and it passes, else the dated one.

    A title that no longer passes is not an error: the title step and the article stage both
    treat a failing title as "no written title" and keep the fallback. Re-checking it here with
    a newer checker must not fail the whole episode (Louisville, 26 November 2026: a title
    written on 15 November failed the current news_headline check and the roundup episode was
    never built)."""
    path = meeting_dir / "title.json"
    if path.exists():
        try:
            title = load_title(path)
        except (OSError, ValueError):
            title = None
        if title is not None and not check_title(recap, title):
            # A written title is a headline; the model sometimes starts one lowercase.
            return title.text[:1].upper() + title.text[1:]
    if roundup:
        days = [
            datetime.strptime(d.strip(), "%B %d, %Y").date()
            for d in recap.meeting_date.split(" and ")
        ]
        return roundup_title(recap.city, days)
    # "Longmont Housing Authority Board" already names the city; so does a body that names
    # the place its channel names ("Boulder Valley").
    place = channel_place(recap, meeting_dir)
    named = recap.body.lower().startswith(f"{recap.city.lower()} ") or (
        place and recap.body.lower().startswith(f"{place.lower()} ")
    )
    body = recap.body if named else f"{place or recap.city} {recap.body}"
    return f"{body}, {recap.meeting_date}"


def _whole_parts(parts: list[str], joint: str, limit: int) -> str:
    """As many of the first parts as fit in ``limit``. A first part too long is cut at a word."""
    if len(parts[0]) > limit:
        return f"{parts[0][: limit - 4].rsplit(' ', 1)[0]} ..."
    out = parts[0]
    for part in parts[1:]:
        if len(out) + len(joint) + len(part) > limit:
            break
        out += joint + part
    return out


def site_claims(evidence: Recap) -> list[dict[str, str]]:
    """The claims as a site file lists them. A person may publish a story whose lines were never
    read against the record; a note the desk wrote in place of a quote is not printed as one.

    A claim holds every proven line that cites it, and a long paragraph can go past what the site
    takes: the text ends with a whole sentence there, the quote with a whole proof."""
    return [
        {
            "id": c.id,
            "topic": c.topic,
            "text": _whole_parts(split_sentences(c.text) or [""], " ", CLAIM_TEXT_MAX),
            "timestamp": c.timestamp,
            "quote": ""
            if c.quote in DESK_NOTES
            else _whole_parts(c.quote.split(" ... "), " ... ", CLAIM_QUOTE_MAX),
        }
        for c in evidence.claims
    ]


def _evidence_of(
    article_dir: Path, meeting_dir: Path, recap: Recap, article: Article, by_person: bool
) -> tuple[Recap, bool]:
    """The claims that belong to this text, and whether a skill story's are among them: those
    saved with it, else the ones it cites from the run's own story and from the meeting's recap.

    The run's own text gets the run's claims as they are: one that is on the site already must
    build again with all its facts. That is a text no person published, or an edit of the run's
    story in which every claim still means what it means in the run."""
    try:
        return cited_recap(load_recap(article_dir / "story-recap.json"), article), False
    except (OSError, ValueError, KeyError, TypeError):
        pass  # not a redraft, or one from before its claims were saved with it
    own = _claims_of_run(meeting_dir, recap, article)
    taken = {claim.id for claim in own}
    rest = [claim for claim in cited_recap(recap, article).claims if claim.id not in taken]
    claims = (*own, *rest)
    run, _ = found = _story_recap(meeting_dir, recap)
    if not by_person or (own and all(c in claims for c in cited_recap(run, article).claims)):
        return found
    return replace(recap, claims=claims), bool(own)


def _with_known_sources(article: Article, evidence: Recap, pages: dict[str, Any]) -> Article:
    """``article`` citing only claims and pages there are, so a person's Publish always builds. A
    vote or a quote is printed with its moment, so one without its claim is left out."""
    article = rest_on(article, evidence.claims)
    known = {claim.id for claim in evidence.claims}

    def cut(paragraph: Paragraph) -> Paragraph:
        return replace(paragraph, page_ids=tuple(i for i in paragraph.page_ids if i in pages))

    return replace(
        article,
        sections=tuple(
            replace(section, paragraphs=tuple(map(cut, section.paragraphs)))
            for section in article.sections
        ),
        votes=tuple(vote for vote in article.votes if vote.claim_id in known),
        quotes=tuple(quote for quote in article.quotes if quote.claim_id in known),
    )


def _claims_of_run(meeting_dir: Path, recap: Recap, article: Article) -> tuple[Claim, ...]:
    """The claims of the run's own story that ``article``, that story or an edit of it, cites.

    The run may have been made again since, with other claims under the same ids. So a claim counts
    only in a paragraph close to one of the run's that shares a claim with it, or for the same vote
    or quote. Such a paragraph's other claims are the run's too, added in an edit."""
    evidence, found = _story_recap(meeting_dir, recap)
    if not found:
        return ()
    try:
        ran = load_article(meeting_dir / "article.json")
    except (OSError, ValueError, ArticleFormatError):
        return ()
    kept = {vote.claim_id for vote in article.votes if vote in ran.votes}
    kept |= {quote.claim_id for quote in article.quotes if quote in ran.quotes}
    for ours in article.paragraphs:
        for theirs in ran.paragraphs:
            shared = set(ours.claim_ids) & set(theirs.claim_ids)
            if not shared or kept.issuperset(ours.claim_ids):
                continue
            if _likeness(ours.text, theirs.text) >= SAME_PARAGRAPH:
                kept.update(ours.claim_ids)
    return tuple(claim for claim in evidence.claims if claim.id in kept)


def _likeness(one: str, other: str) -> float:
    # Without autojunk=False, common letters do not count in a text of 200 characters or more.
    return SequenceMatcher(None, one, other, autojunk=False).ratio()


def _story_recap(meeting_dir: Path, recap: Recap) -> tuple[Recap, bool]:
    """The recap the story's own CLAIMS AND SOURCES adds, when a skill run wrote one."""
    path = meeting_dir / "story-recap.json"
    if path.is_file():
        try:
            return load_recap(path), True
        except (OSError, ValueError):
            pass
    return recap, False


def _article(
    article_dir: Path,
    recap: Recap,
    data: dict[str, Any],
    segments: list[Any],
    documents: Path,
) -> tuple[dict[str, Any], Recap]:
    """Render the exact story approved on the desk, with the claims it rests on.

    ``documents`` is the meeting's ``documents.json``, for a story that cites document pages.
    """
    meta = json.loads((article_dir / "item.json").read_text(encoding="utf-8"))
    if meta.get("kind") != "article" or meta.get("status") != "published":
        raise EpisodeError(f"{article_dir} is not a published article export")
    if meta.get("meeting_id") != _meeting_id(recap, data):
        raise EpisodeError(
            f"{article_dir} is the story of meeting {meta.get('meeting_id')}, "
            f"not {_meeting_id(recap, data)}"
        )
    try:
        article_path = article_dir / "article.json"
        article = load_article(article_path)
        content_hash = meta.get("content_hash")
        if content_hash:
            _verify_export_hash(meta, article=json.loads(article_path.read_text(encoding="utf-8")))
        pages = load_documents(documents) if documents.exists() else None
        people = _people_of(documents.parent, documents)
        checked = meta.get("checks_passed")
        if checked is None:
            # Earlier desk exports recorded this approval in the publisher field.
            checked = meta.get("published_by") == "auto-publish (checks passed)"
        # A person who read the story and pressed Publish has the last word on this exact text.
        by_person = published_by_person(meta.get("published_by"))
        evidence, skill_story = _evidence_of(
            article_dir, documents.parent, recap, article, by_person
        )
        decided = checked or by_person
        if not (content_hash and decided):
            # A story with no person or no hash on record still needs a factual check.
            article, _ = merge_announcements(article)
            found_roster = _roster_of(documents.parent)
            roster = found_roster[0] if found_roster else None
            speakers = claim_speakers(recap, segments, roster) if segments and roster else None
            windows = caption_windows(recap, segments) if segments else None
            report = check_article(
                evidence,
                article,
                windows,
                pages,
                speakers,
                people,
                skill_evidence=skill_story,
                document_brief=bool(article.brief),
                agenda_only=article.brief == "From the agenda",
            )
            if not report.passed:
                raise EpisodeError(f"{article_dir} fails the check:\n{report.render()}")
        if not (content_hash and by_person):
            return site_article(evidence, article, pages, people), evidence
        # That text can hold a paragraph the record does not back. It is printed without a source,
        # and the file says why. A claim found unbacked after the press is no source either.
        article = _with_known_sources(article, evidence, pages or {})
        made = site_article(evidence, article, pages, people)
        return {**made, "published_by_person": True}, evidence
    except ArticleFormatError as exc:
        raise EpisodeError(f"{article_dir}: {exc}") from exc


def _roster_of(meeting_dir: Path | None) -> tuple[Any, str] | None:
    """The roster the run used, from speakers.json, so the story's names check the same way."""
    if meeting_dir is None:
        return None
    path = meeting_dir / "speakers.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    used = data.get("roster") or {}
    file = used.get("file")
    if not file:
        return None
    # The path was written by the run that made speakers.json; a relative one is resolved from
    # that run's work folder, which is an ancestor of the meeting folder.
    candidates = [Path(file)]
    candidates += [parent / file for parent in [meeting_dir, *meeting_dir.parents]]
    found = next((p for p in candidates if p.is_file()), None)
    if found is None:
        # Runs before Nov 6, 2026 wrote "default" for the built-in roster they used. The run
        # still recorded which city and body that roster was, so the city folder's roster of
        # that same body is the record for it.
        return _roster_of_body(
            meeting_dir, str(used.get("city") or ""), str(used.get("body") or "")
        )
    try:
        return load_roster(found), str(found)
    except (OSError, ValueError):
        return None


def _roster_of_body(meeting_dir: Path, city: str, body: str) -> tuple[Any, str] | None:
    """The one roster file in the nearest cities/ folder above the meeting for ``city``'s
    ``body``, or None when there is none or more than one."""
    if not city or not body:
        return None
    for parent in meeting_dir.parents:
        cities = parent / "cities"
        if not cities.is_dir():
            continue
        found = []
        for file in [*cities.glob("*/roster.json"), *cities.glob("*/rosters/*.json")]:
            try:
                roster = load_roster(file)
            except (OSError, ValueError):
                continue
            if (roster.city.casefold(), roster.body.casefold()) == (
                city.casefold(),
                body.casefold(),
            ):
                found.append((roster, str(file)))
        return found[0] if len(found) == 1 else None
    return None


def _people_of(meeting_dir: Path | None, documents: Path | None, roundup: bool = False) -> People:
    """The people the run's rosters and this meeting's documents name.

    A roundup covers several meetings, so its records are every meeting's documents beside it.
    """
    found = _roster_of(meeting_dir)
    roster, roster_path = found if found else (None, "")
    rosters = [(roster, roster_path)] if roster else []
    # The writer also saw the city's other body rosters (rosters/*.json). Their members are
    # matched only by exact name: see load_people.
    # The roster file is either the city's own (<city>/roster.json) or one body's
    # (<city>/rosters/<body>.json); the city folder is one level up in the second case.
    parent = Path(roster_path).parent
    city_dir = parent.parent if parent.name == "rosters" else parent
    own = Path(roster_path).resolve() if roster_path else None
    files = list((city_dir / "rosters").glob("*.json"))
    if roster_path:
        # The city's own roster file is another body's roster when the meeting used a body's.
        files.append(city_dir / "roster.json")
    others = []
    for other in sorted(files):
        if own is not None and other.resolve() == own:
            continue  # the meeting's own roster, already the first entry: not another body's
        try:
            others.append((load_roster(other), str(other)))
        except (OSError, ValueError):
            continue
    pages = load_documents(documents) if documents and documents.exists() else None
    if roundup and meeting_dir is not None:
        merged = dict(pages or {})
        for sibling in sorted(meeting_dir.parent.glob("*/documents.json")):
            try:
                merged.update(load_documents(sibling))
            except (OSError, ValueError):
                continue
        pages = merged or None
    city_name = city_name_of(city_dir) if roster_path else ""
    return load_people(
        rosters,
        pages,
        str(documents) if documents else "",
        others,
        city_name=city_name,
    )


def _name_fixes(
    recap: Recap, people: People, transcript_texts: list[str] | tuple[str, ...] = ()
) -> list[dict[str, str]]:
    """The speech-to-text -> record name pairs for the recap and transcript the site prints.

    A name the site prints in the recap, a quote or a transcript page is set to the record's
    spelling. The correction is the names.py rule: a surname that matches the record (by sound
    or spelling, and by the printed seat or title) is certain; a phrase the record does not hold
    is left as the transcript has it, because guessing at every capitalised phrase in free text
    would rewrite the record wrongly.
    """
    pairs: list[tuple[str, str]] = []
    for claim in recap.claims:
        for text in (claim.text, claim.quote):
            pairs += seat_name_fixes(text, people)
            pairs += fixes(text, people)
    for text in transcript_texts:
        pairs += seat_name_fixes(text, people)
        pairs += fixes(text, people)
    # The site replaces a printed name wherever it appears, so a one-word name that this
    # meeting also says as an ordinary word ("Well" for Trustee Lowell, beside "well") is left
    # as printed.
    texts = [*(t for c in recap.claims for t in (c.text, c.quote)), *transcript_texts]
    ordinary = ordinary_words(texts)
    # A record name prints without its packet note: "Meosha Babbs (SVVSD)" is Meosha Babbs.
    pairs = [(wrong, re.sub(r"\s*\([^)]*\)", "", right).strip()) for wrong, right in pairs]
    pairs = [(wrong, right) for wrong, right in pairs if wrong != right and right]
    # One printed form has one record name; a form that matches two people is left as printed.
    targets: dict[str, set[str]] = {}
    for wrong, right in pairs:
        targets.setdefault(wrong, set()).add(right)
    # A lone word with no title is changed only when the meeting also names that person with
    # a title or in full ("Leaf" after "Commissioner Leaf" is Leef), or when it sounds like the
    # surname of a member of the meeting's own body on its roster and the meeting never puts
    # it after "the", "a" or the like: a roll call's "Trusty Joselyn" is Trustee Joslin, but
    # "the Burning" is not Trustee Browning. A word that is already a whole part of the
    # surname is a name of its own, not a mishearing: "Connor" may be someone named Connor,
    # not Council Member O'Connor.
    named = {right for wrong, right in pairs if " " in wrong.strip()}
    board = {person.last for person in people.persons if person.on_board and person.last}
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for wrong, right in pairs:
        if wrong in seen or len(targets[wrong]) > 1:
            continue
        words = wrong.split()
        # Two words with no title, each one the meeting also says as an ordinary word:
        # "Sharing Housing" beside "sharing" and "housing" is a group, not Karin Hoskin.
        if (
            len(words) > 1
            and words[0].lower() != right.split()[0].lower()
            and all(word.strip(",.;:?!").lower() in ordinary for word in words)
        ):
            continue
        if len(words) == 1:
            if wrong.lower() in ordinary:
                continue
            if not any(right in full.split() for full in named) and (
                right not in board
                or _after_a_determiner(wrong, texts)
                or wrong in re.split(r"[-'’]", right)
            ):
                continue
        seen.add(wrong)
        out.append({"from": wrong, "to": right})
    return out


_DETERMINER = r"(?i:the|a|an|this|that|these|those|our|their|his|her|its|my|your|some|any|no|every)"


def _after_a_determiner(word: str, texts: list[str]) -> bool:
    """The meeting says ``word`` after "the", "a", "our" and the like somewhere: a thing, not
    a person addressed by surname."""
    pattern = re.compile(rf"(?<!\w){_DETERMINER}\s+{re.escape(word)}(?!\w)")
    return any(pattern.search(text) for text in texts)


def episode_slug(recap: Recap, city_slug: str) -> str:
    """The id of a meeting's episode, and of its story: "2026-11-03-longmont-city-council".

    Only lowercase letters, digits and hyphens, which is what the site accepts: "Longmont Urban
    Renewal Authority (LURA)" is "longmont-urban-renewal-authority-lura", and the city's name is
    not said twice ("2026-11-10-longmont-urban-renewal-authority-lura")."""
    return meeting_slug(recap.meeting_date, recap.body, recap.video_id, city_slug)


def meeting_slug(meeting_date: str, body: str, video_id: str, city_slug: str) -> str:
    """``episode_slug`` from a recap's fields, for a caller holding the recap as data."""
    if video_id == ROUNDUP_ID:
        kind = "weekly-roundup"
    else:
        kind = re.sub(r"[^a-z0-9]+", "-", body.lower()).strip("-")
        kind = kind.removeprefix(f"{city_slug}-") or kind
    return fit_episode_id(f"{_iso_date(meeting_date)}-{city_slug}-{kind}", video_id)


def fit_episode_id(episode_id: str, video_id: str) -> str:
    """``episode_id`` when the site accepts it, else a shorter deterministic id that it does.

    An id is a public address and a media key, so an id that already passes is returned byte
    for byte. An id longer than the site's limit (a body with a long name, or a same-day
    sibling's session-kind suffix) keeps its start and ends with a short tail from the video id,
    so two long ids from one day stay apart. Fitting an id twice gives the same id."""
    if len(episode_id) <= SLUG_MAX_LENGTH:
        return episode_id
    tail = re.sub(r"[^a-z0-9]", "", video_id.lower())[-8:] or "meeting"
    suffix = f"-{tail}"
    head = episode_id[: SLUG_MAX_LENGTH - len(suffix)].rstrip("-")
    return f"{head}{suffix}"


#: The date a meeting title often starts with: "2026-11-11 Board of Education Regular Meeting".
_LEADING_DATE = re.compile(r"^\s*\d{4}-\d{2}-\d{2}\s*")
_PARENTHESES = re.compile(r"\([^)]*\)")


def meeting_suffix(title: str, body: str, video_id: str, city_slug: str = "") -> str:
    """The session kind a meeting's title names, as an id suffix: "study-session".

    A second meeting of one body on one day has its own title ("2026-11-11 Board of Education
    Study Session (Audio Only)") but the same body, date and city as the first, so its id needs
    the words that tell them apart. The date, the body's words, the city's words and any
    parenthetical note ("(Audio Only)") are dropped; what is left is the session kind. A title
    with nothing left gives a short suffix from the video id instead. Only lowercase letters,
    digits and hyphens."""
    text = _PARENTHESES.sub(" ", _LEADING_DATE.sub("", title))
    said = {
        word
        for phrase in (body, city_slug.replace("-", " "))
        for word in phrase.lower().split()
        if word
    }
    kept = [word.lower() for word in re.findall(r"[A-Za-z0-9]+", text) if word.lower() not in said]
    suffix = "-".join(kept)
    if suffix:
        return suffix
    digits = re.sub(r"[^a-z0-9]", "", video_id.lower())
    return digits[-8:] or "meeting"


def assemble_story(
    *,
    article_dir: Path,
    meeting_dir: Path,
    city_slug: str,
    published: str,
    slug: str | None = None,
) -> dict[str, Any]:
    """A published story as a stand-alone site file: no audio, no script. The same approved
    export is rendered when the story is added to an episode.

    ``published`` is used when the item has no publish time of its own. ``slug`` overrides the
    id computed from the recap: the run gives a second same-day meeting of one body its own.
    """
    recap, data = _meeting(meeting_dir)
    if recap.video_id == ROUNDUP_ID:
        raise EpisodeError("a roundup has no stand-alone story")
    segments = transcript_mod.from_json(data)
    article, evidence = _article(article_dir, recap, data, segments, meeting_dir / "documents.json")
    meta = json.loads((article_dir / "item.json").read_text(encoding="utf-8"))
    published_at = str(meta.get("published_at") or "")
    return {
        "id": fit_episode_id(slug or episode_slug(recap, city_slug), recap.video_id),
        "city": city_slug,
        "approved": True,
        "approved_by": f"editor desk, {published_at or published}",
        "board": recap.body,
        "meeting_title": str(data.get("title") or recap.body),
        "meeting_date": _iso_date(recap.meeting_date),
        "published": _aware(published_at) or published,
        "recap": {"claims": site_claims(evidence)},
        "video_url": _video_url(data),
        "media_url": _media_url(data),
        "article": article,
        "name_fixes": _name_fixes(
            recap,
            _people_of(meeting_dir, meeting_dir / "documents.json"),
            [s.text for s in segments],
        ),
    }


def _verify_export_hash(meta: dict[str, Any], **content: Any) -> None:
    expected = meta.get("content_hash")
    if expected and expected != compute_content_hash(
        meeting_id=meta["meeting_id"],
        title=meta["title"],
        meeting_date=meta["meeting_date"],
        kind=meta.get("kind", "episode"),
        **content,
    ):
        raise EpisodeError("the published export content does not match its desk hash")


def _aware(text: str) -> str | None:
    """The text when it is an ISO time with a zone offset, else None."""
    try:
        return text if datetime.fromisoformat(text).tzinfo is not None else None
    except ValueError:
        return None


def assemble(
    *,
    item_dir: Path,
    meeting_dir: Path,
    script_json: Path,
    audio_dir: Path,
    media_base_url: str,
    city_slug: str,
    published: str,
    article_dir: Path | None = None,
    slug: str | None = None,
) -> dict[str, Any]:
    """One site episode from an exported, approved item. Refuses if anything was changed.

    ``slug`` overrides the id computed from the recap, as ``assemble_story``'s does."""
    meta = json.loads((item_dir / "item.json").read_text(encoding="utf-8"))
    # "approved"/"approved_at" are from exports made before the editor desk.
    published_at = meta.get("published_at") or meta.get("approved_at")
    if meta.get("status") not in ("published", "approved") or not published_at:
        raise EpisodeError(f"{item_dir} is not a published export")
    recap, data = _meeting(meeting_dir)
    evidence, _ = _story_recap(meeting_dir, recap)
    script = load_script(script_json)
    approved_recap = (item_dir / "recap.txt").read_text(encoding="utf-8")
    approved_script = (item_dir / "script.txt").read_text(encoding="utf-8")
    _verify_export_hash(
        meta, recap=approved_recap, script=approved_script, speakers=meta.get("speakers")
    )
    _same("recap", approved_recap, recap_text(recap))
    # An export made before the label was removed still carries the old line as its second
    # line; parse_txt drops it, so the comparison is against the words that would publish.
    exported = parse_txt(approved_script)
    _same("script", render_txt(exported), render_txt(script))

    mp3 = audio_dir / "episode.mp3"
    chapters = json.loads((audio_dir / "chapters.json").read_text(encoding="utf-8"))
    roundup = recap.video_id == ROUNDUP_ID
    day = _iso_date(recap.meeting_date)
    slug = fit_episode_id(slug or episode_slug(recap, city_slug), recap.video_id)
    base = media_base_url.rstrip("/")
    names = meta.get("speakers") or {}
    segments = [] if roundup else transcript_mod.from_json(data)
    episode: dict[str, Any] = {
        "id": slug,
        "city": city_slug,
        "approved": True,
        "approved_by": f"editor desk, {published_at}",
        # A roundup's bodies joined run past the site's limit and would each make a board.
        "board": "Weekly roundup" if roundup else recap.body,
        "meeting_title": "Weekly roundup" if roundup else str(data.get("title") or recap.body),
        "meeting_date": day,
        "published": published,
        "headline": _headline(recap, meeting_dir, roundup),
        "recap": {"claims": site_claims(evidence)},
        "script": render_txt([line for line in script if not line.is_chapter]),
        "audio": {
            "url": f"{base}/{slug}.mp3",
            "duration_s": round(probe_duration(mp3), 2),
            "bytes": mp3.stat().st_size,
            "type": "audio/mpeg",
        },
        "chapters": [
            {"start": ch["startTime"], "title": ch["title"]} for ch in chapters["chapters"]
        ],
        "chapters_url": f"{base}/{slug}-chapters.json",
        "vtt_url": f"{base}/{slug}.vtt",
        "video_url": None if roundup else _video_url(data),
        "media_url": None if roundup else _media_url(data),
        "name_fixes": _name_fixes(
            recap,
            _people_of(meeting_dir, meeting_dir / "documents.json", roundup),
            [] if roundup else [s.text for s in segments],
        ),
        "transcript": None
        if roundup
        else [
            {
                "t": transcript_mod.hms(s.start),
                "speaker": _speaker(s, names),
                "text": s.text,
            }
            for s in segments
            if s.text
        ],
    }
    if article_dir is not None:
        episode["article"], evidence = _article(
            article_dir, recap, data, segments, meeting_dir / "documents.json"
        )
        episode["recap"] = {"claims": site_claims(evidence)}
    return episode


#: A real YouTube video id is 11 characters; "civicclerk-superiorco-42" is not one.
_YOUTUBE_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _video_url(data: dict[str, Any]) -> str | None:
    """The meeting video: the capture's own link, else its media address.

    A CivicClerk, eScribe or Vimeo meeting has no YouTube address; making one from its id
    (``youtube.com/watch?v=civicclerk-superiorco-43``) is a dead link. Without a real video the
    site gets None, and cites fall back to the meeting's documents.
    """
    source = data.get("source") or {}
    if source.get("video_url"):
        return str(source["video_url"])
    video_id = str(data.get("video_id") or "")
    if watch_url := watch_url_from_meeting_id(video_id):
        return watch_url
    media = _media_url(data)
    if media:
        return media
    if source.get("platform") == "youtube" or _YOUTUBE_ID.match(video_id):
        return f"https://www.youtube.com/watch?v={video_id}"
    return None


def meeting_video(data: dict[str, Any]) -> str:
    """The address an episode or story file of this meeting carries, "" when it has no video."""
    return _video_url(data) or _media_url(data) or ""


def _media_url(data: dict[str, Any]) -> str | None:
    """The source's own media address, for a meeting that is not on YouTube. None otherwise."""
    source = data.get("source") or {}
    return str(source.get("media_url") or "") or None


def _speaker(segment: transcript_mod.Segment, names: dict[str, str]) -> str:
    if segment.speaker and segment.speaker != UNKNOWN:
        return segment.speaker
    named = names.get(segment.voice or "", UNKNOWN)
    return named if named != UNKNOWN else UNKNOWN


def meeting_name_fixes(meeting_dir: Path) -> list[dict[str, str]]:
    """The name fixes a site file of this meeting gets, from the meeting's records as they are
    now: the same pairs ``assemble`` and ``assemble_story`` write."""
    recap, data = _meeting(meeting_dir)
    roundup = recap.video_id == ROUNDUP_ID
    segments = [] if roundup else transcript_mod.from_json(data)
    return _name_fixes(
        recap,
        _people_of(meeting_dir, meeting_dir / "documents.json", roundup),
        [s.text for s in segments],
    )


def refresh_name_fixes(site_file: Path, meeting_dir: Path) -> bool:
    """Set a built episode or story file's name fixes to what the current code and records give.

    A file is built again only when its desk item changes, so a better name match (or a roster
    corrected since) would never reach a published meeting. Only ``name_fixes`` is rewritten:
    the publish time, audio and text stay as approved. Returns whether the file changed."""
    episode = json.loads(site_file.read_text(encoding="utf-8"))
    pairs = meeting_name_fixes(meeting_dir)
    if episode.get("name_fixes") == pairs:
        return False
    episode["name_fixes"] = pairs
    site_file.write_text(json.dumps(episode, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return True
