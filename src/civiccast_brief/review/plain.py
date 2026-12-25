"""Plain-language copy for the editor desk's presentation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from civiccast_brief.review.store import DeskItem, HistoryEntry, SiteChange
from civiccast_brief.weekly.on_site import AUDIO_LEFT, OnSite
from civiccast_brief.weekly.on_site import key as on_site_key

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
    "ROUNDUP:",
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
_ARTICLE_ISSUE = re.compile(r"^.*?\s+(?P<code>[a-z][a-z0-9_]*):\s*(?P<message>.+)$", re.IGNORECASE)
_HEADLINE_NAME = re.compile(r"name\s+['\"](?P<name>[^'\"]+)['\"]", re.IGNORECASE)
_GENERAL_ARTICLE = "An automated check stopped this story for a reason that needs a closer look"
_GENERAL_CHECK = "an automated check found a problem"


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


def _trimmed_parts(note: str) -> tuple[str, str]:
    """The date and reason in an automatic ``trimmed ...`` hold note."""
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
    return date, reason


def _held_note(entry: HistoryEntry | None) -> str:
    if entry is None or entry.action != "held" or entry.status != "held":
        return ""
    return (entry.note or "").strip()


def _script_message(line: str) -> str:
    for pattern in (_SCRIPT_ISSUE, _SCRIPT_MODEL):
        match = pattern.match(line)
        if match:
            message = _trim_punctuation(match.group(1))
            if message:
                return message
    return ""


def _article_issue(line: str) -> tuple[str, str, str] | None:
    match = _ARTICLE_ISSUE.match(line)
    if not match:
        return None
    prefix = line[: match.start("code")].strip()
    if not prefix:
        return None
    return prefix, match.group("code").casefold(), match.group("message").strip()


def _article_reason(where: str, code: str, message: str) -> str:
    """One checked article issue in words an editor can act on, never raw report text."""
    where_l = where.casefold()
    code_l = code.casefold()
    if code_l == "name" and "headline" in where_l:
        match = _HEADLINE_NAME.search(message)
        if match:
            return (
                f"The headline says '{match.group('name')}', but the story's facts do not "
                "mention that name"
            )
        return "The headline names someone the story's facts do not mention"
    if code_l == "news_lead":
        return "The headline or first paragraph does not state the meeting's biggest news"
    if code_l == "news_headline":
        return "The headline does not name the meeting's biggest news"
    if code_l == "record_term":
        return "A name, number or item in the story does not match the meeting documents"
    if code_l == "uncited_page":
        return "A paragraph does not cite the document page it came from"
    return _GENERAL_ARTICLE


def _report_issue(lines: list[str]) -> str:
    for line in lines:
        if line.startswith(_CHECK_REPORT_PREFIXES):
            continue
        if line.startswith("HELD:"):
            return _trim_punctuation(line[5:]) or _GENERAL_CHECK
        script = _script_message(line)
        if script:
            return script
        issue = _article_issue(line)
        if issue is not None:
            return _article_reason(*issue)
        # Keep a report's unrecognised internal line out of the main view. The raw text
        # is still available in the closed Check details.
        return _GENERAL_CHECK
    return _GENERAL_CHECK


def check_issue(note: str) -> str:
    """The first check issue in plain words, without report headers or punctuation."""
    lines = [" ".join(line.split()) for line in str(note or "").splitlines() if line.strip()]
    if lines and lines[0] == "Editor requested review.":
        lines = lines[1:]
    if not lines:
        return _GENERAL_CHECK
    if any(line.startswith("CHECK RESULT:") for line in lines):
        return _report_issue(lines)
    script = _script_message(lines[0])
    if script:
        return script
    issue = _article_issue(lines[0])
    if issue is not None:
        return _article_reason(*issue)
    return _trim_punctuation(lines[0]) or _GENERAL_CHECK


def _sentence(text: str) -> str:
    clean = _trim_punctuation(text)
    return f"{clean}." if clean else "."


def check_summary(item: DeskItem) -> str:
    """What the automated checks found, in a sentence a reader can scan."""
    if item.checks_passed is None:
        return "The automated checks have not run on this text yet."
    if item.checks_passed:
        return "Every automated check passed."
    return _sentence(check_issue(item.checks_note))


def stop_reason(item: DeskItem) -> str:
    """Why a waiting story stopped on the desk, in one plain sentence."""
    if item.checks_passed is None:
        return "The automated checks have not run on this text yet."
    if item.checks_passed:
        return "Every automated check passed. It is waiting for your decision."
    return _sentence(check_issue(item.checks_note))


@dataclass(frozen=True)
class SiteLine:
    """Where an item's last press stands on the public site, in one sentence."""

    text: str
    state: str


