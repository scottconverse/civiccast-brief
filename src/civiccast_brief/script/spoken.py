"""Every line of an audio script read against the meeting's own record.

The pattern check (``checker.py``) compares a line's names, numbers and tallies with the claims it
cites. It cannot see "voted down" said of a motion that passed. So a script that passes it is read
by the same second reader, against the same record, as a story's lines (``article/ground.py``).

Every spoken line and chapter title is read. A line may be found to state no fact only when the
pattern check lets it stand without a claim: a short reaction or question that cites none, and the
intro and the outro. A line that cites a claim says it states a fact, so it must be proven.

A line is read with every line before it in its chapter, a title with the line under it, and the
intro and the outro alone. The
findings are saved beside the script, so a later step asks only about lines in a new place.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path

from civiccast_brief.article import ground
from civiccast_brief.article.meeting_files import meeting_record
from civiccast_brief.article.writer import reading_context
from civiccast_brief.meeting.roster import Roster
from civiccast_brief.script.checker import (
    Issue,
    chapter_claims,
    cut_lines,
    header_text,
)
from civiccast_brief.script.recap import Claim, Recap, seconds_of
from civiccast_brief.script.writer import ROUNDUP_ID, ScriptLine

CHECK_NAME = "script-check.json"
#: Beside a roundup's recap: its meetings' recap files, in the order of the claims' "m1-", "m2-".
MEETINGS_NAME = "roundup-meetings.json"
UNCHECKED = "unchecked"
#: A cut script is read again until nothing more fails. One that takes more than this many times its
#: own lines fails as it is.
CUT_READS = 6
#: Several meetings' captions in one record: each meeting's times start this much later.
MEETING_SECONDS = 10 * 3600

GUIDE = """These lines are not printed. Two hosts, Pat and Alex, speak them on the show CivicCast Brief, and a chapter title is shown on screen. So:
- Numbers, codes and dates are spelled for the ear: "twenty twenty-six" is 2026, "eighty-seven eighty-nine" can be 8789, "R-T-D" is RTD, "forty-two million" is $42 million. Compare the values.
- One line can hold several sentences. Every fact in all of them must be in the record.
- An outcome must be the one the record gives. "Voted down", "denied" or "failed" for something that passed, or "approved" for something only discussed, is wrong.
- A question states what it takes for granted: "Why did the council refuse it?" says the council refused it. A short answer like "Yes." says what the question before it asked.
- A chapter title is a label. It is supported when the record deals with that matter; a title that also says an outcome must have the outcome right.
- "no fact" is a fourth verdict, for a line that states nothing about the meeting: a greeting, thanks, a host's name, the name and date of the meeting being covered, where to watch the recording, a reaction, or a question that only asks for the next point. Its proof is "".
- A line about making the show or the script, such as how long or short a line should be, what a claim gives or whether something is complete, is never something to say on air: its verdict is "missing", also when it is a question or the answer to one.
"""


def _log(message: str) -> None:
    print(message, file=sys.stderr)


def _meeting_numbers(claim_ids: tuple[str, ...]) -> tuple[int, ...]:
    """The roundup meetings the claims are from: "m2-c01" is the second one's."""
    return tuple(sorted({int(i.split("-", 1)[0][1:]) for i in claim_ids}))


class Records:
    """The record each line of one script is judged against."""

    def __init__(self, recap_path: Path, recap: Recap, city: Path | None, roster: Path | None):
        self.path, self.recap, self.city, self.roster = recap_path, recap, city, roster
        self.roundup = recap.video_id == ROUNDUP_ID
        self._loaded: dict[int, ground.MeetingRecord] = {}

    def of(self, meetings: tuple[int, ...]) -> ground.MeetingRecord:
        """The meeting's record; for a roundup's line, that of the meetings it speaks of. A line
        that cites none has only the header: nothing in it can be proven by some other meeting."""
        if not self.roundup:
            return self._meeting(0)
        if not meetings:
            header = header_text(self.recap)
            return ground.MeetingRecord(header=header, date=self.recap.meeting_date)
        records = [self._meeting(number) for number in meetings]
        return records[0] if len(records) == 1 else _together(records)

    def _meeting(self, number: int) -> ground.MeetingRecord:
        if number not in self._loaded:
            path = self._paths()[number - 1] if self.roundup else self.path
            # The roster a roundup is given would be one body's, so each meeting finds its own.
            roster = None if self.roundup else self.roster
            self._loaded[number] = meeting_record(path, self.city, roster)
        return self._loaded[number]

    def _paths(self) -> list[Path]:
        listed = self.path.with_name(MEETINGS_NAME).read_text(encoding="utf-8")
        return [Path(path) for path in json.loads(listed)]


def _together(records: list[ground.MeetingRecord]) -> ground.MeetingRecord:
    """Several meetings' records as one, for a line that speaks of them all. The header says where
    each one's captions start."""
    captions: list[tuple[float, str]] = []
    pages = {}
    headers = []
    for place, record in enumerate(records):
        start = place * MEETING_SECONDS
        captions += [(start + at, text) for at, text in record.captions]
        pages |= {f"m{place}-{page_id}": page for page_id, page in record.pages.items()}
        headers.append(f"{record.header} (its captions start at {ground.stamp(start)})")
    return ground.MeetingRecord(
        header="; ".join(headers),
        names="\n".join(dict.fromkeys(record.names for record in records if record.names)),
        votes="\n".join(record.votes for record in records if record.votes),
        captions=tuple(captions),
        pages=pages,
    )


