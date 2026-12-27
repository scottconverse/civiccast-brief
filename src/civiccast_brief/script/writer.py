"""Recap to two-host script.

The writer sees only the recap's claims. The model returns one JSON object per line, each with
the claim ids the line relies on. ``render_txt`` strips those ids for the spoken script; the
JSON keeps them so the checker can map each line to its claims.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from civiccast_brief.meeting.roster import Roster
from civiccast_brief.script.recap import Recap, named_meeting, video_destination

#: A sentence older saved scripts carry as line 2. It is no longer written, spoken or shown;
#: it is dropped on load so an old script still checks, renders and plays.
_OLD_DISCLAIMER = (
    "This episode is AI-generated from the public meeting video; check the official record."
)
SPEAKERS = {"S1": "Pat", "S2": "Alex"}
CHAPTER = "CHAPTER"
_VALID_SPEAKERS = frozenset({"S1", "S2", CHAPTER})


@dataclass(frozen=True)
class ScriptLine:
    speaker: str
    text: str
    claim_ids: tuple[str, ...] = ()

    @property
    def is_chapter(self) -> bool:
        return self.speaker == CHAPTER


class ScriptFormatError(ValueError):
    """The model answer is not a script in the agreed line format."""


def is_old_disclaimer(text: str) -> bool:
    """Whether a line is the retired on-air disclaimer. Every path that checks, shows or
    speaks a saved script drops it, so it no longer reaches a page or an episode."""
    return text.strip() == _OLD_DISCLAIMER


def strip_old_disclaimer(lines: list[ScriptLine]) -> list[ScriptLine]:
    """Drop the old on-air disclaimer line from a saved script. It is no longer written, so a
    saved script that carries it must still check and play without it."""
    return [line for line in lines if not is_old_disclaimer(line.text)]


#: Spoken words asked for, and for the second ask after an answer hit the output cap.
LENGTH = "850 to 1000"
SHORT_LENGTH = "600 to 750"

#: The output format and the rules for the ear, the same for a recap's script and a story's.
_FORMAT = """OUTPUT: one JSON object per line and nothing else. No prose, no code fence, no blank lines. Three kinds of line:
{"speaker": "S1", "text": "...", "claim_ids": ["c03"]}
{"speaker": "S2", "text": "...", "claim_ids": ["c04", "c05"]}
{"speaker": "CHAPTER", "text": "Chapter title", "claim_ids": ["c06"]}
claim_ids lists every claim the line relies on."""
_EAR = """WRITE FOR THE EAR. Spell numbers, codes and addresses the way a radio host would say them, in words. Examples of the form (use one only when a claim has that fact): "Ordinance twenty twenty-six dash sixty-nine", "two hundred thousand dollars", "eighty-five thirteen Main Street", "March first, twenty twenty-seven", "six to one", "about seven hundred spaces".
No digits anywhere in the spoken text (S1 and S2 lines). Say an initialism letter by letter with hyphens, such as R-T-D or H-O-A. Short sentences."""

PROMPT_HEAD = (
    """You write the script for a two-host audio episode about one city council meeting. A text-to-speech voice reads the script aloud, so the words must sound right when spoken.

Hosts: Pat (speaker S1) opens and leads. Alex (speaker S2) adds context and closes. They trade the points. Keep every line under 45 words.

FACTS: use only the claims listed at the end. Every fact, number, name, vote, date and outcome in the script must come from a claim. Add no facts, causes, reasons, background or outside context. Do not quote the claims.

"""
    + _FORMAT
    + """ Use an empty list only for a short reaction ("Right.") or a question that states no fact.

