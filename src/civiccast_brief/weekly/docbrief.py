"""A written brief for a meeting that has documents but no video.

A day a city lists only documents (an agenda, a packet, its minutes) has no captions to sum up,
so the weekly run used to record it as "not run". With ``--document-briefs`` it becomes a short
story built from those documents alone:

- **minutes** present: a "From the minutes" brief of what the body decided, with each vote's
  tally as the minutes print it;
- only agenda/packet: a "From the agenda" brief of what the body is scheduled to consider, which
  must never say anything was decided (:func:`~civiccast_brief.article.writer.outcome_issues`).

The desk's own story path does the writing (Scott's report-local-news skill, the same checks as a
meeting story, the same ``article`` desk item and site story), so this module only makes the run
folder look like a meeting's: ``documents.json``, a recap header with no claims, and an empty
transcript. Everything a reader sees is checked against the cited document pages.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

from civiccast_brief.script.recap import Recap, save_recap
from civiccast_brief.weekly.documents import DOCUMENTS_NAME
from civiccast_brief.weekly.find import Found

AGENDA = "agenda"
PACKET = "packet"
MINUTES = "minutes"
AGENDA_LABEL = "From the agenda"
MINUTES_LABEL = "From the minutes"
TRANSCRIPT_NAME = "transcript.json"
RECAP_NAME = "recap.json"

#: An email's header lines. A board's WebLink folder files its correspondence (emails and memos)
#: beside the agendas, and the lister labels every one of them "agenda" because the name says
#: neither agenda nor minutes (Boulder's Water Resources Advisory Board, November 2026). The
#: documents' own text is what tells an email apart from an agenda.
_EMAIL_HEADER = re.compile(r"(?im)^\s*(from|to|cc|bcc|subject|date|sent)\s*:")
#: A numbered or lettered agenda item: "1. Call to Order", "2) Approval of ...", "A. Item".
_AGENDA_ITEM = re.compile(r"(?im)^\s*(?:\d{1,2}|[A-Z])\s*[.)]\s+[A-Z0-9]")
#: An agenda heading a packet prints: "AGENDA", "AGENDA ITEM", "AGENDA TITLE", "Agenda Highlights".
_AGENDA_HEADING = re.compile(r"(?im)^\s*agenda(?:\s+(?:item|title|highlights)\b|\s*:?\s*$)")
#: The phrases almost every agenda has. "Public comment" is left out: a resident's email about
#: written public comments is correspondence, not an agenda item.
_AGENDA_PHRASE = re.compile(
    r"(?i)\b(?:call to order|approval of (?:the )?(?:\w+ )?minutes|adjourn)"
)


class BriefSkipped(Exception):
    """The documents cannot make a brief: they are correspondence, or list no agenda items.

    A skip, not a failure: the meeting is recorded "not run" with this reason and tried again
    on a later run, when its agenda or minutes may be listed.
    """


class DocumentsUnreadable(Exception):
    """The meeting lists documents, but none could be read.

    A NOTE, not a failure: the meeting is recorded "not run" and tried again on a later run,
    while the rest of the city's run still succeeds.
    """


def _text_of(document: dict[str, Any]) -> str:
    return "\n".join(
        str(page.get("text") or "")
        for page in document.get("pages") or []
        if isinstance(page, dict)
    )


def _is_correspondence(text: str) -> bool:
    """Whether a document is an email: two or more of its header lines ("From:", "To:", ...)."""
    return len({match.group(1).lower() for match in _EMAIL_HEADER.finditer(text)}) >= 2


def _has_agenda_items(text: str) -> bool:
    """Whether a document prints agenda items, a heading, or the phrases every agenda has."""
    return bool(
        _AGENDA_ITEM.search(text) or _AGENDA_HEADING.search(text) or _AGENDA_PHRASE.search(text)
    )


def brief_problem(data: dict[str, Any]) -> str | None:
    """Why the documents cannot make a brief, or ``None`` when they can.

    A brief uses an agenda, a packet or minutes. An email list is none of them, and a document
    with no agenda items is not an agenda, however the source labelled it.
    """
    documents = [doc for doc in data.get("documents") or [] if isinstance(doc, dict)]
    readable = [doc for doc in documents if _text_of(doc).strip()]
    if not readable:
        return "the documents have no text to read"
    if any(doc.get("kind") in (MINUTES, PACKET) for doc in readable):
        return None
    if any(_has_agenda_items(_text_of(doc)) for doc in readable):
        return None
    if all(_is_correspondence(_text_of(doc)) for doc in readable):
        return (
            "the only documents are correspondence (an email or memo list), "
            "not an agenda, packet or minutes"
        )
    return "the documents list no agenda items, so there is no agenda, packet or minutes to brief"


def brief_kind(data: dict[str, Any]) -> str:
    """``minutes`` when the documents hold readable minutes, else ``agenda``."""
    for document in data.get("documents") or []:
        if not isinstance(document, dict) or document.get("kind") != MINUTES:
            continue
        if any(str(page.get("text") or "").strip() for page in document.get("pages") or []):
            return MINUTES
    return AGENDA


def brief_label(kind: str) -> str:
    return MINUTES_LABEL if kind == MINUTES else AGENDA_LABEL


def _month_day(day: date) -> str:
    return f"{day:%B} {day.day}, {day.year}"


def city_slug(city: Path) -> str:
    """The site's city slug from ``city.json``; the folder name when it has none."""
    try:
        data = json.loads((city / "city.json").read_text(encoding="utf-8"))
        slug = str(data.get("slug") or "").strip()
        if slug:
            return slug
    except (OSError, ValueError, AttributeError):
        pass
    return city.name


def recap_for(meeting: Found, slug: str) -> Recap:
    """The recap header a document brief needs: no claims of its own.

    The skill run writes the claims its story rests on (``story-recap.json``); this file only
    carries the meeting's name, body, date and the state key the desk files it under.
    """
    return Recap(
        city=slug,
        body=meeting.body or meeting.title,
        meeting_date=_month_day(meeting.day),
        video_id=meeting.key,
        claims=(),
    )


def write_inputs(folder: Path, city: Path, meeting: Found) -> str:
    """Write ``recap.json`` and an empty ``transcript.json`` when missing. Returns the kind."""
    folder.mkdir(parents=True, exist_ok=True)
    data = json.loads((folder / DOCUMENTS_NAME).read_text(encoding="utf-8"))
    kind = brief_kind(data)
    recap_path = folder / RECAP_NAME
    if not recap_path.is_file():
        save_recap(recap_for(meeting, city_slug(city)), recap_path)
    transcript_path = folder / TRANSCRIPT_NAME
    if not transcript_path.is_file():
        transcript_path.write_text(
            json.dumps(
                {
                    "video_id": meeting.key,
                    "title": meeting.title,
                    "meeting_date": _month_day(meeting.day),
                    "segments": [],
                },
                indent=1,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
    return kind
