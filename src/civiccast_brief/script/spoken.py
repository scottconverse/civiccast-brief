"""Every line of an audio script read against the meeting's own record.

The pattern check (``checker.py``) compares a line's names, numbers and tallies with the claims it
cites. It cannot see "voted down" said of a motion that passed. So a script that passes it is read
by the same second reader, against the same record, as a story's lines (``article/ground.py``).

Every spoken line and chapter title is read, and must be proven. The reader may find that a line
states no fact only when code finds the same: it cites no claim, and every word in it is one of the
few that greet, react or lead to the next point (``_TALK``), or in the intro and the outro a header
fact or where to watch. The lists say what may pass, so a word nobody thought of is read. An intro
of such words that does cite a claim is proven by the header.

A line is read with every line before it in its chapter, a title with the line under it, and the
intro and the outro alone. One of these two that stays unproven gives way to a plain line that code
builds from the header, so it never costs a meeting its script. The findings are saved beside the
script, so a later step of the same run asks only about lines in a new place. A new run keeps only
what was proven.

A script written from a finished story is read against that story alone (``StoryRecord``), and its
findings are kept apart for each text of the story.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime
from functools import cached_property
from pathlib import Path

from civiccast_brief.article import ground
from civiccast_brief.article.meeting_files import meeting_record
from civiccast_brief.article.writer import DocPage, reading_context
from civiccast_brief.meeting.roster import Roster
from civiccast_brief.script.checker import (
    _DROPPABLE,
    LEAD_TITLE,
    CheckReport,
    Issue,
    _number_words,
    chapter_claims,
    check_script,
    cut_lines,
    drop_unsupported,
    header_text,
)
from civiccast_brief.script.numbers import (
    ORDINAL_TENS_WORDS,
    ORDINAL_UNIT_WORDS,
    spoken_to_digits,
)
from civiccast_brief.script.recap import Claim, Recap, named_meeting, seconds_of, video_destination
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

_WORD = re.compile(r"[a-z]+(?:'[a-z]+)?|\d+")
#: The only words of a line that may state nothing. None of them names a person, a thing or an act.
_TALK = frozenset(
    _WORD.findall(
        "a about again ahead all and another anything are as at be before begin big but came can "
        "clear close come continue could detail do else enough everything first follow following "
        "for forward from get give glad go going good great hand happened hear help helpful here "
        "how i i'll i'm if in into is it item just keep last let listening long lot me more move "
        "moving much my need next no not noted now number of okay on or our out over part piece "
        "please point question ready right say see set so sounds stand start still stood sure take "
        "tell thank thanks that the then there thing think this through to too topic turn "
        "understood until up us useful walk was we we'll we're welcome well what which will with "
        "works would yes yet you your you're"
    )
)
#: These turn round what was said, so they are talk only in answer to a question that is talk.
_DENIALS = frozenset({"no", "not", "never"})
#: What the intro and the outro add to those and to the header's own words.
_FRAME = frozenset(
    _WORD.findall(
        "alex am brief channel civiccast cover covering covers discussion episode every find full "
        "head hello held its join leave listen listeners look looking meeting meetings official "
        "pat picture public recording recordings saint session show today video visit watch "
        "website week weekly where yourself youtube"
    )
)

GUIDE = """These lines are not printed. Two hosts, Pat and Alex, speak them on the show CivicCast Brief, and a chapter title is shown on screen. So:
- Numbers, codes and dates are spelled for the ear: "twenty twenty-six" is 2026, "eighty-seven eighty-nine" can be 8789, "R-T-D" is RTD, "forty-two million" is $42 million. Compare the values.
- One line can hold several sentences. Every fact in all of them must be in the record.
- An outcome must be the one the record gives. "Voted down", "denied" or "failed" for something that passed, or "approved" for something only discussed, is wrong.
- A question states what it takes for granted: "Why did the council refuse it?" says the council refused it. A question that takes nothing false for granted ("What about the budget?", "How did staff respond?") is supported when the record deals with that matter; its proof is words about it. A short answer like "Yes." says what the question before it asked.
- A chapter title is a label. It is supported when the record deals with that matter; a title that also says an outcome must have the outcome right.
- "no fact" is a fourth verdict, only for a part marked "talk", when the line states nothing about the meeting: a greeting, thanks, a host's name, the name and date of the meeting being covered, where to watch the recording, a reaction, or a question that only asks for the next point. Its proof is "".
- In any other part "no fact" is not an answer. A greeting, a host's name and where to watch need no proof there, but all else the line says does. A line that says only which meeting this is, on what date, is supported by the words of the meeting header.
- A line about making the show or the script, such as how long or short a line should be, what a claim gives or whether something is complete, is never something to say on air: its verdict is "missing", also when it is a question or the answer to one.
"""

#: Goes after ``GUIDE`` for a script written from a finished story.
STORY_GUIDE = """The record for these lines is one finished news story, shown whole in each row. It is the only source, so wherever these rules say "the record", read that story, and copy the proof from it. The lines are the script made from it: where a rule says "the story", it means the script.
- Whatever that story does not say is "missing", however likely or harmless: an added reason, cause, link, result, feeling or piece of background. "Because", "so" and "that is why" need the story to give that reason.
- An outcome or a stage that differs from the story's is "wrong": approved, rejected, postponed, proposed, discussed and "may" are all different things. So is a word or an act given to another person than the story gives it to.
- A line that says something was not available, not decided or not said is supported only when the story says that.
- A chapter title must name what the story says in the lines under it.
"""
STORY_PAGE = "story"


class StoryRecord(ground.MeetingRecord):
    """A finished story as the only record of the script written from it."""

    @cached_property
    def shared(self) -> str:
        return (
            f"MEETING: {self.header}{ground.weekday(self.date)}\n"
            "THE RECORD: the finished news story in each row, and nothing else\n"
        )

    def holds_what_it_lacks(self, text: str) -> str | None:
        """Never answered by code: which files the desk held is not in the story."""
        return None


def story_record(recap: Recap) -> StoryRecord:
    """The story a script's ``recap`` holds, sentence by sentence, as one page with its headings."""
    text, part, topic = "", "", ""
    for claim in recap.claims:
        paragraph = claim.id.rpartition("-")[0] or claim.id
        if claim.topic != topic:
            text += f"\n\n{claim.topic}"
            topic = claim.topic
        text += (" " if paragraph == part else "\n\n") + claim.text
        part = paragraph
    page = DocPage(STORY_PAGE, "finished story", "", 1, text.strip())
    return StoryRecord(header=header_text(recap), date=recap.meeting_date, pages={STORY_PAGE: page})


