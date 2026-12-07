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
from datetime import date
from pathlib import Path
from typing import Any

from civiccast_brief.script.recap import Recap, save_recap
from civiccast_brief.weekly.documents import DOCUMENTS_NAME
from civiccast_brief.weekly.find import Found

AGENDA = "agenda"
MINUTES = "minutes"
AGENDA_LABEL = "From the agenda"
MINUTES_LABEL = "From the minutes"
TRANSCRIPT_NAME = "transcript.json"
RECAP_NAME = "recap.json"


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