STRUCTURE, in this order:
1. Pat (S1): an intro that names CivicCast Brief, the governing body as named in the meeting header below, and the meeting date. It needs no claim id; cite one only if the intro uses a fact from it.
2. The meeting's items in the order of the claims. A CHAPTER line starts each agenda item (an ordinance, resolution, hearing, appeal, public comment, or council reports) and is titled with that item's plain name in 45 characters or fewer, such as "Art in Public Places mural", "Setback appeal" or "Ordinance 2026-75 hearing". A chapter title is shown on screen and never spoken: start it with a capital letter and write its numbers in digits. Do not start a chapter for a single remark; put the remark under the item it belongs to. For each item: what it is, the main points made, then the vote count and outcome. Cover public comment.
3. Last line: Alex (S2) closes and points listeners to the meeting recording on {video_destination}. This line states no other fact and needs no claim id.

"""
    + _EAR
    + """ Natural conversation: an occasional light reaction ("Right.", "That's a big number.") and a question one host asks the other. Alternate the speakers. No jokes about people.

SOUND LIKE TWO PEOPLE TALKING, NOT A LIST:
- Never repeat a sentence, and never say the same fact twice. Skip a claim that adds nothing new (a second "the vote carried" for the same item).
- Combine related claims about one item into one or two flowing lines, citing all of their ids.
- Do not start more than two lines in a row the same way. When a claim says "a speaker" or "an unidentified speaker", say "one speaker" or "another speaker", and never invent who they are (no roles, names or titles the claim lacks).
- Tie each vote to its item: "On the mural, the vote was unanimous", not a bare "A vote carried."

LENGTH: {length} spoken words in total.
"""
)

STORY_HEAD = (
    """You turn one finished news story about a public meeting into the script of a short two-host audio episode. A text-to-speech voice reads the script aloud, so the words must sound right when spoken.

Hosts: Pat (speaker S1) opens and leads. Alex (speaker S2) shares the telling and closes. Together they tell ONE story to a neighbor who was not there. Keep every line under 45 words.

FACTS: the story at the end is the only source. It is given sentence by sentence, each with an id: "p03-2" is the second sentence of the third paragraph. A line cites every sentence it takes a fact or a name from. Every fact, number, name, vote, date and outcome in the script must come from the sentences the line cites, and stay with the person or thing it belongs to. Add no facts, causes, reasons, background, opinion or outside context. Say who spoke the way the story does. An opinion, a forecast or a complaint names its speaker in the same line. Keep "may", "proposed" and "is listed as": never turn a plan into something done.

"""
    + re.sub(r'"c(\d\d)"', r'"p\1-1"', _FORMAT)
    + """

STRUCTURE, in this order:
1. Pat (S1): one short intro, in this form: "Welcome to CivicCast Brief. I'm Pat. Today we're covering the (governing body as named in the meeting header below) meeting of (date)." No claim id and no other fact.
2. The news. A CHAPTER line named for this main news comes straight after the intro. The first line under it says what happened, and the next lines say why it matters as the story states it.
3. The rest of that news: how it works, who wants what and who disagrees, and what happens next, in the story's own order of importance.
4. Then the story's other subjects, at most {chapters}, in its order, each told in a few connected lines: what it is, then why it matters or who disagrees. Take first the ones that touch people who live there: a decision, money, a rule, a service, a dispute, what residents came to say, a date to act on. Leave the other subjects out, and also a bare list of dates, procedure, a roll call, an address, a page number, and how the captions or the packet record something.
5. Last line: Alex (S2) points listeners to the meeting recording on {video_destination}. This line states no other fact and needs no claim id.
CHAPTER lines: one for the main news, before its first line, and one where the story turns to each of those other subjects. A title is a plain name of its subject, never "Other business", in 45 characters or fewer, starting with a capital letter, with numbers in digits. It is shown on screen and never spoken.

"""
    + _EAR
    + """