def _log(message: str) -> None:
    print(message, file=sys.stderr)


def meeting_numbers(claim_ids: tuple[str, ...]) -> tuple[int, ...]:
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

    def check(
        self, parts: Iterable[tuple[ground.Block, tuple[int, ...]]], *, guide: str = ""
    ) -> list[ground.Line]:
        """What the second reader finds in each part, read against the record of its meetings.
        Every line stays unchecked when that record itself cannot be read."""
        by_meeting: dict[tuple[int, ...], list[ground.Block]] = {}
        for block, meetings in parts:
            by_meeting.setdefault(meetings, []).append(block)
        reader = ground.second_reader(self.recap.body)
        found: list[ground.Line] = []
        for meetings, blocks in by_meeting.items():
            try:
                record = self.of(meetings)
            except (OSError, ValueError, TypeError, IndexError) as exc:
                why = f"the meeting's own record could not be read: {exc}"
                found += [
                    ground.Line(b.where, text, ground.UNCHECKED, "", why, b.context)
                    for b in blocks
                    for text in b.lines
                ]
                continue
            found += ground.check_claims(blocks, record, reader, log=_log, guide=guide)
        return found

    def _meeting(self, number: int) -> ground.MeetingRecord:
        if self.recap.story_words:
            return story_record(self.recap)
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


def source_in(claim: Claim, meetings: tuple[int, ...]) -> str:
    """Where the claim's words were said, in the record its line is read against."""
    if len(meetings) < 2:
        return claim.timestamp
    [number] = meeting_numbers((claim.id,))
    start = meetings.index(number) * MEETING_SECONDS
    return ground.stamp(start + seconds_of(claim.timestamp))


def _words(text: str) -> set[str]:
    """The words and numbers of ``text``, "let's" and "city's" as "let" and "city"."""
    plain = spoken_to_digits(text).lower().replace("\u2019", "'")
    return {word.removesuffix("'s") for word in _WORD.findall(plain)}


def _header_words(recap: Recap) -> set[str]:
    """The header's own words and where its video is. A roundup's "November tenth and twelfth"
    leaves the second day in words, so the days are here in words too."""
    header = f"{header_text(recap)}{ground.weekday(recap.meeting_date)}"
    words = _words(f"{header} {video_destination(recap.video_place)}")
    days = {
        word
        for word, day in {**ORDINAL_UNIT_WORDS, **ORDINAL_TENS_WORDS}.items()
        if words & {str(day), str(day + 20), str(day + 30)}
    }
    return words | days | ({"twenty", "thirty"} if days else set())


