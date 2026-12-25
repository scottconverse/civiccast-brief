"""The records of one meeting, read from the files its run saved beside ``recap.json``.

The captions, documents, roster and recorded votes are what a story and an audio script are both
judged against, so both load them here."""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from civiccast_brief.article import ground
from civiccast_brief.article.names import People, city_name_of, load_people
from civiccast_brief.article.writer import DocPage, claim_speakers, load_documents
from civiccast_brief.meeting import transcript as transcript_mod
from civiccast_brief.meeting.roster import MEETING_ROSTER_FILE, load_roster
from civiccast_brief.script.checker import header_text
from civiccast_brief.script.recap import load_recap
from civiccast_brief.script.writer import ROUNDUP_ID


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


def _pages(args: argparse.Namespace) -> dict[str, DocPage] | None:
    path = args.documents or args.recap.with_name("documents.json")
    if not path.exists():
        return None
    return load_documents(path)


def _documents_data(args: argparse.Namespace) -> dict[str, Any]:
    path = args.documents or args.recap.with_name("documents.json")
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def votes_text_from(data: dict[str, Any]) -> str:
    from civiccast_brief.weekly.minutes import votes_from_documents

    return votes_from_documents(data)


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


def meeting_record(
    recap_path: Path, city: Path | None, roster: Path | None
) -> ground.MeetingRecord:
    """The record of the meeting whose run saved ``recap_path``."""
    recap = load_recap(recap_path)
    args = argparse.Namespace(
        recap=recap_path,
        city=city or recap_path.parent,
        transcript=None,
        documents=None,
        roster=roster,
    )
    pages = _pages(args)
    people = _people(args, recap, pages)
    segments = _segments(args, recap) or []
    votes, _ = _votes_and_members(args, recap, _documents_data(args), segments, people, pages)
    return _meeting_record(args, recap, votes, people, pages, brief=False)