def _source(claim: Claim, meetings: tuple[int, ...]) -> str:
    """Where the claim's words were said, in the record its line is read against."""
    if len(meetings) < 2:
        return claim.timestamp
    [number] = _meeting_numbers((claim.id,))
    start = meetings.index(number) * MEETING_SECONDS
    return ground.stamp(start + seconds_of(claim.timestamp))


def _parts(recap: Recap, lines: list[ScriptLine]) -> list[tuple[ground.Block, tuple[int, ...]]]:
    """Each line as the reader is asked about it, with the roundup meetings it speaks of."""
    known = {claim.id: claim for claim in recap.claims}
    parts = []
    before: list[str] = []
    for index, line in enumerate(lines):
        frame = index in (0, len(lines) - 1)
        if line.is_chapter:
            before = []
            cited = chapter_claims(recap, lines, index)
            under = lines[index + 1].text if index + 1 < len(lines) else ""
            context = f"{line.text}\n\n{under}"
        else:
            cited = [known[i] for i in line.claim_ids if i in known]
            context = reading_context([] if frame else before, line.text)
            before.append(line.text)
        ids = tuple(claim.id for claim in cited)
        meetings = _meeting_numbers(ids) if recap.video_id == ROUNDUP_ID else ()
        block = ground.Block(
            "title" if line.is_chapter else "line",
            (line.text,),
            tuple(_source(claim, meetings) for claim in cited),
            context=context,
            claim_ids=ids,
            search=" ".join(claim.text for claim in cited),
            talk=not line.is_chapter and (frame or not line.claim_ids),
        )
        parts.append((block, meetings))
    return parts


class SpokenCheck:
    """The findings for one script's lines, kept beside it."""

    def __init__(self, recap: Recap, records: Records, path: Path):
        self.recap, self.records, self.path = recap, records, path
        self.found = ground.load_check(path)
        #: Why no line could be read at all, when the record itself cannot be.
        self.problem = ""

    def read(self, lines: list[ScriptLine]) -> None:
        """Read every line not yet read where it stands, and save what was found."""
        unread: dict[tuple[int, ...], list[ground.Block]] = {}
        for block, meetings in _parts(self.recap, lines):
            if not self.found.settled(block.lines[0], block.context):
                unread.setdefault(meetings, []).append(block)
        reader = ground.second_reader(self.recap.body)
        for meetings, blocks in unread.items():
            try:
                record = self.records.of(meetings)
            except (OSError, ValueError, TypeError, IndexError) as exc:
                self.problem = f"the meeting's own record could not be read: {exc}"
                return
            found = ground.check_claims(blocks, record, reader, log=_log, guide=GUIDE)
            self.found = ground.with_findings(self.found, found)
        if unread:
            self.found.save(self.path)

    def _findings(self, lines: list[ScriptLine]) -> list[ground.Line | None]:
        """What was found for each line where it stands; None for one that was not read."""
        found = [self.found.find(b.lines[0], b.context) for b, _ in _parts(self.recap, lines)]
        return [None if f is None or f.verdict == ground.UNCHECKED else f for f in found]

    def unread(self, lines: list[ScriptLine]) -> bool:
        return None in self._findings(lines)

    def unbacked(self, lines: list[ScriptLine]) -> set[int]:
        """The places (from 0) of the lines the record is not known to back."""
        return {
            place
            for place, line in enumerate(self._findings(lines))
            if line is None or line.verdict not in (ground.SUPPORTED, ground.NO_FACT)
        }

    def issues(self, lines: list[ScriptLine]) -> list[Issue]:
        """One error for each line the record does not back, and one for all that stay unread."""
        findings = self._findings(lines)
        out: list[Issue] = []
        for place in sorted(self.unbacked(lines)):
            line = findings[place]
            if line is not None:
                said = f' The record says: "{line.proof}".' if line.proof else ""
                message = f"{line.verdict} against the meeting record: {line.problem}.{said}"
                full = f"{message} The line says: {line.text}"
                out.append(Issue(place + 1, "error", "ungrounded", full))
        if None in findings:
            place = findings.index(None)
            block, _ = _parts(self.recap, lines)[place]
            asked = self.found.find(block.lines[0], block.context)
            why = self.problem or (asked.problem if asked else "it has not been read yet")
            message = (
                "the script could not be checked against the meeting record; this does not mean "
                f"it is wrong. {why}"
            )
            out.insert(0, Issue(place + 1, "error", UNCHECKED, message))
        return out


def cut_unbacked(
    recap: Recap,
    lines: list[ScriptLine],
    check: SpokenCheck,
    passes: Callable[[list[ScriptLine]], bool],
    roster: Roster | None = None,
) -> tuple[list[ScriptLine], list[ScriptLine]]:
    """Cut the lines the record does not back until none is left, reading the rest in its new
    place each time. A title is given another name in the first round only, and is cut in a later
    one, so this ends.

    Stops as it is when a line stays unread, when the pattern check fails, past ``CUT_READS``, and
    when only the intro or the outro is left to blame: they are never cut, so the script fails.
    Returns (kept lines, dropped lines)."""
    dropped: list[ScriptLine] = []
    most = len(check.found.lines) + (CUT_READS + 1) * len(lines)
    retitle = True
    while passes(lines):
        check.read(lines)
        bad = {place for place in check.unbacked(lines) if 0 < place < len(lines) - 1}
        if not bad or check.unread(lines) or len(check.found.lines) > most:
            break
        lines, gone = cut_lines(recap, lines, bad, roster, retitle=retitle)
        dropped += gone
        retitle = False
    return lines, dropped