_DATE = re.compile(r"\b(\d{1,2}), (\d{4})\b")


def _date_words(match: re.Match[str]) -> str:
    day, year = int(match[1]), int(match[2])
    ordinals = {n: word for word, n in (ORDINAL_UNIT_WORDS | ORDINAL_TENS_WORDS).items()}
    said = ordinals.get(day) or f"{_number_words(day // 10 * 10)}-{ordinals[day % 10]}"
    return f"{said}, {_number_words(year // 100)} {_number_words(year % 100)}"


def plain_frame(recap: Recap) -> tuple[ScriptLine, ScriptLine]:
    """An intro and a sign-off that say only what the header does, and where to watch. A roundup's
    can have seven boards and seven days, so its intro says the city and the first and last day."""
    roundup = recap.video_id == ROUNDUP_ID
    if roundup:
        days = recap.meeting_date.split(" and ")
        days.sort(key=lambda day: datetime.strptime(day.strip(), "%B %d, %Y"))
        when = f"from {days[0]} through {days[-1]}" if len(days) > 1 else f"of {days[0]}"
        covered = f"public meetings for {recap.city}, {when}"
    else:
        covered = f"the {named_meeting(recap)} meeting of {recap.meeting_date}"
    said = _DATE.sub(_date_words, covered)
    where = f"meeting recording{'s' if roundup else ''} on {video_destination(recap.video_place)}"
    return (
        ScriptLine("S1", f"Welcome to CivicCast Brief. I'm Pat. Today we're covering {said}."),
        ScriptLine("S2", f"Alex here. You can find the {where}."),
    )


def _is_talk(recap: Recap, lines: list[ScriptLine], index: int) -> bool:
    """Whether code finds nothing in a spoken line but talk. "Yes." after a question about the
    meeting says what was asked, so it is not, and neither is "No." after a statement."""
    words = _words(lines[index].text)
    if index in (0, len(lines) - 1):
        return words <= (_TALK | _FRAME | _header_words(recap)) - _DENIALS
    asked = lines[index - 1]
    if not asked.is_chapter and _asks(asked):
        return words <= _TALK and _words(asked.text) <= _TALK
    return words <= _TALK - _DENIALS


def _asks(line: ScriptLine) -> bool:
    """Whether the line asks something, also when it goes on: "Did it pass? Let's see."."""
    return "?" in line.text


def _leans_on(lines: list[ScriptLine], index: int) -> tuple[str, ...]:
    """The claims of the line an uncited one belongs to: a question's answer, else the line
    before. They say where in the record to look, and prove nothing."""
    beside = index + 1 if _asks(lines[index]) else index - 1
    return lines[beside].claim_ids if 0 < index < len(lines) - 1 else ()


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
            near = line.claim_ids or _leans_on(lines, index)
            cited = [known[i] for i in near if i in known]
            context = reading_context([] if frame else before, line.text)
            before.append(line.text)
        ids = tuple(claim.id for claim in cited)
        meetings = meeting_numbers(ids) if recap.video_id == ROUNDUP_ID else ()
        may_be_talk = not line.is_chapter and (frame or not line.claim_ids)
        talk = may_be_talk and _is_talk(recap, lines, index)
        block = ground.Block(
            "title" if line.is_chapter else "talk" if talk else "line",
            (line.text,),
            tuple(source_in(claim, meetings) for claim in cited),
            context=context,
            page_ids=(STORY_PAGE,) if recap.story_words else (),
            claim_ids=line.claim_ids,
            search=" ".join(claim.text for claim in cited),
            talk=talk,
        )
        parts.append((block, meetings))
    return parts