TELL IT, DO NOT LIST IT:
- Do not read the story out part by part. Put the facts that belong together in one line, in your own plain words, and leave the small ones out.
- Each line follows from the one before. Say the link when the story backs it ("Not everyone wanted to wait.", "That matters for equal access.", "Before then, staff will"). One host starts a point and the other carries it on with the next fact. Change speaker with every line.
- Never read out a row of remarks ("one speaker said", "another said"). Say what the disagreement or the question was, then who stood where. When one person makes several points in a row, name them once and put the points together in one line. Vary how you name the speaker, and where: "The superintendent wants", "In that board member's view", "She warned" only if the story says she. Do not end line after line with "the superintendent said". But every line that gives someone's word or opinion says whose it is.
- A listener cannot look back. Name the thing each time a new line needs it; never "those things", "the item" or "a speaker" when the listener cannot tell what or who is meant. Say a person's full name and role at first mention, if the story gives them.
- Say each fact once.

NO FILLER:
- Every line between the intro and the last line states news from the story and cites it. The only exceptions, with an empty claim_ids list: a short question about the news that the very next line answers ("What will it cost?"), at most one for every three lines of news, and at most {reactions} reactions of a few words in the whole script. A script with none of either is fine.
- The hosts never talk about themselves, to each other about each other, or about the script, the show, chapters, pacing, pauses, lines, notes or being ready. No "I", no "let's", no "you asked", no thanks, no agreement ("So am I", "I hear you").

LENGTH: {length}. When the story is told, stop. A short story makes a short episode; never add a line to make it longer.
"""
)


#: A story's script: the chapters asked for, and the uncited reactions the check allows.
MAX_CHAPTERS = 4
MAX_REACTIONS = 2


def story_length(words: int, share: float = 0.85) -> str:
    """The length to ask for: a little under the story's own, and never over it."""
    most = max(10, round(words * share, -1))
    return f"as many spoken words as the story needs, up to about {most:.0f} and never over {words}"


ROUNDUP_ID = "roundup"
ROUNDUP_NOTE = """THIS IS A WEEKLY ROUNDUP of several meetings, not one meeting. Each claim's text starts with the date of its meeting in brackets. The intro names the meeting dates from the header. Start a CHAPTER for each meeting, titled with its date, such as "October 20 meeting", then cover that meeting's main items in the order of its claims. Pick the items with votes and outcomes first; you do not need every claim. The last line points listeners to the meeting recordings on {video_destination}."""


#: A redraft from the desk: the editor's note and the script it is about.
EDITOR_NOTE = (
    "The editor read the script below and asks for this change: {note}\n"
    "Make that change. Every rule above still holds: use only the claims given here, and "
    "output the whole script again in the same format.\n"
    "The script:\n{draft}"
)


def build_prompt(
    recap: Recap,
    feedback: str = "",
    editor: tuple[str, str] | None = None,
    length: str = "",
) -> str:
    story = recap.story_words > 0
    head = STORY_HEAD if story else PROMPT_HEAD
    length = length or (story_length(recap.story_words) if story else LENGTH)
    claims = [{"id": c.id, "topic": c.topic, "text": c.text} for c in recap.claims]
    destination = video_destination(recap.video_place)
    parts = [
        head.replace("{video_destination}", destination)
        .replace("{length}", length)
        .replace("{chapters}", str(MAX_CHAPTERS))
        .replace("{reactions}", str(MAX_REACTIONS)),
        f"Meeting (from the recap header): {named_meeting(recap)}, {recap.meeting_date}.",
    ]
    if recap.video_id == ROUNDUP_ID:
        parts.insert(1, ROUNDUP_NOTE.replace("{video_destination}", destination))
    if editor is not None:
        parts.append(EDITOR_NOTE.format(note=editor[0].strip(), draft=editor[1].strip()))
    if feedback.strip():
        parts.append(
            "A previous draft failed the no-new-claims check. Fix every problem below and output "
            "the whole script again in the same format:\n" + feedback.strip()
        )
    label = "The story, sentence by sentence" if story else "Claims"
    parts.append(
        f"{label} (the only facts you may use):\n"
        + json.dumps(claims, indent=1, ensure_ascii=False)
    )
    return "\n\n".join(parts) + "\n"


