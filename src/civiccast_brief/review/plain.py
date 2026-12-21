"""Plain-language copy for the editor desk's presentation."""

from __future__ import annotations

import re
from datetime import datetime

from civiccast_brief.review.store import DeskItem, HistoryEntry

_MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)
_CHECK_REPORT_PREFIXES = (
    "CHECK RESULT:",
    "Article:",
    "Script:",
    "Deterministic:",
    "Model check:",
    "No issues.",
    "Editor requested review.",
)
_SCRIPT_ISSUE = re.compile(
    r"^line\s+\d+\s+\[.*\]\s+(?:ERROR|WARNING)\s+\S+:\s*(.+)$", re.IGNORECASE
)
_SCRIPT_MODEL = re.compile(r"^line\s+\d+\s+\[.*\]\s+MODEL\s+[^:]+:\s*(.+)$", re.IGNORECASE)
_ARTICLE_ISSUE = re.compile(r"^.*?\s+[A-Za-z_][A-Za-z0-9_-]*:\s*(.+)$")


def _trim_punctuation(text: str) -> str:
    return text.strip().rstrip(".?!").strip()


def _short_date(value: str | None) -> str:
    """Dec 1 for an ISO date or timestamp; empty when it cannot be read."""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = datetime.strptime(text[:10], "%Y-%m-%d")
        except ValueError:
            return ""
    return f"{_MONTHS[parsed.month - 1]} {parsed.day}"


def _issue_message(line: str) -> str:
    """The message after the issue code in an article or script report line."""
    for pattern in (_SCRIPT_ISSUE, _SCRIPT_MODEL, _ARTICLE_ISSUE):
        match = pattern.match(line)
        if match:
            message = _trim_punctuation(match.group(1))
            if message:
                return message
    return _trim_punctuation(line)


def check_issue(note: str) -> str:
    """The first flagged issue in plain words, without report headers or punctuation."""
    lines = [" ".join(line.split()) for line in str(note or "").splitlines() if line.strip()]
    if lines and lines[0] == "Editor requested review.":
        lines = lines[1:]
    if not lines:
        return "an automated check found a problem"
    if any(line.startswith("CHECK RESULT:") for line in lines):
        for line in lines:
            if line.startswith(_CHECK_REPORT_PREFIXES):
                continue
            if ": " in line:
                message = _issue_message(line)
                if message:
                    return message
            return _trim_punctuation(line) or "an automated check found a problem"
        return "an automated check found a problem"
    return _trim_punctuation(lines[0]) or "an automated check found a problem"


def check_summary(item: DeskItem) -> str:
    """What the automated checks found, in a sentence a reader can scan."""
    if item.checks_passed is None:
        return "The automated checks have not run on this text yet."
    if item.checks_passed:
        return "Every automated check passed."
    return f"The check flagged: {check_issue(item.checks_note)}."


def held_reason(entry: HistoryEntry | None) -> str:
    """Why an item is held, taken from its latest held history entry."""
    if entry is None or entry.action != "held" or entry.status != "held":
        return "It is held and stays off the site until you publish it."

    note = (entry.note or "").strip()
    lower = note.casefold()
    when = _short_date(entry.at)
    on = f" on {when}" if when else ""

    if lower.startswith("trimmed"):
        rest = note[len("trimmed") :].strip()
        date = ""
        reason = rest
        if rest.startswith(":"):
            reason = rest[1:].strip()
        elif ":" in rest:
            left, right = rest.split(":", 1)
            if _short_date(left):
                date, reason = _short_date(left), right.strip()
        elif rest:
            first, _, remaining = rest.partition(" ")
            if _short_date(first):
                date, reason = _short_date(first), remaining.strip()
        date = date or when
        reason = _trim_punctuation(reason) or "it was no longer needed"
        held_on = f" on {date}" if date else ""
        return f"Held automatically{held_on}: {reason}, so it was taken off the site."

    if lower.startswith(("auto-", "auto ", "system ")):
        if lower.startswith(("auto-", "auto ")):
            reason = note[5:].strip()
        else:
            reason = note[7:].strip()
        reason = _trim_punctuation(reason) or "it needed another look"
        return f"Held automatically{on}: {reason}, so it was taken off the site."

    if lower.startswith("redo:"):
        reason = _trim_punctuation(note.split(":", 1)[1])
        if reason.casefold().startswith("held"):
            reason = _trim_punctuation(reason[4:].lstrip(", "))
        detail = f": {reason}" if reason else ""
        return f"Held automatically after a redo{detail}. It stays off the site."

    if lower == "unpublished":
        return f"You took it off the site{on}. It stays off the site until you publish it."

    if not note:
        return f"You set it aside{on}, so it stays off the site until you publish it."

    if lower == "editor" or lower.startswith("editor:"):
        detail = _trim_punctuation(note.split(":", 1)[1]) if ":" in note else ""
        because = f": {detail}" if detail else ""
        return f"You set it aside{on}{because}, so it stays off the site until you publish it."

    return (
        f"It was held{on}: {_trim_punctuation(note)}. It stays off the site until you publish it."
    )


def history_sentence(entry: HistoryEntry) -> str:
    """One state change in plain words."""
    action = (entry.action or "").casefold()
    note = (entry.note or "").strip()
    lower = note.casefold()

    if action == "published":
        if lower.startswith("auto-publish"):
            if "checks passed" in lower:
                return "Published automatically - checks passed."
            if "recheck" in lower:
                return "Published automatically - checks passed on recheck."
            if "redo" in lower:
                return "Published automatically - checks passed on redo."
            return "Published automatically."
        if lower == "editor":
            return "You published it."
        if lower.startswith("editor (edited)"):
            return "You published the edited text."
        return "Published."

    if action == "staged":
        return "Added to the desk for review."
    if action == "rechecked":
        return "The automated check ran again."
    if action == "redone":
        return "The weekly job made a new draft."
    if action == "edited":
        return "You edited it and sent it back to review."
    if action in ("redraft", "redrafted"):
        return "You asked for a redraft."
    if action == "held":
        if lower == "unpublished":
            return "You took it off the site."
        if lower.startswith(("trimmed", "auto-", "auto ", "system ", "redo:")):
            return held_reason(entry)
        if not note:
            return "You set it aside."
        if lower == "editor" or lower.startswith("editor:"):
            return held_reason(entry)
        return "Held."
    if action == "killed":
        return "You killed it."
    if action == "migrated":
        return "Moved from the producer screen to the desk."

    readable_action = action.replace("_", " ") or "changed"
    readable_status = entry.status.replace("_", " ") or "the desk"
    return f"{readable_action.capitalize()} ({readable_status})."


def history_note(entry: HistoryEntry) -> str:
    """A short raw note worth keeping beside the plain history sentence, if any."""
    note = (entry.note or "").strip()
    if not note or len(note) > 120 or "\n" in note or "\r" in note:
        return ""
    lower = note.casefold()
    if lower.startswith(
        (
            "check result:",
            "article:",
            "script:",
            "deterministic:",
            "model check:",
            "no issues.",
            "editor requested review",
            "auto-publish",
            "unpublished",
        )
    ):
        return ""
    if entry.action.casefold() in ("staged", "rechecked", "redone", "published"):
        return ""
    return note