class SpokenCheck:
    """The findings for one script's lines, kept beside it."""

    def __init__(self, recap: Recap, records: Records, path: Path):
        if recap.story_words:
            # A finding holds for the text it was made from; an editor may change the story.
            words = "\n".join(claim.text for claim in recap.claims)
            key = hashlib.sha256(words.encode()).hexdigest()[:12]
            path = path.with_stem(f"{path.stem}-{key}")
        self.recap, self.records, self.path = recap, records, path
        self.found = ground.load_check(path)

    def ask_again(self) -> None:
        """Start a new run: forget every finding but the proven ones. The reader can slip."""
        proven = tuple(line for line in self.found.lines if line.verdict == ground.SUPPORTED)
        self.found = replace(self.found, lines=proven)

    def read(self, lines: list[ScriptLine]) -> None:
        """Read every line not yet read where it stands, and save what was found."""
        unread = [
            (block, meetings)
            for block, meetings in _parts(self.recap, lines)
            if not self._settled(block)
        ]
        if unread:
            guide = GUIDE + STORY_GUIDE if self.recap.story_words else GUIDE
            found = self.records.check(unread, guide=guide)
            self.found = ground.with_findings(self.found, found)
            self.found.save(self.path)

    def use_plain(self, lines: list[ScriptLine], places: set[int]) -> list[ScriptLine]:
        """The script with a plain line for an intro or a sign-off among ``places``. The reader is
        not asked about it: code built it from the header."""
        out = list(lines)
        for place, line in zip((0, len(lines) - 1), plain_frame(self.recap), strict=True):
            if place not in places:
                continue
            out[place] = line
            text, header = line.text, header_text(self.recap)
            found = ground.Line("talk", text, ground.SUPPORTED, header, context=text)
            others = tuple(old for old in self.found.lines if old.text != text)
            self.found = replace(self.found, lines=(*others, found))
        return out

    def _finding(self, block: ground.Block) -> ground.Line | None:
        text = block.lines[0]
        if self.recap.story_words and block.where == "title" and text == LEAD_TITLE:
            # The repair's own plain title for the lead news, which code found under it.
            return ground.Line("title", text, ground.SUPPORTED, context=block.context)
        return self.found.find(text, block.context)

    def _settled(self, block: ground.Block) -> bool:
        line = self._finding(block)
        return line is not None and line.verdict != ground.UNCHECKED

    def _findings(self, lines: list[ScriptLine]) -> list[ground.Line | None]:
        """What was found for each line where it stands; None for one that was not read."""
        found = [self._finding(block) for block, _ in _parts(self.recap, lines)]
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
        source = "story" if self.recap.story_words else "record"
        against = "story" if self.recap.story_words else "meeting record"
        out: list[Issue] = []
        for place in sorted(self.unbacked(lines)):
            line = findings[place]
            if line is not None:
                said = f' The {source} says: "{line.proof}".' if line.proof else ""
                message = f"{line.verdict} against the {against}: {line.problem}.{said}"
                full = f"{message} The line says: {line.text}"
                out.append(Issue(place + 1, "error", "ungrounded", full))
        if None in findings:
            place = findings.index(None)
            block, _ = _parts(self.recap, lines)[place]
            asked = self.found.find(block.lines[0], block.context)
            why = asked.problem if asked else "it has not been read yet"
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
    one, so this ends. The intro and the outro are never cut: a plain one takes their place.

    Stops as it is when a line stays unread, when the pattern check fails, and past ``CUT_READS``.
    Returns (kept lines, dropped lines)."""
    dropped: list[ScriptLine] = []
    most = len(check.found.lines) + (CUT_READS + 1) * len(lines)
    retitle = True
    while passes(lines):
        check.read(lines)
        bad = check.unbacked(lines)
        if not bad or check.unread(lines) or len(check.found.lines) > most:
            break
        frame = bad & {0, len(lines) - 1}
        dropped += [lines[place] for place in sorted(frame)]
        lines = check.use_plain(lines, frame)
        lines, gone = cut_lines(recap, lines, bad - frame, roster, retitle=retitle)
        dropped += gone
        retitle = False
    return lines, dropped


def judge(
    check: SpokenCheck, recap: Recap, lines: list[ScriptLine], roster: Roster | None = None
) -> CheckReport:
    """The pattern check, then, on a script that passes it, each line against the record."""
    report = check_script(recap, lines, roster=roster)
    if report.passed:
        check.read(report.lines)
        report.issues += check.issues(report.lines)
    return report


def unchecked(report: CheckReport) -> bool:
    """Whether a line could not be read, which another script would not change."""
    return any(issue.code == UNCHECKED for issue in report.errors)


def cut_to_the_record(
    check: SpokenCheck, recap: Recap, lines: list[ScriptLine], roster: Roster | None = None
) -> tuple[list[ScriptLine], list[ScriptLine]]:
    """Cut what fails the pattern check, then what the record does not back. Returns (kept lines,
    dropped lines)."""

    def passes(script: list[ScriptLine]) -> bool:
        return check_script(recap, script, roster=roster).passed

    issues = check_script(recap, lines, roster=roster).errors
    # A first or last line that is no intro or sign-off at all is the story's, and is kept.
    neither = {i.line - 1 for i in issues if i.code in ("intro", "outro")}
    frame = {i.line - 1 for i in issues if i.code in _DROPPABLE} & {0, len(lines) - 1} - neither
    kept, dropped = drop_unsupported(recap, check.use_plain(lines, frame), roster)
    kept, unbacked = cut_unbacked(recap, kept, check, passes, roster)
    return kept, [lines[place] for place in sorted(frame)] + dropped + unbacked
