"""Which one run a meeting gets, when several videos or a document brief could stand for it.

The late meetings, the window's meetings and the meetings the state says are done are weighed
together, so two passes cannot each pick a different video. A meeting loses only to a video that is
done or that runs in this run: nothing is dropped for a video nobody runs. Of several videos the
one tried least often goes first, so a video that always fails cannot block a good one.

A done meeting counts under its saved title and day and, when a source lists it now, under the
listed ones too: a video can be renamed or its day corrected after it was done.

Two videos are one meeting when the body, the day and the name's core words agree, as in
:func:`find.find_meetings`: a study session and a regular meeting on one day both run. A document
brief stands for its body's whole day, as the documents do there.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from civiccast_brief.weekly.find import ANOTHER_VIDEO, Found, is_channel_upload, meeting_words

#: Who stands for a meeting, best first. A video that is not in this run can lose, never win.
DONE, RUNS, NOT_IN_RUN = range(3)


@dataclass(frozen=True)
class _Row:
    key: str
    body: str
    day: str
    words: str
    is_video: bool
    rank: int
    #: Among videos that can run: how often it was tried, then a portal's before a channel's
    #: upload, then the one the listing itself chose.
    order: tuple[int, bool, bool] = (0, False, False)


def _listed_row(meeting: Found, city: str, rank: int, tried: int) -> _Row:
    return _Row(
        meeting.key,
        meeting.body,
        meeting.day.isoformat(),
        " ".join(meeting_words(meeting.title, city)),
        bool(meeting.video),
        rank,
        (tried, is_channel_upload(meeting), bool(meeting.reason)),
    )


def _saved_row(key: str, entry: Mapping[str, Any], city: str) -> _Row:
    day = str(entry.get("day") or "")
    return _Row(
        key,
        str(entry.get("body") or ""),
        day,
        " ".join(meeting_words(str(entry.get("title") or ""), city)),
        f":{day}:" not in key,  # Found.key names the day only when there is no video
        DONE if entry.get("status") == "done" else NOT_IN_RUN,
    )


def _losers(rows: Sequence[_Row]) -> dict[str, str]:
    """Key -> why it does not run, for each row that another video stands for."""
    rows = [row for row in rows if row.body and row.day]
    winners = sorted(
        (row for row in rows if row.is_video and row.rank != NOT_IN_RUN),
        key=lambda row: (row.rank, row.order),
    )
    of_meeting: dict[tuple[str, str, str], _Row] = {}
    of_day: dict[tuple[str, str], _Row] = {}
    for row in winners:
        of_meeting.setdefault((row.body, row.day, row.words), row)
        of_day.setdefault((row.body, row.day), row)
    lost: dict[str, str] = {}
    for row in rows:
        if row.is_video:
            winner = of_meeting.get((row.body, row.day, row.words))
        else:
            winner = of_day.get((row.body, row.day))
        if winner is None or winner.key == row.key or row.rank == DONE:
            continue
        what = ANOTHER_VIDEO if row.is_video else "a video of this meeting"
        state = "is done" if winner.rank == DONE else "runs"
        video = winner.key.rsplit("/")[-1].removeprefix("youtube:")
        lost[row.key] = f"{what} {state} ({video})"
    return lost


def choose_runs(
    entries: Mapping[str, Mapping[str, Any]],
    unfinished: Callable[[Mapping[str, Any]], bool],
    attempts: Callable[[Mapping[str, Any]], int],
    late: Sequence[Found],
    meetings: Sequence[Found],
    can_run: Callable[[Found], bool],
    city: str,
) -> tuple[list[Found], list[Found], dict[str, str]]:
    """``late`` and ``meetings`` with the reason set on each one another video stands for, and
    key -> reason for the unfinished ``entries`` that lose and are in neither list. A done meeting
    in ``late`` is there only to be weighed, and is taken out.

    A meeting that find_meetings put behind another video of its own listing is weighed again: that
    other video may not be in this run."""

    def alone(meeting: Found) -> Found:
        """The meeting as if no other video stood for it."""
        lost = meeting.reason.startswith(ANOTHER_VIDEO)
        return replace(meeting, reason="") if lost else meeting

    def is_done(key: str) -> bool:
        return entries.get(key, {}).get("status") == "done"

    listed = {
        meeting.key: _listed_row(
            meeting,
            city,
            DONE if is_done(meeting.key) else RUNS,
            attempts(entries.get(meeting.key, {})),
        )
        for meeting in [*late, *meetings]
        if can_run(alone(meeting))
    }
    saved = [
        _saved_row(key, entry, city)
        for key, entry in entries.items()
        if is_done(key) or (key not in listed and unfinished(entry))
    ]
    lost = _losers([*saved, *listed.values()])

    def settled(meeting: Found) -> Found:
        if meeting.key in lost:
            return replace(meeting, reason=lost[meeting.key])
        return alone(meeting) if meeting.key in listed else meeting

    in_lists = {meeting.key for meeting in [*late, *meetings]}
    return (
        [settled(meeting) for meeting in late if not is_done(meeting.key)],
        [settled(meeting) for meeting in meetings],
        {key: reason for key, reason in lost.items() if key not in in_lists},
    )