def site_line(
    change: SiteChange, item: DeskItem, site: OnSite, going: str, problem: str = ""
) -> SiteLine | None:
    """Compare the item with what the site holds now. A press's own record only adds what is
    being done about a difference, or why that failed: the weekly run changes the site too, so
    "done" on an old press proves nothing today.

    ``going`` is "now" when an update is working on this press or about to, "after" when it has
    to wait for another run, "" when nothing is under way. While it is under way the last deploy
    proves nothing either: the update that runs may be putting on what this press takes off.
    ``problem`` is why this desk cannot update the site at all, when it cannot."""
    off = item.status != "published"
    finished = change.state == "done"
    shown = None if site.items is None else site.items.get(on_site_key(item.kind, item.meeting_id))
    under_way = bool(going) and not finished
    if (
        site.items is not None
        and not under_way
        and (
            shown is None and (finished or not _audio_left(item, site))
            if off
            else shown == item.content_hash
        )
    ):
        return SiteLine("Off the site." if off else "This version is on the site.", "done")
    if finished and not (off and shown is not None and change.wanted == "off"):
        return None  # nothing is known, or a program's change waits for its own update
    if under_way and not problem:
        if going == "after":
            then = "it comes off" if off else "this version goes on"
            return SiteLine(f"Waiting for the current run to finish, then {then}.", "waiting")
        now = "Taking it off the site now." if off else "Putting this version on the site now."
        return SiteLine(now, "waiting")
    if finished:
        reason = "a later update put it back. Press Kill to take it off"
    else:
        reason = _failure(change, item, site, shown)
    start = "NOT off the site" if off else "This version is NOT on the site"
    return SiteLine(f"{start}: {(problem or reason).rstrip('.')}.", "failed")


def _audio_left(item: DeskItem, site: OnSite) -> bool:
    return item.kind == "episode" and item.meeting_id in site.media_left


def _failure(change: SiteChange, item: DeskItem, site: OnSite, shown: str | None) -> str:
    """Why a press is not on the site now. A later run may have done half of it since."""
    page_down = change.wanted == "off" and site.items is not None and shown is None
    if page_down and _audio_left(item, site):
        return change.reason if change.reason.startswith(AUDIO_LEFT) else AUDIO_LEFT
    if shown is not None and change.reason.startswith(AUDIO_LEFT):
        return "a later update put its page back"
    return change.reason or "the site update did not finish. The Weekly job page has its output"


def withdrawn_line(item: DeskItem, site: OnSite, when: str) -> SiteLine | None:
    """For a killed or unpublished item with no press on record: a weekly-only city's, or one
    from before the desk kept records, which may still be public. ``when`` is the "update" or
    "weekly run" that takes it off."""
    if item.status not in ("held", "killed"):
        return None
    items = site.items or {}
    if on_site_key(item.kind, item.meeting_id) in items or _audio_left(item, site):
        return SiteLine(f"Comes off with the next {when}.", "later")
    if item.status == "held" and item.note != "unpublished":
        return None
    if site.items is not None:
        return SiteLine("Off the site.", "done")
    return SiteLine(f"If it is on the site, it comes off with the next {when}.", "later")


def held_kind(entry: HistoryEntry | None) -> str:
    """Classify a held item for its label and section: did_not_run, old_story, or held."""
    note = _held_note(entry)
    lower = note.casefold()
    if lower.startswith("system did not run:"):
        return "did_not_run"
    if lower.startswith("trimmed") and "older than" in lower:
        return "old_story"
    return "held"


def held_label(entry: HistoryEntry | None) -> str:
    """The tag for a held item: Did not run, Old story, or Held."""
    return {"did_not_run": "Did not run", "old_story": "Old story"}.get(held_kind(entry), "Held")


def held_reason(entry: HistoryEntry | None) -> str:
    """Why an item is held, taken from its latest held history entry."""
    if entry is None or entry.action != "held" or entry.status != "held":
        return "It is held and stays off the site until you publish it."

    note = (entry.note or "").strip()
    lower = note.casefold()
    when = _short_date(entry.at)
    on = f" on {when}" if when else ""
    kind = held_kind(entry)

    if kind == "did_not_run":
        remainder = note.split(":", 1)[1].strip()
        reason = _trim_punctuation(check_issue(remainder)) or "an automated check found a problem"
        return f"This story did not run: {reason}. Nothing to do."

    if kind == "old_story":
        date, _reason = _trimmed_parts(note)
        date = date or when
        held_on = f" on {date}" if date else ""
        return f"Put away{held_on} because it was more than a week old. Nothing to do."

    if lower.startswith("trimmed"):
        date, reason = _trimmed_parts(note)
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
        return f"You unpublished it{on}. It is held until you publish it."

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
            return "You unpublished it."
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
            "roundup:",
            "script:",
            "deterministic:",
            "model check:",
            "no issues.",
            "editor requested review",
            "auto-publish",
            "unpublished",
            "system did not run:",
            "trimmed",
        )
    ):
        return ""
    if entry.action.casefold() in ("staged", "rechecked", "redone", "published"):
        return ""
    return note