def parse_script(answer: str) -> list[ScriptLine]:
    """Read the JSON-lines answer. Fences and blank lines are ignored; anything else must be
    one JSON object per line."""
    lines: list[ScriptLine] = []
    bad: list[str] = []
    for raw in answer.splitlines():
        text = raw.strip()
        if not text or text.startswith("```"):
            continue
        text = text.rstrip(",")
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            bad.append(text[:120])
            continue
        if not isinstance(obj, dict):
            bad.append(text[:120])
            continue
        lines.append(_line_from_dict(obj, bad, text))
    if bad:
        raise ScriptFormatError(f"{len(bad)} line(s) are not script JSON, e.g. {bad[0]!r}")
    if not lines:
        raise ScriptFormatError("the model answer holds no script lines")
    return strip_old_disclaimer(lines)


def _line_from_dict(obj: dict[str, Any], bad: list[str], raw: str) -> ScriptLine:
    speaker = str(obj.get("speaker", ""))
    text = str(obj.get("text", "")).strip()
    claim_ids = obj.get("claim_ids", [])
    if speaker not in _VALID_SPEAKERS or not text or not isinstance(claim_ids, list):
        bad.append(raw[:120])
        return ScriptLine(speaker=speaker, text=text, claim_ids=())
    return ScriptLine(speaker=speaker, text=text, claim_ids=tuple(str(c) for c in claim_ids))


#: Speech and vote verbs a bare first name may be directly followed by at the start of a
#: sentence: "Rob said", "Rob voted". A sentence opener that only looks like a first name
#: ("Will the board act?") is left alone.
_SPEECH_OR_VOTE_VERBS = frozenset(
    {
        "said",
        "says",
        "asked",
        "asks",
        "told",
        "tells",
        "spoke",
        "speaks",
        "added",
        "noted",
        "moved",
        "seconded",
        "explained",
        "argued",
        "urged",
        "presented",
        "reported",
        "answered",
        "replied",
        "responded",
        "agreed",
        "voted",
        "votes",
        "voting",
        "testified",
        "thanked",
        "commented",
        "questioned",
        "recalled",
        "warned",
        "wrote",
        "called",
    }
)
_SENTENCE_START_RE = re.compile(r"(^|[.!?:][\"'”’)]?\s*)$")
_WORD_AFTER_RE = re.compile(r"\s+(\S+)")
_WORD_EDGES = "\"'“”’.,;:!?"


def _at_sentence_start(text: str, start: int) -> bool:
    return bool(_SENTENCE_START_RE.search(text[:start]))


def _first_name_replacement(text: str, match: re.Match[str], member: Any) -> str:
    """The full record name for a bare first name, or the name as printed.

    A first name followed by another capitalised word ("Rob Smith") is a different person's
    name, not this member's: it stays. At the start of a sentence, only a possessive ("Rob's
    proposal") or a speech or vote verb directly after it ("Rob said") expands; any other
    capitalised sentence opener ("Will the board act?") stays. Lower-case words never change.
    """
    end = match.end()
    if text[end : end + 2] in {"'s", "’s"}:
        return member.name
    after = _WORD_AFTER_RE.match(text, end)
    if after is not None:
        word = after.group(1).strip(_WORD_EDGES)
        if word[:1].isupper():
            return match.group(0)
        if _at_sentence_start(text, match.start()) and word.lower() not in _SPEECH_OR_VOTE_VERBS:
            return match.group(0)
    elif _at_sentence_start(text, match.start()):
        return match.group(0)
    return member.name


