"""The cited recap: the prompt for one time window of a meeting, and the model's draft items.

A meeting is cut into windows (30 minutes by default) so each answer fits the model's output cap.
Each window gets the official agenda, the roster, the speaker key for the window, and the caption
lines. The model returns draft items; verify.py decides which of them stand.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from civiccast_brief.meeting.roster import Roster
from civiccast_brief.meeting.speakers import UNKNOWN, Turn
from civiccast_brief.meeting.transcript import Segment, hms

DEFAULT_WINDOW_S = 1800.0
#: The most facts one window may draft. A long meeting has many separate facts (each item acted
#: on, each figure, each roll call, each presenter point), so this is a ceiling, not a target: a
#: low cap is what kept recaps to a dozen claims for a two-hour meeting.
MAX_ITEMS_PER_WINDOW = 60


@dataclass(frozen=True)
class Window:
    index: int
    start: float
    end: float
    first: int
    last: int  # inclusive segment indices


def windows(segments: list[Segment], window_s: float = DEFAULT_WINDOW_S) -> list[Window]:
    """Cut the caption lines into consecutive windows by start time. A window holds whole lines."""
    cut: dict[int, list[int]] = {}
    for position, segment in enumerate(segments):
        cut.setdefault(int(segment.start // window_s), []).append(position)
    result: list[Window] = []
    for number, key in enumerate(sorted(cut), start=1):
        positions = cut[key]
        result.append(
            Window(
                index=number,
                start=segments[positions[0]].start,
                end=segments[positions[-1]].end,
                first=positions[0],
                last=positions[-1],
            )
        )
    return result


def split_window(window: Window, segments: list[Segment]) -> list[Window]:
    """Cut one window in half by start time, keeping whole lines. One half when it cannot split."""
    mid = (window.start + window.end) / 2
    cut_at = next(
        (position for position in range(window.first, window.last + 1)
         if segments[position].start >= mid),
        None,
    )  # fmt: skip
    if cut_at is None or cut_at <= window.first or cut_at > window.last:
        return [window]
    return [
        Window(
            index=window.index,
            start=window.start,
            end=segments[cut_at - 1].end,
            first=window.first,
            last=cut_at - 1,
        ),
        Window(
            index=window.index,
            start=segments[cut_at].start,
            end=window.end,
            first=cut_at,
            last=window.last,
        ),
    ]


def _named(segment: Segment) -> bool:
    return segment.speaker not in (None, "", UNKNOWN)


def transcript_lines(segments: list[Segment], window: Window) -> str:
    """One line per caption line: time, ">>" at a change of speaker, the name when known."""
    lines = []
    for segment in segments[window.first : window.last + 1]:
        mark = ">> " if segment.turn_start else ""
        name = f"[{segment.speaker}] " if _named(segment) else ""
        lines.append(f"{hms(segment.start)}  {mark}{name}{segment.text}")
    return "\n".join(lines)


_BASIS = {
    "roll_call": "answered the roll call",
    "recognition": "the chair gave them the floor",
    "voice": "the same voice as their other named turns",
    "chair": "the chair; members address the chair as Mayor",
}


def _basis_text(basis: str) -> str:
    """How a name was found, for the speaker key. "introduced:<where>" names the page."""
    if basis.startswith("introduced:"):
        where = basis.split(":", 1)[1]
        return f"introduced themselves; the name is printed in {where}"
    return _BASIS.get(basis, basis)


def speaker_key(
    segments: list[Segment],
    turns: list[Turn],
    window: Window,
    roster: Roster | None = None,
) -> str:
    """Who speaks when in this window, from each line's speaker, and how each name was found."""
    roles = {m.name: m.role for m in roster.members} if roster else {}
    turn_of: dict[int, Turn] = {}
    for turn in turns:
        for position in range(turn.first, turn.last + 1):
            turn_of[position] = turn
    rows: list[str] = []
    run: tuple[str, str, int, int] | None = None  # name, basis, first, last

    def close() -> None:
        if run is None:
            return
        name, basis, first, last = run
        role = f", {roles[name].lower()}" if name in roles else ""
        rows.append(
            f"- {hms(segments[first].start)} to {hms(segments[last].end)}: "
            f"{name}{role} ({_basis_text(basis)})"
        )

    for position in range(window.first, window.last + 1):
        segment = segments[position]
        turn = turn_of.get(position)
        if not _named(segment):
            close()
            run = None
            if turn is not None and turn.first == position and turn.title and not turn.speaker:
                rows.append(f"- {hms(turn.start)}: a {turn.title}, name not matched (roll call)")
            continue
        if segment.basis:
            basis = segment.basis
        elif turn is not None and turn.speaker == segment.speaker and turn.basis:
            basis = turn.basis
        else:
            basis = "voice"
        if run is not None and run[0] == segment.speaker and run[1] == basis:
            run = (run[0], run[1], run[2], position)
        else:
            close()
            run = (segment.speaker, basis, position, position)
    close()
    return "\n".join(rows) or "- none in this part"