def expand_first_names(lines: list[ScriptLine], roster: Roster | None) -> list[ScriptLine]:
    """A roster member's bare first name prints as the full record name.

    The claims may carry only a first name ("the item came from Rob", "Rob's proposal"); the
    roster holds the record's full name, so the script says "Rob Kaplan". A first name two
    members share is ambiguous and left alone, as is a host's own name.
    """
    if roster is None:
        return lines
    hosts = {name.casefold() for name in SPEAKERS.values()}
    by_first: dict[str, list[Any]] = {}
    for member in roster.members:
        first = member.first.strip()
        if first and first.casefold() not in hosts:
            by_first.setdefault(first, []).append(member)
    unique = {first: members[0] for first, members in by_first.items() if len(members) == 1}
    if not unique:
        return lines
    expanded: list[ScriptLine] = []
    for line in lines:
        text = line.text
        for first, member in unique.items():
            pattern = re.compile(rf"\b{re.escape(first)}\b")
            text = pattern.sub(
                lambda match, member=member, text=text: _first_name_replacement(
                    text, match, member
                ),
                text,
            )
        expanded.append(replace_line(line, text))
    return expanded


def replace_line(line: ScriptLine, text: str) -> ScriptLine:
    return ScriptLine(line.speaker, text, line.claim_ids)


def write_script(
    recap: Recap,
    complete: Callable[[str], str],
    *,
    feedback: str = "",
    editor: tuple[str, str] | None = None,
    roster: Roster | None = None,
    length: str = "",
) -> list[ScriptLine]:
    """Ask the model for the script and parse it. ``complete`` takes the prompt and returns
    the model's answer text. ``editor`` is (the editor's note, the script it is about). With a
    ``roster``, a member's bare first name is printed as the record's full name.
    ``length`` is the spoken words to ask for: by default :data:`LENGTH`, or what the finished
    story gives (:func:`story_length`)."""
    prompt = build_prompt(recap, feedback, editor, length)
    return expand_first_names(parse_script(complete(prompt)), roster)


def render_txt(lines: list[ScriptLine]) -> str:
    """The spoken script: ``[S1] text``, ``[S2] text`` and ``[CHAPTER Title]`` lines."""
    out = []
    for line in lines:
        if line.is_chapter:
            out.append(f"[CHAPTER {line.text}]")
        else:
            out.append(f"[{line.speaker}] {line.text}")
    return "\n".join(out) + "\n"


_TXT_CHAPTER = re.compile(r"\[CHAPTER\s+(.+?)\]")
_TXT_LINE = re.compile(r"\[(S1|S2)\]\s*(.+)")


def parse_txt(text: str) -> list[ScriptLine]:
    """The lines of a spoken script (:func:`render_txt`'s format), as the desk keeps it.

    The desk keeps only the words, so the lines carry no claim ids."""
    lines: list[ScriptLine] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if chapter := _TXT_CHAPTER.fullmatch(line):
            lines.append(ScriptLine(CHAPTER, chapter[1].strip()))
        elif spoken := _TXT_LINE.fullmatch(line):
            lines.append(ScriptLine(spoken[1], spoken[2].strip()))
        else:
            raise ScriptFormatError(f"not a script line: {line[:120]!r}")
    if not lines:
        raise ScriptFormatError("the script has no lines")
    return strip_old_disclaimer(lines)


def script_to_dict(lines: list[ScriptLine]) -> list[dict[str, Any]]:
    return [
        {"speaker": line.speaker, "text": line.text, "claim_ids": list(line.claim_ids)}
        for line in lines
    ]


def script_from_dict(data: list[dict[str, Any]]) -> list[ScriptLine]:
    if not isinstance(data, list):
        raise ScriptFormatError("script JSON must be a list of lines")
    bad: list[str] = []
    lines = [_line_from_dict(item, bad, json.dumps(item)) for item in data]
    if bad:
        raise ScriptFormatError(f"script JSON has a bad line: {bad[0]}")
    return strip_old_disclaimer(lines)


def save_script(lines: list[ScriptLine], txt_path: Path, json_path: Path) -> None:
    Path(txt_path).write_text(render_txt(lines), encoding="utf-8")
    Path(json_path).write_text(
        json.dumps(script_to_dict(lines), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def load_script(json_path: Path) -> list[ScriptLine]:
    return script_from_dict(json.loads(Path(json_path).read_text(encoding="utf-8")))