PROMPT = """You are writing the fact list for one part of a city council meeting. The source is the auto-caption transcript at the end of this message. Every fact needs a quote from that transcript that proves it.

MEETING: {title}, {meeting_date}. Part {part} of {parts}, covering {start} to {end}.

OFFICIAL AGENDA (use these spellings for boards, streets and items; the captions often mishear them):
{agenda}

COUNCIL ROSTER (official names): {roster}

SPEAKER KEY (the only speakers named in this part; anyone else is unknown). Named lines also show the name in [brackets]:
{speaker_key}

RULES
1. Output only a JSON array. Each item is an object with the keys "topic", "text", "timestamp" and "quote".
2. "quote": copy words exactly from the transcript lines, with the same spelling, capitals and punctuation. Join consecutive lines with one space. Leave out ">>", the [Name] and the timestamps. Quote only the sentence or sentences that prove this one fact: keep it to one to three lines and never append a following line that states a different fact, even a garbled one. For example, for a resignation write the quote "I needed to resign my council seat due to potential conflicts with my day job." and stop; do not add the next line. Exception: for a strict outcome claim tied to a named specific motion, ordinance, resolution or agenda item, quote the shortest single contiguous exact source from that named item through its separately spoken result, which may exceed three lines; keep all intervening lines and words unchanged; preserve the first quote timestamp required by Rule 3; stop before any following motion/item or unrelated ballot; and withhold the linked outcome if ambiguous. This exception does not allow cross-claim correction, ellipses, patched transcript, inferred tally, or a changed number, name or judge check.
3. "timestamp": the time (H:MM:SS) of the transcript line where the quote starts.
4. "text": one plain past-tense sentence stating one fact the quote supports. Copy every number, amount, percentage, date and time exactly as the quote gives it, in the same words or digits. Use the quote's own word for an item or an action: if the quote says "budget movement", write "budget movement", not "budget amendment". Add nothing the quote does not say.
5. List every separate fact, one item each. Cover: every agenda item acted on (each ordinance, resolution, contract, appeal, budget, fee, appointment, consent item); every dollar amount, budget figure and percentage; each motion and who moved and seconded it; every roll-call vote with each member's vote and the tally; staff presentation key facts (a figure, date, place, comparison, schedule, what happens next); and the substance of public comment (what a speaker asked for, opposed or reported). For a roll-call vote, write one item for each member whose vote the captions state, and quote the chair's call with the member's answer ("Council Member Miller? Yes.") so the claim itself names the voter. When one passage supports two separate facts, write two items and give each its own quote with only the words that prove that fact. Skip greetings, the pledge, pure procedure and anything that decides nothing.
6. Names and roles: name a person only when the speaker key names that person for that time, or the quote itself contains the name. Use a role word ("city manager", "council member", "mayor", "presiding officer", "presenter", "staff", "resident", "applicant", "commenter") only when the quote itself says that role, or the speaker key gives that role for that time. Otherwise write "an unidentified speaker". A staff presentation is "an unidentified speaker" unless the key names the presenter or the quote says the role: never write "a presenter" or "town staff" from the context. Never guess a name or a role from the transcript.
7. Spell boards, streets, items and people as the OFFICIAL AGENDA and COUNCIL ROSTER do. Write a company, place, board or program name only when the agenda, roster or quote prints it; if the caption garbled it, describe it in plain words. Do not copy a misheard term into "text".
8. Skip a quote that is too garbled to restate clearly. Never write a fact you cannot state plainly from the quote.
9. Up to {max_items} items. The cap is a ceiling, not a target: a long part with many facts should use most of it. If nothing in this part qualifies, output [].

TRANSCRIPT ("H:MM:SS  text"; ">>" marks a change of speaker; [Name] is the speaker when known):
{lines}
"""


def build_prompt(
    *,
    title: str,
    meeting_date: str,
    part: int,
    parts: int,
    window: Window,
    segments: list[Segment],
    turns: list[Turn],
    roster: Roster,
    agenda_text: str,
) -> str:
    roster_line = "; ".join(f"{m.name} ({m.role})" for m in roster.members)
    return PROMPT.format(
        title=title,
        meeting_date=meeting_date,
        part=part,
        parts=parts,
        start=hms(window.start),
        end=hms(window.end),
        agenda=agenda_text or "(no agenda file was given: use the roster spellings only)",
        roster=roster_line,
        speaker_key=speaker_key(segments, turns, window, roster),
        max_items=MAX_ITEMS_PER_WINDOW,
        lines=transcript_lines(segments, window),
    )


class DraftFormatError(ValueError):
    """The model answer does not contain a JSON array of items."""


def parse_items(answer: str) -> list[dict[str, Any]]:
    """Read the JSON array in the answer, ignoring any text around it."""
    start, end = answer.find("["), answer.rfind("]")
    if start == -1 or end <= start:
        raise DraftFormatError("no JSON array in the model answer")
    try:
        data = json.loads(answer[start : end + 1])
    except json.JSONDecodeError as exc:
        raise DraftFormatError(f"model answer is not valid JSON: {exc}") from exc
    if not isinstance(data, list):
        raise DraftFormatError("model answer is not a JSON array")
    items = [item for item in data if isinstance(item, dict)]
    return items


@dataclass
class WindowDraft:
    window: int
    items: list[dict[str, Any]]
    answer: str
    receipt: str
    error: str | None


def draft_window(
    complete: Callable[[str], tuple[str, Any]], prompt: str, window: int
) -> WindowDraft:
    """Call the model for one window. A format error is recorded on the draft, not raised."""
    answer, receipt = complete(prompt)
    try:
        items = parse_items(answer)
        return WindowDraft(window, items, answer, _receipt_line(receipt), None)
    except DraftFormatError as exc:
        return WindowDraft(window, [], answer, _receipt_line(receipt), str(exc))


def _receipt_line(receipt: Any) -> str:
    line = getattr(receipt, "line", None)
    return line() if callable(line) else str(receipt)
