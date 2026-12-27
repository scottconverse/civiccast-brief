"""No-new-claims check: a script may only state facts its cited claims state.

Deterministic rules (these decide pass or fail):
- every line that states a fact cites at least one claim id, and every cited id exists;
- every number in a line (after spoken numbers become digits) appears in a cited claim;
- every capitalised name in a line appears in a cited claim (or is a host name or show name),
  matched across case, a possessive and a plural; a cited topic can also supply a place,
  project or program label that is not a person;
- a vote count, in a line or a chapter title, is in the order a cited claim gives it. Only a
  clear vote count is judged;
- a chapter title is a heading and needs no claim id of its own: its names and numbers must be
  in the claims its chapter cites, and its ordinary words are not checked;
- spoken text holds no digits;
- uncited lines are allowed only when they are reactions, or questions that state no fact;
- a script of one finished story (``Recap.story_words``) holds no filler (:func:`_padding`);
- the intro names the show and city; the outro is Alex's last line and points to the city's
  video place (YouTube channel by default). The intro and outro may also use the recap header
  (city, body, date) and need no claim id.

The optional model check asks the writer model, once per line, whether the cited claims support
the line. Its disagreements are reported as warnings; they do not change pass or fail.
"""

from __future__ import annotations

import json
import re
from calendar import month_name
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import cache
from importlib import resources
from itertools import takewhile

from civiccast_brief.article.names import (
    ROLE_WORDS,
    People,
    Person,
    is_plural_civic_title,
    spans,
)
from civiccast_brief.meeting.roster import Roster
from civiccast_brief.script.numbers import (
    NUMBER_WORDS,
    codes_as_printed,
    number_atoms,
    spoken_to_digits,
)
from civiccast_brief.script.recap import (
    DEFAULT_VIDEO_PLACE,
    DISTRICT_VIDEO_PLACE,
    DISTRICT_YOUTUBE_PLACE,
    MIXED_VIDEO_PLACE,
    Claim,
    Recap,
    named_place,
    video_destination,
)
from civiccast_brief.script.writer import (
    CHAPTER,
    MAX_REACTIONS,
    ROUNDUP_ID,
    SPEAKERS,
    ScriptLine,
    strip_old_disclaimer,
)

MAX_LINE_WORDS = 45
#: The longest chapter title the script writer is asked for.
MAX_TITLE_CHARS = 45
#: "O'Brien" and "D'Angelo" are one name each. The end of a spelled-out plural ("A-T-Bs") is none.
_NAME_RE = re.compile(r"\b(?!(?<=[A-Z]-)[A-Z]s\b)[A-Z](?:'[A-Z])?[A-Za-z]+(?:'[A-Za-z]+)?\b")
_WORD_RE = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?")
_DIGIT_RE = re.compile(r"\d")
_SPOKEN_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:'[A-Za-z0-9]+)?")


@cache
def _english_words() -> tuple[frozenset[str], frozenset[str]]:
    """The generated ordinary-word and proper-name stems from SCOWL/Hunspell en_US."""
    text = (
        resources.files("civiccast_brief.script")
        .joinpath("data", "english_words.txt")
        .read_text(encoding="utf-8")
    )
    lines = text.splitlines()
    proper_at = lines.index("PROPER")
    return frozenset(lines[1:proper_at]), frozenset(lines[proper_at + 1 :])


# Names the show itself uses. Everything else must come from a cited claim. The old host
# names stay allowed so a saved script that still says them passes the check.
SHOW_NAMES = frozenset({"civiccast", "brief", "pat", "alex", "maya", "theo", "youtube", "ai"})

# Sentence openers that are ordinary words (articles, pronouns, reactions, imperatives), not names.
_COMMON_OPENERS = frozenset(
    {
        "a",
        # The indefinite article before a vowel: "An elected auditor ..." opens a sentence
        # with a capital, not a name (Boulder, Dec 2026).
        "an",
        "about",
        "across",
        "after",
        "against",
        "ah",
        "again",
        "all",
        "welcome",
        "each",
        "another",
        "also",
        "although",
        "and",
        "any",
        "are",
        "as",
        "at",
        "back",
        "because",
        "before",
        "both",
        "but",
        "can",
        "check",
        "city",
        "consider",
        "could",
        "council",
        "did",
        "do",
        "does",
        "don't",
        "done",
        "during",
        "even",
        "every",
        "far",
        "find",
        "finally",
        "first",
        "follow",
        "for",
        "from",
        "get",
        "go",
        "good",
        "great",
        "had",
        "has",
        "have",
        "he",
        "he's",
        "hear",
        "her",
        "here",
        "here's",
        "his",
        "how",
        "i",
        "i'd",
        "i'll",
        "i'm",
        "i've",
        "if",
        "imagine",
        "in",
        "is",
        "it",
        "it's",
        "its",
        "join",
        "just",
        "keep",
        "know",
        "last",
        "later",
        "let",
        "let's",
        "like",
        "listen",
        "look",
        "looking",
        "meanwhile",
        "more",
        "most",
        "much",
        "my",
        "neither",
        "next",
        "no",
        "none",
        "not",
        "note",
        "now",
        "of",
        "oh",
        "ok",
        "okay",
        "on",
        "one",
        "only",
        "or",
        "other",
        "others",
        # Plural nouns a summary line opens with (Boulder, Nov 2026: "Ideas included legal
        # advice"); at a sentence start they are capitalised, not names.
        "ideas",
        # Ordinary words a spoken line opens with (Lafayette, Dec 2026: "Lots", "Moving",
        # "Staff", "Item", "He'd", "Everyone"); at a sentence start they are capitalised, not
        # names. Chapter headings that begin with one are skipped whole (see _check_line).
        "lots",
        "moving",
        "staff",
        "item",
        "items",
        "he'd",
        "she'd",
        "they'd",
        "everyone",
        "everybody",
        "someone",
        "somebody",
        "nobody",
        "anyone",
        "options",
        "suggestions",
        "concerns",
        "questions",
        "members",
        "speakers",
        "residents",
        "several",
        "many",
        "few",
        "our",
        "over",
        "please",
        "read",
        "remember",
        "right",
        "same",
        "second",
        "see",
        "she",
        "she's",
        "should",
        "so",
        "some",
        "sure",
        "take",
        "tell",
        "than",
        "thank",
        "thanks",
        "that",
        "that's",
        "the",
        "their",
        "them",
        "then",
        "there",
        "there's",
        "these",
        "they",
        "they'll",
        "they're",
        "they've",
        "this",
        "those",
        "though",
        "three",
        "to",
        "today",
        "tonight",
        "too",
        "tune",
        "two",
        "under",
        "until",
        "up",
        "very",
        "visit",
        "was",
        "we",
        "we'll",
        "we're",
        "we've",
        "well",
        "were",
        "what",
        "what's",
        "who's",
        "where's",
        "how's",
        "when",
        "where",
        "which",
        "while",
        "who",
        "why",
        "will",
        "with",
        "within",
        "would",
        "yeah",
        "yes",
        "you",
        "you'll",
        "you're",
        "you've",
        "your",
        "watch",
    }
)

# Words that make a short line a factual claim rather than a reaction.
_FACT_WORDS = frozenset(
    {
        "vote",
        "voted",
        "votes",
        "approve",
        "approved",
        "approves",
        "reject",
        "rejected",
        "passed",
        "passes",
        "failed",
        "fails",
        "motion",
        "ordinance",
        "resolution",
        "council",
        "board",
        "member",
        "members",
        "mayor",
        "city",
        "dollar",
        "dollars",
        "percent",
        "million",
        "thousand",
        "hundred",
        "staff",
        "applicant",
        "resident",
        "residents",
        "speaker",
        "speakers",
        "comment",
        "public",
        "hearing",
        "plan",
        "said",
        "says",
        "unanimous",
        "unanimously",
        "tax",
        "taxes",
        "election",
        "annexation",
        "acres",
        "units",
        "meeting",
        "record",
        "video",
        "carried",
        "carries",
        "approval",
        "opposed",
        "support",
        "opposition",
        "study",
        "traffic",
        "variance",
        "appeal",
        "garage",
        "museum",
        "visitors",
    }
)


#: Fact words an open question may use and still state nothing: "And what did the next speaker
#: ask for?", "How did staff respond?".
_OPEN_QUESTION_WORDS = frozenset(
    {
        *("speaker", "speakers", "staff", "applicant", "resident", "residents", "public"),
        *("comment", "hearing", "city", "council", "board", "member", "members", "meeting"),
        *("motion", "vote", "voted", "votes", "study", "record", "video", "said", "says"),
        *("ordinance", "resolution", "plan", "appeal", "variance", "annexation"),
    }
)
#: The same for a question that puts forward what it asks: "Did that motion pass?".
_LEADING_QUESTION_WORDS = frozenset({"motion", "vote", "votes"})
#: How such a question opens. "Why did the council quit?" states that the council quit.
_LEADING_QUESTION_RE = re.compile(
    r"^(?:(?:and|but|so|then|okay|right|pat|alex),?\s+)*(?:why|when|did|do|does|is|are|was|were"
    r"|has|have|had|will|would|can|could|should|isn't|wasn't|weren't|didn't|doesn't|hasn't)\b",
    re.IGNORECASE,
)
MAX_QUESTION_WORDS = 12


@dataclass(frozen=True)
class Issue:
    line: int
    severity: str
    code: str
    message: str


@dataclass(frozen=True)
class ModelVerdict:
    line: int
    states_fact: bool | None
    supported: bool | None
    problem: str


@dataclass
class CheckReport:
    lines: list[ScriptLine]
    issues: list[Issue] = field(default_factory=list)
    model_verdicts: list[ModelVerdict] | None = None

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def passed(self) -> bool:
        return not self.errors

    @property
    def speech_lines(self) -> int:
        return sum(1 for line in self.lines if not line.is_chapter)

    @property
    def chapter_lines(self) -> int:
        return sum(1 for line in self.lines if line.is_chapter)

    @property
    def spoken_words(self) -> int:
        return sum(
            len(_SPOKEN_WORD_RE.findall(line.text)) for line in self.lines if not line.is_chapter
        )

    def render(self) -> str:
        warnings = len(self.issues) - len(self.errors)
        out = [
            f"CHECK RESULT: {'PASS' if self.passed else 'FAIL'}",
            (
                f"Script: {len(self.lines)} lines ({self.speech_lines} speech, "
                f"{self.chapter_lines} chapter), {self.spoken_words} spoken words"
            ),
            f"Deterministic: {len(self.errors)} error(s), {warnings} warning(s)",
        ]
        if self.model_verdicts is None:
            out.append("Model check: not run")
        else:
            disagreements = [v for v in self.model_verdicts if _model_disagrees(v)]
            out.append(
                f"Model check: {len(self.model_verdicts)} line(s) checked, "
                f"{len(disagreements)} disagreement(s) with the deterministic check"
            )
        out.append("")
        if not self.issues and not self.model_verdicts:
            out.append("No issues.")
        for issue in sorted(self.issues, key=lambda i: (i.line, i.severity)):
            out.append(
                f"  line {issue.line} [{_label(self.lines, issue.line)}] "
                f"{issue.severity.upper()} {issue.code}: {issue.message}"
            )
        for verdict in self.model_verdicts or []:
            if _model_disagrees(verdict):
                out.append(
                    f"  line {verdict.line} [{_label(self.lines, verdict.line)}] "
                    f"MODEL states_fact={verdict.states_fact} supported={verdict.supported}: "
                    f"{verdict.problem or '(no reason given)'}"
                )
        return "\n".join(out) + "\n"


def _label(lines: list[ScriptLine], number: int) -> str:
    if not 1 <= number <= len(lines):
        return "?"
    line = lines[number - 1]
    text = line.text if len(line.text) <= 70 else line.text[:67] + "..."
    return f"{line.speaker}: {text}"


_POSSESSIVE_RE = re.compile(r"'s$")
_CLOCK_RE = re.compile(r"\b(\d{1,2}):(\d{2})\b")


_ONE_RE = re.compile(r"\bone\b", re.IGNORECASE)


def _clock_atoms(text: str) -> set[str]:
    """A claim's "8:59 p.m." spoken as "eight fifty-nine p.m." reads as 859."""
    return {f"{int(h)}{m}" for h, m in _CLOCK_RE.findall(text)}


def _spoken_one(text: str) -> set[str]:
    """A claim's "phase one of the project" reads as no number (an idiom before "of"), but
    the line's "phase one, with" reads as 1. The word is in the claim, so 1 is allowed."""
    return {"1"} if _ONE_RE.search(text) else set()


def _normalise(text: str) -> str:
    return text.replace("St.", "Saint").replace("\u2019", "'")


_ROLE_WORDS_LOWER = frozenset(word.lower() for word in ROLE_WORDS)


def _is_ordinary_opener(word: str) -> bool:
    """Whether a sentence-opening word is ordinary English and not also a proper name."""
    # Only sentence case ("Still") is a capital the sentence start explains; an all-caps
    # acronym ("TABOR", "SNAP") names a law or program and stays checked.
    if not word[1:].islower():
        return False
    base = word.lower().split("-", 1)[0].removesuffix("'s")
    # An office title ("Mayor", "Trustee") gives someone an office the claim must print.
    if base in _ROLE_WORDS_LOWER:
        return False
    ordinary, proper = _english_words()
    return base in ordinary and base not in proper


def _starts_capitalised_phrase(text: str, matches: list[re.Match[str]], index: int) -> bool:
    """Whether the next capitalised word follows this one with only a space between."""
    if index + 1 >= len(matches):
        return False
    gap = text[matches[index].end() : matches[index + 1].start()]
    return gap == " "


def _proper_nouns(text: str, *, skip_plural_titles: bool = False) -> list[str]:
    """The capitalised words a text treats as names.

    ``skip_plural_titles`` drops a plural civic title ("Council Members", "Trustees") at any
    position: a plural title describes a group and gives no one a specific office, so the claim
    need not print it. A singular title ("Mayor", "Member") names an office and is checked,
    except when the lexicon rule below treats it as an ordinary sentence opener.
    """
    cleaned = _normalise(text)
    names = []
    matches = list(_NAME_RE.finditer(cleaned))
    for index, match in enumerate(matches):
        before = cleaned[: match.start()].rstrip()
        opener = not before or before[-1] in ".!?:"
        word = match.group(0)
        if word.lower() in NUMBER_WORDS:
            continue  # a number word is checked as a number, not a name
        if skip_plural_titles and (
            is_plural_civic_title(word)
            # "Council Members" is one plural title, so its modifier goes with it.
            or _followed_by_plural_title(cleaned, matches, index)
        ):
            continue
        if opener and word.lower() in _COMMON_OPENERS:
            continue
        # An ordinary word is title case at a sentence start unless it is also a proper name.
        # A capitalised word right after it makes a phrase ("Mayor Rob Kaplan", "Public Works"):
        # that phrase is a title or a name, so it stays checked.
        if (
            opener
            and _is_ordinary_opener(word)
            and not _starts_capitalised_phrase(cleaned, matches, index)
        ):
            continue
        names.append(word)
    return names


#: The only words that may join a plural title into one phrase: "Council Members",
#: "Board Members". Any other word before a plural title is a name and is checked.
_PLURAL_TITLE_MODIFIERS = frozenset({"council", "board"})


def _followed_by_plural_title(text: str, matches: list[re.Match[str]], index: int) -> bool:
    """Whether this word is a plural title's modifier ("Council", "Board") with a plural civic
    title after it, with only space between.

    Only those two words may be skipped. An invented or wrong word before a plural title
    ("Quorbex Trustees") is a name and is still checked.
    """
    if matches[index].group(0).lower() not in _PLURAL_TITLE_MODIFIERS:
        return False
    if index + 1 >= len(matches):
        return False
    next_match = matches[index + 1]
    if text[matches[index].end() : next_match.start()].strip():
        return False
    return is_plural_civic_title(next_match.group(0))


def _claim_words(texts: list[str]) -> set[str]:
    words: set[str] = set()
    for text in texts:
        words.update(_WORD_RE.findall(_normalise(text).lower()))
    return words


def _question_states_fact(text: str) -> bool:
    """Whether a question carries a fact that needs a claim: "Did the mayor really steal the
    $2 million?". A name (not a host's) or a number always does. A fact word does, except the
    plain ones in a short question that only asks for the next point."""
    if number_atoms(text) - _spoken_one(text):
        return True
    if any(name.lower() not in SHOW_NAMES for name in _proper_nouns(text)):
        return True
    words = _WORD_RE.findall(text.lower())
    facts = {word for word in words if word in _FACT_WORDS}
    if not facts:
        return False
    leading = _LEADING_QUESTION_RE.match(text)
    plain = _LEADING_QUESTION_WORDS if leading else _OPEN_QUESTION_WORDS
    return len(words) > MAX_QUESTION_WORDS or not facts <= plain


def _is_reaction(text: str) -> bool:
    """A short line with no number, name or fact word: "Right.", "That's a big number."."""
    text = text.strip()
    if text.endswith("?"):
        *before, question = _SENTENCE_SPLIT_RE.split(text)
        return not _question_states_fact(question) and all(map(_is_reaction, before))
    words = _WORD_RE.findall(text.lower())
    if len(words) > 8 or not words:
        return False
    if number_atoms(text) or _proper_nouns(text):
        return False
    return not any(word in _FACT_WORDS for word in words)


def header_text(recap: Recap) -> str:
    """The recap header: city, body and date. They come from the roster and the video title,
    not from the model, so the intro and outro may say them without citing a claim.

    A roundup's header dates one meeting per entry; the number of meetings is therefore the
    header's own count, so the intro may say "covers four meetings" (Longmont, Dec 3 2026)."""
    text = f"{named_place(recap)} meeting, {recap.meeting_date}"
    if recap.video_id == ROUNDUP_ID:
        count = len([part for part in recap.meeting_date.split(" and ") if part.strip()])
        if count > 1:
            text += f", {count} meetings"
    return text


def states_a_fact(lines: Sequence[ScriptLine]) -> bool:
    """Whether the script tells anything about the meeting. Boulder, Nov 15 2026: a recap with no
    facts gave a 24-second intro and sign-off, and it published by itself."""
    return any(line.claim_ids for line in lines if not line.is_chapter)


def misnamed_bodies(recap: Recap) -> list[str]:
    """A carried board named with the site's city: "Louisville Board of Education" for a
    roundup whose label says "Boulder Valley Board of Education". Empty when every body is
    the site's own (or a body's label is missing, which is reported elsewhere)."""
    if not recap.body_label:
        return []
    label = recap.body_label.casefold()
    out = []
    for body in recap.body.split(" and "):
        for wrong in (f"{recap.city} {body}", f"{body} of {recap.city}"):
            if wrong.casefold() not in label:
                out.append(wrong)
    return out


#: A claim that names one person's vote: "Schuchard voted yes.", "Council Member Adams voted no."
#: A name must be capitalised; a lowercase "council voted yes" names nobody. The side words
#: stay case-insensitive.
_INDIVIDUAL_VOTE_RE = re.compile(
    r"(?<![\w'’-])(?P<name>[A-Z][A-Za-z'’-]*(?:\s+[A-Z][A-Za-z'’-]*)*)\s+"
    r"(?:voted|votes|voting)\s+(?P<side>(?i:yes|no|aye|nay))\b"
)
#: A body is not a person: "The Council voted yes", "Commission voted no" name no voter.
#: "Council Member Adams voted no" still counts, because its last word is a surname.
_BODY_WORDS = frozenset(
    {
        "aldermen",
        "board",
        "city",
        "commission",
        "commissioner",
        "commissioners",
        "committee",
        "council",
        "county",
        "district",
        "mayor",
        "member",
        "members",
        "staff",
        "supervisors",
        "town",
        "trustees",
        "village",
    }
)
#: A pair of numbers that can be a vote count once spoken numbers are digits: "5 to 3", "6-1",
#: "5-2-1" with abstentions. A range, a clock time, money or a rate is not one.
_TALLY_RE = re.compile(
    r"(?<!from )(?<!between )(?<![\d.,:$-])(?P<first>\d{1,3})(?:\s+to\s+|-)(?P<second>\d{1,3})"
    r"(?:-\d{1,2})?(?![\d:-]|[.,]\d|\s*(?:%|percent\b|mph\b|dollars?\b|[ap]\.?m\b))",
    re.IGNORECASE,
)
_YES_SIDE_RE = re.compile(r"\b(?:yes|aye)\b|\bin favor\b|\bsupport(?:ed|ing)?\b", re.IGNORECASE)
_NO_SIDE_RE = re.compile(r"\b(?:no|nay)\b|\bagainst\b|\bopposed\b", re.IGNORECASE)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def _tally(match: re.Match[str]) -> tuple[int, int]:
    return int(match.group("first")), int(match.group("second"))


def _tallies_in(text: str) -> list[tuple[int, int]]:
    """Every pair in a text that can be a vote count, in its own order."""
    return [_tally(match) for match in _TALLY_RE.finditer(spoken_to_digits(text))]


#: A claim is read for a tally only when it also states a vote: a rate that rose "from 3 to 5
#: percent" is a number range, not a vote count.
_VOTE_CLAIM_RE = re.compile(r"\b(?:vote|votes|voted|voting|roll[\s-]?call|motion)\b", re.IGNORECASE)
#: Only a sentence that says a vote can be partial: "Adams and Kaplan raised no objection" is
#: a statement of no opposition, not a list of no voters.
_SENTENCE_VOTE_RE = re.compile(r"\b(?:vote|votes|voted|voting)\b", re.IGNORECASE)


def _vote_tallies(texts: list[str]) -> list[tuple[int, int]]:
    """The distinct (yes, no) tallies the cited vote claims state. A failed vote reverses the
    order. More than one tally means the tallies cannot be tied to one vote."""
    tallies: list[tuple[int, int]] = []
    for text in texts:
        if not _VOTE_CLAIM_RE.search(text):
            continue
        for first, second in _tallies_in(text):
            if re.search(
                r"\b(?:failed|fails|rejected|rejects|lost|loses|denied)\b", text, re.IGNORECASE
            ):
                tally = (second, first)
            else:
                tally = (first, second)
            if tally not in tallies:
                tallies.append(tally)
    return tallies


#: A vote lost. Its count may be said from either side: "failed 2 to 5", "rejected five to two".
_LOST_RE = re.compile(
    r"\b(?:fail\w*|reject\w*|lost|loses|den(?:y|ied|ies|ying)|against|defeat\w*)\b", re.IGNORECASE
)
_VOTE_SENTENCE_RE = re.compile(
    r"\b(?:vot(?:e[sd]?|ing)|motion|pass(?:ed|es)|carrie[sd]|approved|adopted|rejected|denied"
    r"|failed)\b",
    re.IGNORECASE,
)


#: What stands right before a count that is surely a vote: "passed 5 to 2", "by a vote of 5-2".
_COUNT_BEFORE_RE = re.compile(
    r"\b(?:vot(?:e[sd]?|ing)|pass(?:ed|es)|carrie[sd]|approved|adopted|failed|rejected|denied)\b,?"
    r"\s+(?:(?:by|on|with|in|an?|the|vote|count|tally|of|was|is|unanimously),?\s+)*$",
    re.IGNORECASE,
)
#: What stands right after one. A noun there ("approved 10 to 12 spaces") makes it a range.
_COUNT_AFTER_RE = re.compile(
    r"\s*(?:$|[.,;:!?)]|(?:vote|to|on|in favor|against|with|and|but)\b)", re.IGNORECASE
)


def _wrong_tallies(text: str, cited_texts: list[str]) -> list[str]:
    """Why a line's vote count is not the claims' own, or []. The number check sees a set, so
    "two to five" passes it for a claim's "5 to 2"; the order says who won.

    Only a clear case is an error: the claims' own vote count the other way round, or a sure vote
    count the claims do not give. Both of its numbers printed elsewhere in the claims ("5 voted
    yes and 2 voted no") may be the same count in other words, so that passes."""
    votes: dict[tuple[int, int], bool] = {}  # count -> whether a claim gives it for a lost vote
    elsewhere: set[str] = set()
    for claim in cited_texts:
        for sentence in _SENTENCE_SPLIT_RE.split(claim):
            digits = spoken_to_digits(sentence)
            if _VOTE_SENTENCE_RE.search(sentence):
                for pair in _tallies_in(sentence):
                    votes[pair] = votes.get(pair, False) or bool(_LOST_RE.search(sentence))
                digits = _TALLY_RE.sub(" ", digits)
            elsewhere |= number_atoms(digits)
    out: list[str] = []
    for sentence in _SENTENCE_SPLIT_RE.split(text):
        if not votes or not _VOTE_SENTENCE_RE.search(sentence):
            continue
        digits = spoken_to_digits(sentence)
        for match in _TALLY_RE.finditer(digits):
            pair = _tally(match)
            if pair in votes or {str(number) for number in pair} <= elsewhere:
                continue
            reverse = pair[::-1]
            if reverse in votes:
                wrong = not (votes[reverse] or _LOST_RE.search(sentence))
            else:
                wrong = bool(
                    _COUNT_BEFORE_RE.search(digits[: match.start()])
                    and _COUNT_AFTER_RE.match(digits[match.end() :])
                )
            if wrong:
                out.append(
                    f"the count {pair[0]} to {pair[1]} is not the count in the cited claim(s)"
                )
    return out


def _named_voters(texts: list[str]) -> dict[str, set[str]]:
    """The surnames a cited vote claim names voting yes or no."""
    voters: dict[str, set[str]] = {"yes": set(), "no": set()}
    for text in texts:
        if not _VOTE_CLAIM_RE.search(text):
            continue
        for match in _INDIVIDUAL_VOTE_RE.finditer(text):
            surname = match.group("name").split()[-1]
            if _POSSESSIVE_RE.sub("", surname.lower()) in _BODY_WORDS:
                continue  # "The Council voted yes" names a body, not a voter
            side = "yes" if match.group("side").lower() in {"yes", "aye"} else "no"
            voters[side].add(surname)
    return voters


def _partial_details(text: str, cited_texts: list[str]) -> list[tuple[str, str, int]]:
    """(sentence, side, target) for each sentence that names only some voters on one side.

    Returns nothing unless the cited vote claims support a single reading: one or no tally, and
    named voters that fit inside that tally. Two different tallies mean the claims hold more
    than one vote, so no sentence can be judged against them.
    """
    voters = _named_voters(cited_texts)
    if not voters["yes"] and not voters["no"]:
        return []
    tallies = _vote_tallies(cited_texts)
    if len(tallies) > 1:
        return []
    tally = tallies[0] if tallies else None
    if tally is not None and (len(voters["yes"]) > tally[0] or len(voters["no"]) > tally[1]):
        # The claims name more voters than the tally allows: they are not one vote.
        return []
    targets = {
        "yes": tally[0] if tally else len(voters["yes"]),
        "no": tally[1] if tally else len(voters["no"]),
    }
    out: list[tuple[str, str, int]] = []
    for sentence in _SENTENCE_SPLIT_RE.split(text):
        if not _SENTENCE_VOTE_RE.search(sentence):
            continue
        yes_here = _YES_SIDE_RE.search(sentence) is not None
        no_here = _NO_SIDE_RE.search(sentence) is not None
        if yes_here == no_here:
            # No side, or both: the names cannot be assigned to a side.
            continue
        side = "yes" if yes_here else "no"
        named = {
            surname
            for surname in voters[side]
            if re.search(rf"(?<!\w){re.escape(surname)}(?!\w)", sentence)
        }
        if not named or len(named) >= targets[side]:
            continue
        out.append((sentence, side, targets[side]))
    return out


def _partial_vote(text: str, cited_texts: list[str]) -> list[str]:
    """Why a line names only some voters on a side of a vote, or [].

    The writer may name every voter on a side or give only the count. A line that names some
    of them, beside a tally or beside cited claims that name more, is misleading: Boulder,
    Nov 12 2026 printed "Schuchard, Speer, Benjamin and Mayor Brockett were among the yes
    votes. Adams and Kaplan voted no." when the 5 to 3 vote also had Marquis yes and Winer no.
    """
    voters = _named_voters(cited_texts)
    out: list[str] = []
    for sentence, side, target in _partial_details(text, cited_texts):
        named = sum(
            1
            for surname in voters[side]
            if re.search(rf"(?<!\w){re.escape(surname)}(?!\w)", sentence)
        )
        out.append(
            f"names {named} of the {target} {side} voters; "
            "name every voter on that side or give only the count"
        )
    return out


_NUMBER_UNITS = (
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
)
_NUMBER_TENS = (
    "",
    "",
    "twenty",
    "thirty",
    "forty",
    "fifty",
    "sixty",
    "seventy",
    "eighty",
    "ninety",
)


def _number_words(value: int) -> str:
    if 0 <= value < 20:
        return _NUMBER_UNITS[value]
    if value < 100:
        tens, ones = divmod(value, 10)
        return f"{_NUMBER_TENS[tens]}-{_NUMBER_UNITS[ones]}" if ones else _NUMBER_TENS[tens]
    return str(value)


def _count_sentence(tally: tuple[int, int] | None) -> str:
    """A count-only sentence a partial-vote line can stand in, never a name.

    The count comes from the cited claims' tally, so it adds no fact. Without a tally (or with
    one too large to spell), the sentence says only that a vote was recorded.
    """
    if tally is not None and tally[0] < 100 and tally[1] < 100:
        return f"The vote was {_number_words(tally[0])} to {_number_words(tally[1])}."
    return "The vote was recorded."


def repair_partial_votes(
    recap: Recap, lines: list[ScriptLine], roster: Roster | None = None
) -> list[ScriptLine]:
    """Reduce each sentence that names only some voters to its count, never inventing a name.

    A partial-vote error must not cost a meeting its script. This is safe to run with no model:
    it only takes names out of the offending sentence and replaces them with the cited claims'
    own tally, so the result states no fact the claims lack.
    """
    report = check_script(recap, lines, roster=roster)
    bad = {issue.line for issue in report.errors if issue.code == "partial_vote"}
    if not bad:
        return list(lines)
    known = {claim.id: claim for claim in recap.claims}
    out: list[ScriptLine] = []
    for number, line in enumerate(lines, 1):
        if number not in bad or line.is_chapter:
            out.append(line)
            continue
        cited = [known[cid].text for cid in line.claim_ids if cid in known]
        details = _partial_details(line.text, cited)
        if not details:
            out.append(line)
            continue
        tallies = _vote_tallies(cited)
        tally = tallies[0] if len(tallies) == 1 else None
        partial = {sentence for sentence, _side, _target in details}
        replacement = _count_sentence(tally)
        sentences: list[str] = []
        for sentence in _SENTENCE_SPLIT_RE.split(line.text):
            if sentence in partial:
                if not sentences or sentences[-1] != replacement:
                    sentences.append(replacement)
            else:
                sentences.append(sentence)
        out.append(ScriptLine(line.speaker, " ".join(sentences), line.claim_ids))
    return out


def _roster_name_words(roster: Roster | None, cited_texts: list[str]) -> set[str]:
    """The full name of a roster member whose unique first name a cited claim prints.

    The writer expands a bare first name ("Rob") to the record's full name ("Rob Kaplan"). The
    surname is not in the claim, but it is the record's own spelling for that one member, so it
    is allowed there and nowhere else.
    """
    if roster is None:
        return set()
    cited = _claim_words(cited_texts)
    counts: dict[str, int] = {}
    for member in roster.members:
        first = member.first.strip().lower()
        if first and " " not in first:
            counts[first] = counts.get(first, 0) + 1
    out: set[str] = set()
    for member in roster.members:
        first = member.first.strip().lower()
        if first and counts.get(first) == 1 and first in cited:
            out.update(_WORD_RE.findall(member.name.lower()))
    return out


_LOOSE_TOKEN_RE = re.compile(r"[a-z0-9]+(?:'[a-z0-9]+)?")


@cache
def _loose_forms(word: str) -> frozenset[str]:
    """A word and what it is a plural of, without a possessive: "ordinances" and "ordinance".

    "es" goes only where English adds it ("businesses"), so "Jones" is not a form of "Jon"."""
    word = word.lower().replace("’", "'").removesuffix("'s")
    forms = {word}
    if len(word) > 3 and word.endswith("ies"):
        forms.add(word[:-3] + "y")
    if len(word) > 3 and word.endswith(("ses", "xes", "zes", "ches", "shes", "oes")):
        forms.add(word[:-2])
    if len(word) > 1 and word.endswith("s") and not word.endswith("ss"):
        forms.add(word[:-1])
    return frozenset(forms)


def _loose_phrase_in(phrase: str, texts: list[str]) -> bool:
    """Whether ``phrase`` appears in any of ``texts`` as whole words, ignoring case, a
    possessive and a plural ("Business" in the claim's "businesses", "Boulder's" in "Boulder")."""
    needle = [_loose_forms(word) for word in _LOOSE_TOKEN_RE.findall(phrase.lower())]
    if not needle:
        return False
    for text in texts:
        hay = [_loose_forms(word) for word in _LOOSE_TOKEN_RE.findall(text.lower())]
        for start in range(len(hay) - len(needle) + 1):
            if all(map(frozenset.__and__, needle, hay[start : start + len(needle)])):
                return True
    return False


_MONTHS = tuple(name.lower() for name in month_name)
#: The captions print a spoken "3/15/27" as one number: "continued to a date certain of 31527".
_RUN_TOGETHER_DATE_RE = re.compile(r"\bdate(?: certain)?(?: of)? (\d{5,6})\b", re.IGNORECASE)


def _run_together_dates(text: str) -> set[str]:
    """The month, day and year of each such date, when it can be read in one way only."""
    out: set[str] = set()
    for digits in _RUN_TOGETHER_DATE_RE.findall(text):
        month_day, year = digits[:-2], "20" + digits[-2:]
        splits = [(int(month_day[:n]), int(month_day[n:])) for n in (1, 2)]
        dates = [(m, d) for m, d in splits if 1 <= m <= 12 and 1 <= d <= 31]
        if len(dates) == 1:
            ((month, day),) = dates
            out |= {_MONTHS[month], str(day), year}
    return out


#: What stands before a place, and not before a person who says or does something.
_PLACE_BEFORE_RE = re.compile(r"\b(?:at|in|near|along)\s+$", re.IGNORECASE)
_THE_BEFORE_RE = re.compile(r"\bthe\s+$", re.IGNORECASE)


def _is_compound(word: str) -> bool:
    """Whether a word is two ordinary words in one ("Bikeway"), and no name the word list has."""
    word = word.lower()
    ordinary, proper = _english_words()
    return word not in proper and any(
        word[:cut] in ordinary and word[cut:] in ordinary for cut in range(3, len(word) - 2)
    )


def _is_topic_word(text: str, word: re.Match[str], topics: list[str], people: People) -> bool:
    """Whether a capitalised word is one a cited topic uses for a thing or a place.

    Lyons, Dec 7 2026: the topics "Seward preapplication" (a street) and "Neighbor concerns on
    Bikeway" hold words their claims do not. A topic can name a person too, so the word counts
    only where the topic prints it in lower case, or where the line uses it as a place ("At
    Seward,") or a thing ("the Bikeway design"). "Seward said", "at Seward's request", "the
    Seward family" and a roster member's name stay checked."""
    name = word.group(0)
    if people.match(name) is not None:
        return False
    ordinary_words = [" ".join(re.findall(r"\b[a-z][a-z'-]*", topic)) for topic in topics]
    if name.lower() not in _english_words()[1] and _loose_phrase_in(name, ordinary_words):
        return True
    if name.endswith("'s") or re.match(r"\s+(?:[A-Z]|family\b)", text[word.end() :]):
        return False
    before = text[: word.start()]
    used_as_thing = _THE_BEFORE_RE.search(before) and _is_compound(name)
    return bool(
        (_PLACE_BEFORE_RE.search(before) or used_as_thing) and _loose_phrase_in(name, topics)
    )


def _name_check_text(text: str, cited_texts: list[str], topics: list[str], people: People) -> str:
    """Blank the names a line is entitled to, so only ungrounded ones are checked.

    Three kinds are removed:
    - a place, project or program label a cited topic supplies ("Green Business Breakfast"),
      which is not a record person: its own words may not print in the claim text;
    - a single word a cited topic uses for a thing or a place (see :func:`_is_topic_word`);
    - any capitalised word already in a cited claim text in a different case, possessive or
      plural form ("Business" for "businesses", "Boulder's" for "Boulder").
    A person's name is never removed here unless the claim text itself carries it: the name
    check still fails for anyone the cited claims and roster do not name.
    """
    # Mask only occurrences of the complete topic label. Its surname-like tokens must not
    # authorise a person elsewhere in the same line ("Marshall Fire Memorial Project ... Jon
    # Marshall").
    for span in reversed(spans(text)):
        name = span.name
        if not name.strip() or span.role:
            continue
        if not _loose_phrase_in(name, topics):
            continue
        multiword = len(_LOOSE_TOKEN_RE.findall(name)) >= 2
        if people.not_a_person(name) or (multiword and people.match(name) is None):
            text = text[: span.start] + " " * (span.end - span.start) + text[span.end :]

    def _mask_cited(match: re.Match[str]) -> str:
        word = match.group(0)
        known = _loose_phrase_in(word, cited_texts) or _is_topic_word(text, match, topics, people)
        return " " * len(word) if known else word

    return _NAME_RE.sub(_mask_cited, text)


def _check_line(
    number: int,
    line: ScriptLine,
    recap: Recap,
    issues: list[Issue],
    *,
    frame: bool = False,
    roster: Roster | None = None,
    people: People,
) -> None:
    """Check one line. ``frame`` marks the intro and the outro: they may use the recap header
    and need no claim id."""
    if line.speaker not in SPEAKERS and not line.is_chapter:
        issues.append(Issue(number, "error", "speaker", f"unknown speaker {line.speaker!r}"))
        return
    if not line.text.strip():
        issues.append(Issue(number, "error", "empty", "line has no text"))
        return
    for wrong in misnamed_bodies(recap):
        if re.search(rf"(?<!\w){re.escape(wrong)}(?!\w)", line.text, re.IGNORECASE):
            issues.append(
                Issue(
                    number,
                    "error",
                    "body_place",
                    f"{wrong!r} is not a board: {recap.body_label!r}",
                )
            )
    # A chapter title is shown on screen and never spoken, so it may use digits.
    if not line.is_chapter and _DIGIT_RE.search(line.text):
        issues.append(
            Issue(number, "error", "digits", "digits in spoken text; spell the number in words")
        )
    if line.is_chapter:
        # A heading, not a spoken claim: check_script checks it against its whole chapter.
        return
    known = {c.id: c for c in recap.claims}
    unknown = [cid for cid in line.claim_ids if cid not in known]
    for cid in unknown:
        issues.append(Issue(number, "error", "unknown_claim", f"cites unknown claim {cid}"))
    cited = [known[cid] for cid in line.claim_ids if cid in known]
    if not cited and not frame:
        if not _is_reaction(line.text):
            issues.append(Issue(number, "error", "uncited", "states a fact but cites no claim id"))
        return
    cited_texts = [c.text for c in cited] + ([header_text(recap)] if frame else [])
    topics = [c.topic for c in cited]
    number_text = codes_as_printed(line.text, [*cited_texts, *topics])
    allowed_numbers = set()
    for text in cited_texts:
        allowed_numbers |= number_atoms(text)
    # A claim's own topic is part of the claim: "2027 policy statement" is the claim's label
    # even when its text says only "the annual policy statement" (Boulder, Dec 3 2026).
    for claim in cited:
        allowed_numbers |= number_atoms(claim.topic)
    for text in cited_texts:
        allowed_numbers |= _clock_atoms(text) | _spoken_one(text) | _run_together_dates(text)
    for missing in sorted(number_atoms(number_text) - allowed_numbers):
        issues.append(
            Issue(number, "error", "number", f"number {missing} is not in the cited claim(s)")
        )
    allowed_words = (
        _claim_words(cited_texts)
        | set().union(*map(_run_together_dates, cited_texts))
        | SHOW_NAMES
        | _roster_name_words(roster, cited_texts)
        | set(_WORD_RE.findall(recap.city.lower()))
    )
    name_text = _name_check_text(_normalise(line.text), cited_texts, topics, people)
    for name in _proper_nouns(name_text, skip_plural_titles=True):
        word = name.lower()
        # "Boulder's" is the place "Boulder" the claim or the header names.
        if word not in allowed_words and _POSSESSIVE_RE.sub("", word) not in allowed_words:
            issues.append(
                Issue(number, "error", "name", f"name {name!r} is not in the cited claim(s)")
            )
    for message in _partial_vote(line.text, cited_texts):
        issues.append(Issue(number, "error", "partial_vote", message))
    for message in _wrong_tallies(line.text, cited_texts):
        issues.append(Issue(number, "error", "tally", message))


def chapter_claims(recap: Recap, lines: list[ScriptLine], index: int) -> list[Claim]:
    """The claims a chapter rests on: its title's own ids and those of its lines."""
    ids = list(lines[index].claim_ids)
    for line in lines[index + 1 :]:
        if line.is_chapter:
            break
        ids += line.claim_ids
    known = {claim.id: claim for claim in recap.claims}
    return [known[cid] for cid in dict.fromkeys(ids) if cid in known]


def _check_title(
    number: int,
    title: str,
    claims: list[Claim],
    recap: Recap,
    issues: list[Issue],
    roster: Roster | None,
) -> None:
    """Check a chapter title's names and numbers. It is printed on the public episode page.

    A title may be in Title Case, so a capital does not make a word a name: an ordinary English
    word is skipped, and only the rest ("Marshall", "Quorbex") must be in the chapter's claims."""
    texts = [part for claim in claims for part in (claim.text, claim.topic)] + [header_text(recap)]
    lowered = [_normalise(text).lower() for text in texts]
    allowed = set().union(*(number_atoms(text) | _clock_atoms(text) for text in texts))
    for missing in sorted(number_atoms(title) - _spoken_one(title) - allowed):
        issues.append(
            Issue(number, "error", "number", f"number {missing} is not in the chapter's claim(s)")
        )
    ordinary, _proper = _english_words()
    known = SHOW_NAMES | _COMMON_OPENERS | NUMBER_WORDS | _roster_name_words(roster, texts)
    for match in _NAME_RE.finditer(_normalise(title)):
        word = match.group(0)
        base = _POSSESSIVE_RE.sub("", word.lower())
        if base in known or base in ordinary or _loose_phrase_in(base, lowered):
            continue
        issues.append(
            Issue(number, "error", "name", f"name {word!r} is not in the chapter's claim(s)")
        )
    for message in _wrong_tallies(title, [claim.text for claim in claims]):
        issues.append(Issue(number, "error", "tally", message))


def _check_structure(
    lines: list[ScriptLine], issues: list[Issue], video_place: str = DEFAULT_VIDEO_PLACE
) -> None:
    if lines:
        first = lines[0]
        if first.speaker != "S1" or "civiccast brief" not in first.text.lower():
            issues.append(
                Issue(1, "error", "intro", "line 1 must be Pat's intro naming CivicCast Brief")
            )
        last_number = len(lines)
        last = lines[-1]
        place_words = {
            DISTRICT_VIDEO_PLACE: ("district", "website"),
            DISTRICT_YOUTUBE_PLACE: ("district", "youtube"),
            MIXED_VIDEO_PLACE: ("source", "website"),
        }.get(video_place, (video_place.split()[0].lower(),))
        if last.speaker != "S2" or any(word not in last.text.lower() for word in place_words):
            issues.append(
                Issue(
                    last_number,
                    "error",
                    "outro",
                    f"the last line must be Alex's closing line pointing to {video_destination(video_place)}",
                )
            )
    for number, line in enumerate(lines, 1):
        if line.is_chapter and (number == len(lines) or lines[number].is_chapter):
            issues.append(
                Issue(number, "error", "empty_chapter", "a chapter with no spoken line in it")
            )
    previous = None
    for number, line in enumerate(lines, 1):
        if line.is_chapter:
            continue
        if line.speaker == previous:
            issues.append(
                Issue(number, "warning", "same_speaker", "same speaker as the line before")
            )
        previous = line.speaker
        if len(_SPOKEN_WORD_RE.findall(line.text)) > MAX_LINE_WORDS:
            issues.append(Issue(number, "warning", "long_line", f"over {MAX_LINE_WORDS} words"))


_DROPPABLE = frozenset(
    {"uncited", "number", "name", "digits", "unknown_claim", "tally"}
    | {"padding", "show_talk", "attribution"}
)

#: The hosts speaking of themselves or to each other. Only words of the cited story may stand.
_HOSTS_RE = re.compile(
    r"(?<!-)\bI\b(?!-)|\b(?:[Mm][ey]|[Mm]yself|[Ww]e|[Uu]s|[Oo]urs?|[Ll]et's|Pat|Alex|[Tt]hanks)\b"
    r"|\b(?:[Gg]ood|[Gg]reat) (?:question|point)\b"
)
#: "You can comment until May" is news with a story part cited, and talk to the other host without.
_YOU_RE = re.compile(r"\byou\b", re.IGNORECASE)
_YOURS_RE = re.compile(r"\byours?\b", re.IGNORECASE)
#: Work on the show. A question may ask which bus lines change or whether the money is ready.
_SHOW_WORK_RE = re.compile(
    r"\b(?:script|pac(?:e|ing)\b|chapter|paus(?:e|es|ing)\b|notes?\b|draft|wording\b"
    r"|(?:this|the|last|final|next) line\b)",
    re.IGNORECASE,
)
_SHOW_WORDS_RE = re.compile(rf"{_SHOW_WORK_RE.pattern}|\b(?:lines?|ready)\b", re.IGNORECASE)
MAX_REACTION_WORDS = 5


def _telling(text: str) -> set[str]:
    """The numbers of a text and the first letters of its words that carry meaning, so that
    "approval" and "approved" are the same."""
    words = {word.replace("'s", "") for word in _WORD_RE.findall(_normalise(text).lower())}
    return {word[:4] for word in words - _COMMON_OPENERS - NUMBER_WORDS} | number_atoms(text)


def _show_talk(text: str, source: str, *, cited: bool, asks: bool) -> str:
    """The words that make a line talk about the hosts or the show, or "". Words the cited story
    part has too ("a pause on permits") are news."""
    patterns = [_HOSTS_RE, _SHOW_WORK_RE if asks else _SHOW_WORDS_RE]
    if not cited:
        patterns += [_YOU_RE] if asks else [_YOU_RE, _YOURS_RE]
    source = _normalise(source).lower()
    for pattern in patterns:
        for match in pattern.finditer(_normalise(text)):
            word = match.group(0).lower()
            held = rf"\b{re.escape(word)}\b"
            if pattern is patterns[1]:
                # "pause" is held by the story's "paused", "lines" by its "line".
                held = rf"\b{word.split()[-1].removesuffix('ing').removesuffix('s')}"
            if not re.search(held, source):
                return match.group(0)
    return ""


#: A sentence that gives someone's word or opinion, not a plain fact.
_SAYS_RE = re.compile(
    r"\b(?:said|says|told|argued|warned|worried|hoped|urged|suggested|complained|claimed|believes?"
    r"|believed|thinks|thought)\b",
    re.IGNORECASE,
)
#: What shows that a spoken line gives someone's word. Wide, so that a rewording passes.
_CREDITED_RE = re.compile(
    rf"{_SAYS_RE.pattern}|\b(?:according to|say|saying|tells?|tell(?:ing)?|argu(?:es?|ing)"
    r"|warn(?:s|ing)?|worr(?:y|ies)|fears?|feared|hop(?:es?|ing)|urg(?:es|ing)|suggest(?:s|ing)"
    r"|think|feels?|felt|wants?|wanted|wish(?:es|ed)|ask(?:s|ed|ing)?|call(?:s|ed) (?:it|for|the)"
    r"|propos(?:es|ed|ing)|describ(?:es|ed)|explain(?:s|ed)|add(?:s|ed)|noted|mention(?:s|ed)"
    r"|report(?:s|ed)|recommend(?:s|ed)|expect(?:s|ed)|agree[sd]|disagree[sd]|object(?:s|ed)"
    r"|oppos(?:es|ed)|push(?:es|ed)|point(?:s|ed) (?:out|to)|rais(?:es|ed)|view|opinion|words)\b",
    re.IGNORECASE,
)


def _uncredited(place: int, lines: list[ScriptLine], cited: list[str]) -> bool:
    """Whether a line gives someone's word as a plain fact: the cited sentence nearest to it is what
    somebody said, and neither it, nor the line before it on the same sentence, nor the question it
    answers says so. A line after it comes too late for a listener."""
    line, before = lines[place], lines[place - 1]
    shared = [len(_telling(line.text) & _telling(text)) for text in cited]
    nearest = [text for text, count in zip(cited, shared, strict=True) if count == max(shared)]
    if not nearest or not all(map(_SAYS_RE.search, nearest)):
        return False
    same = not before.is_chapter and bool(set(before.claim_ids) & set(line.claim_ids))
    near = [line.text, before.text] if same or _asks(before) else [line.text]
    return not any(map(_CREDITED_RE.search, near))


def _asks(line: ScriptLine) -> bool:
    return not line.is_chapter and line.text.rstrip().endswith("?")


def _padding(recap: Recap, lines: list[ScriptLine]) -> dict[int, tuple[str, str]]:
    """The filler in a finished story's script: place (from 0) -> (code, why).

    Each line between the intro and the sign-off tells news: it cites a part of the story and shares
    a telling word or number with it, answers a question, or gives a vote's outcome the part has
    ("It passed."). So an id alone does not carry a remark in. What somebody said names them. A line that cites
    nothing is a question the next line answers, or one of a very few short reactions. Nobody speaks
    of the hosts or the show. Superior, Dec 2026: "So am I.", "The pacing stays clean."."""
    known = {claim.id: claim for claim in recap.claims}
    source = [" ".join(known[i].text for i in line.claim_ids if i in known) for line in lines]
    last = len(lines) - 1
    news = sum(bool(text) for line, text in zip(lines, source, strict=True) if not line.is_chapter)
    questions, reactions = max(1, news // 3), MAX_REACTIONS
    out: dict[int, tuple[str, str]] = {}
    for place, line in enumerate(lines):
        if line.is_chapter:
            continue
        text, cited = line.text.strip(), source[place]
        if place in (0, last):
            # The frame says "I'm Pat" and "you can watch"; it may not speak of work on the show.
            if match := _SHOW_WORDS_RE.search(text):
                word = match.group(0)
                if word.lower() not in f"{cited} {header_text(recap)}".lower():
                    out[place] = ("show_talk", f"{word!r} is talk about the show, not the news")
            continue
        asks = not cited and text.endswith("?")
        answered = asks and not lines[place + 1].is_chapter and bool(source[place + 1])
        near = source[place + 1] if answered else cited
        if word := _show_talk(text, near, cited=bool(cited), asks=asks):
            out[place] = (
                "show_talk",
                f"{word!r} is talk about the hosts or the show; say only what the story says",
            )
        elif cited:
            outcome = _VOTE_SENTENCE_RE.search(text) and _VOTE_SENTENCE_RE.search(cited)
            if not (_telling(text) & _telling(cited) or outcome or _asks(lines[place - 1])):
                out[place] = ("padding", "says nothing from the story part it cites; leave it out")
            elif _uncredited(place, lines, [known[i].text for i in line.claim_ids if i in known]):
                why = "the story gives this as someone's word; say who said it"
                out[place] = ("attribution", why)
        elif asks:
            if not answered:
                out[place] = ("padding", "a question the next line does not answer; leave it out")
            elif not questions:
                out[place] = ("padding", "too many questions for so little news; leave it out")
            else:
                questions -= 1
        elif len(_WORD_RE.findall(text)) > MAX_REACTION_WORDS or not reactions:
            why = f"only {MAX_REACTIONS} short reactions may state no fact; leave this line out"
            out[place] = ("padding", why)
        else:
            reactions -= 1
    return out


def drop_empty_chapters(lines: list[ScriptLine]) -> tuple[list[ScriptLine], list[ScriptLine]]:
    """Remove each chapter mark with no spoken line before the next chapter or the end.

    The audio cannot place such a mark (it starts at no line). A roundup is asked for a chapter
    per meeting and per item, so its writer often puts two marks together. Only marks go, so no
    spoken word changes. Returns (kept lines, dropped marks)."""
    kept: list[ScriptLine] = []
    dropped: list[ScriptLine] = []
    for index, line in enumerate(lines):
        following = lines[index + 1] if index + 1 < len(lines) else None
        if line.is_chapter and (following is None or following.is_chapter):
            dropped.append(line)
        else:
            kept.append(line)
    return kept, dropped


#: Titles that are true of any part of a meeting, for a story chapter that has no other.
PLAIN_TITLES = ("Also at the meeting", "More from the meeting")
#: And for its first chapter, the lead news.
LEAD_TITLE = "Top story"


def _lead_claims(recap: Recap) -> list[Claim]:
    """The story's lead: its headline, its dek and the paragraphs before its first other heading,
    or the first paragraph alone when no heading tells them apart."""
    top = [claim for claim in recap.claims if claim.id in ("headline", "dek")]
    body = [claim for claim in recap.claims if claim not in top]
    lead = list(takewhile(lambda claim: claim.topic == body[0].topic, body))
    if len(lead) == len(body):
        lead = [claim for claim in body if claim.id.startswith("p01-")]
    return [*top, *lead]


def _opens_with_lead(recap: Recap, lines: list[ScriptLine]) -> bool:
    """Whether the first news after the intro is the story's lead."""
    first = 2 if len(lines) > 1 and lines[1].is_chapter else 1
    for line in lines[first:-1]:
        if line.is_chapter:
            return False
        if line.claim_ids:
            return not {claim.id for claim in _lead_claims(recap)}.isdisjoint(line.claim_ids)
    return False


def _lead_fault(recap: Recap, lines: list[ScriptLine]) -> str:
    """Why a story's script does not open with a chapter of its lead news, or "".

    The audio puts the first chapter at 0:00, so without a mark of its own the lead plays under the
    name of the next subject."""
    if len(lines) < 2 or not lines[1].is_chapter:
        return "the lead news needs a CHAPTER line of its own, straight after the intro"
    if not _opens_with_lead(recap, lines):
        return "the first chapter must open with the story's lead news, before any other subject"
    title = lines[1]
    spoken = [lines[0], ScriptLine(title.speaker, title.text), *lines[2:]]
    about = [*_lead_claims(recap), *chapter_claims(recap, spoken, 1)]
    words = _telling(" ".join(f"{claim.topic} {claim.text}" for claim in about))
    if title.text != LEAD_TITLE and not _telling(title.text) & words:
        return "the first chapter's title must name the story's lead news"
    return ""


def _with_lead_mark(recap: Recap, lines: list[ScriptLine]) -> list[ScriptLine]:
    """A story's script with a plain first mark where the lead news has none, or a wrong one."""
    if not recap.story_words or not _lead_fault(recap, lines) or not _opens_with_lead(recap, lines):
        return lines
    mark = ScriptLine(CHAPTER, LEAD_TITLE, (_lead_claims(recap)[0].id,))
    return [lines[0], mark, *lines[2 if lines[1].is_chapter else 1 :]]


def _claim_title(
    recap: Recap, lines: list[ScriptLine], index: int, roster: Roster | None
) -> ScriptLine | None:
    """The chapter's mark titled with the topic of a claim its lines cite, or None when no topic
    fits and passes the check.

    Dropping the mark would put its lines under the title of the chapter before it."""
    mark = lines[index]
    used = {line.text for line in lines if line.is_chapter} if recap.story_words else {mark.text}
    spoken = [*lines[:index], ScriptLine(mark.speaker, mark.text), *lines[index + 1 :]]
    claims = chapter_claims(recap, spoken, index)
    topics = [(claim.topic.strip(), claim.id) for claim in claims]
    if recap.story_words and index == 1:
        topics = [topic for topic in topics if topic[0] not in PLAIN_TITLES]
        topics += [(LEAD_TITLE, claim.id) for claim in claims[:1]]
    elif recap.story_words and claims:
        # A story's section can have no heading, and one heading can cover several subjects.
        topics += [(title, claims[0].id) for title in PLAIN_TITLES]
    for topic, claim_id in topics:
        if not topic or len(topic) > MAX_TITLE_CHARS:
            continue
        title = topic[0].upper() + topic[1:]
        if title in used:
            continue
        issues: list[Issue] = []
        _check_title(index + 1, title, claims, recap, issues, roster)
        if not issues:
            return ScriptLine(mark.speaker, title, (claim_id,))
    return None


def _bad_lines(recap: Recap, lines: list[ScriptLine], roster: Roster | None) -> set[int]:
    """The places (from 0) of the lines a repair may drop. The intro and outro are not."""
    report = check_script(recap, lines, roster=roster)
    return {
        issue.line - 1
        for issue in report.errors
        if issue.code in _DROPPABLE and 1 < issue.line < len(lines)
    }


def drop_unsupported(
    recap: Recap, lines: list[ScriptLine], roster: Roster | None = None
) -> tuple[list[ScriptLine], list[ScriptLine]]:
    """Remove lines that add a fact the recap lacks, then chapters left with no speech. A
    chapter title that fails is replaced by the topic of a claim in its chapter.

    A dropped line can only take facts out, never add them, so this is safe to run
    without a model. Before dropping, a line that names only some voters on a side is reduced
    to the count from its cited claims: a partial-vote error must not cost a meeting its
    script. The intro (line 1) and the outro (last line) are never dropped: if they fail, the
    script still fails and goes back to the writer or a human. Returns (kept lines, dropped
    lines).
    """
    kept = repair_partial_votes(recap, lines, roster)
    return cut_lines(recap, kept, _bad_lines(recap, kept, roster), roster)


def cut_lines(
    recap: Recap,
    lines: list[ScriptLine],
    bad: set[int],
    roster: Roster | None = None,
    *,
    retitle: bool = True,
) -> tuple[list[ScriptLine], list[ScriptLine]]:
    """The script without the lines at the places ``bad`` (from 0), and without what they leave
    pointless. A bad chapter title is replaced as :func:`drop_unsupported` says, or dropped with
    ``retitle=False``."""
    # Spoken lines first: a title is judged by, and replaced from, the lines that stay. Each
    # title is then settled once, so the repair always ends.
    spoken = _with_pairs(recap, lines, {i for i in bad if not lines[i].is_chapter})
    dropped = [line for index, line in enumerate(lines) if index in spoken]
    stay = [index for index in range(len(lines)) if index not in spoken]
    kept = [lines[index] for index in stay]
    bad_titles = {place for place, index in enumerate(stay) if index in bad}
    marks: list[ScriptLine | None] = list(kept)
    for index in sorted(bad_titles | _bad_lines(recap, kept, roster)):
        if kept[index].is_chapter:
            dropped.append(kept[index])
            marks[index] = _claim_title(recap, kept, index, roster) if retitle else None
            kept[index] = marks[index] or kept[index]  # The next title is not this one again.
    kept = _with_lead_mark(recap, [line for line in marks if line is not None])
    while (orphan := _pointless(recap, kept)) is not None:
        gone = _with_pairs(recap, kept, {orphan})
        dropped += [kept[index] for index in sorted(gone)]
        kept = [line for index, line in enumerate(kept) if index not in gone]
    return _with_lead_mark(recap, kept), dropped


#: How a line opens that leans on the one before it.
_LEANS_RE = re.compile(
    r"(?:yes|no|not|it|its|he|she|they|his|her|their|that|this|those|these|because|only|about"
    r"|so|and|but|both|neither|none|all|nobody|nearly|almost)\b",
    re.IGNORECASE,
)


def _stands_alone(text: str) -> bool:
    """Whether an answer still says something when its question is gone."""
    return len(_WORD_RE.findall(text)) > MAX_REACTION_WORDS and not _LEANS_RE.match(text)


def _with_pairs(recap: Recap, lines: list[ScriptLine], places: set[int]) -> set[int]:
    """``places`` with the other half of each question and answer, in a story's script. A question
    left alone is answered by some other line, and an answer left alone ("Forty thousand dollars.")
    says nothing. A whole sentence of news needs no question, so it stays. The intro and the
    sign-off are no half."""
    out, todo = set(places), list(places)
    while recap.story_words and todo:
        place = todo.pop()
        pairs = [place - 1] if _asks(lines[place - 1]) else []
        after = lines[place + 1] if _asks(lines[place]) else None
        if after and after.claim_ids and not after.is_chapter and not _stands_alone(after.text):
            pairs.append(place + 1)
        new = {pair for pair in pairs if 0 < pair < len(lines) - 1} - out
        out |= new
        todo += new
    return out


def _pointless(recap: Recap, lines: list[ScriptLine]) -> int | None:
    """The first line a drop left without its point, in a story's script also as filler."""
    orphan = _orphan(lines)
    if orphan is not None or not recap.story_words:
        return orphan
    return next((place for place in _padding(recap, lines) if 0 < place < len(lines) - 1), None)


def _orphan(lines: list[ScriptLine]) -> int | None:
    """The first line a drop left without its point, or None.

    - a chapter with no cited line before the next chapter or the outro;
    - an uncited question whose next line is not a cited answer (or the outro);
    - an uncited reaction ("Right.") straight after a chapter mark.
    The intro and the outro are never orphans.
    """
    last = len(lines) - 1
    for index in range(1, last):
        line = lines[index]
        following = lines[index + 1]
        if line.is_chapter:
            section = lines[index + 1 : last]
            end = next((n for n, item in enumerate(section) if item.is_chapter), len(section))
            if not any(item.claim_ids for item in section[:end]):
                return index
        elif not line.claim_ids:
            if line.text.rstrip().endswith("?"):
                # A question just before the outro hands over to it, so it stays.
                if index + 1 < last and (following.is_chapter or not following.claim_ids):
                    return index
            elif lines[index - 1].is_chapter:
                return index
    return None


def check_script(
    recap: Recap, lines: list[ScriptLine], roster: Roster | None = None
) -> CheckReport:
    """Run the deterministic rules over a script. A saved script's old on-air disclaimer line
    is dropped first, so a script written before the label was removed still checks. With a
    ``roster``, a member's full name is allowed where a cited claim prints that member's
    unique first name (the writer's first-name expansion)."""
    lines = strip_old_disclaimer(lines)
    report = CheckReport(lines=list(lines))
    people = People(
        tuple(Person(m.name, m.first, m.last, m.role, "", "") for m in roster.members)
        if roster
        else (),
        "",
    )
    _check_structure(lines, report.issues, recap.video_place)
    for number, line in enumerate(lines, 1):
        frame = number in (1, len(lines)) and not line.is_chapter
        _check_line(number, line, recap, report.issues, frame=frame, roster=roster, people=people)
        if line.is_chapter:
            claims = chapter_claims(recap, lines, number - 1)
            _check_title(number, line.text, claims, recap, report.issues, roster)
    if recap.story_words:
        if why := _lead_fault(recap, lines):
            report.issues.append(Issue(min(2, len(lines)), "error", "lead_chapter", why))
        for place, (code, why) in _padding(recap, lines).items():
            report.issues.append(Issue(place + 1, "error", code, why))
        # The intro and the sign-off are not the story's, so they do not count.
        if CheckReport(lines[1:-1]).spoken_words > recap.story_words:
            why = f"the script is longer than the story's {recap.story_words} words"
            report.issues.append(Issue(len(lines), "warning", "too_long", why))
    return report


_MODEL_PROMPT = """You check one line of a podcast script against the source claims.

Source claims (the only facts the script may state):
{claims}

Script line, spoken by {speaker}: "{text}"

Answer with one JSON object and nothing else:
{{"states_fact": true or false, "supported": true or false, "problem": "..."}}
- states_fact: false only when the line is a reaction, a question or a pleasantry that states no fact about the meeting.
- supported: true only when the cited claims state every fact in the line, including every number, date, name, vote and outcome. A changed number, or a name the claims do not use, makes it false.
- problem: the unsupported words in the line, or an empty string.
"""


def _parse_verdict(answer: str, number: int) -> ModelVerdict:
    start, end = answer.find("{"), answer.rfind("}")
    try:
        data = json.loads(answer[start : end + 1])
    except (ValueError, TypeError):
        return ModelVerdict(number, None, None, "model answer was not JSON")
    states = data.get("states_fact")
    supported = data.get("supported")
    return ModelVerdict(
        line=number,
        states_fact=states if isinstance(states, bool) else None,
        supported=supported if isinstance(supported, bool) else None,
        problem=str(data.get("problem", "")).strip(),
    )


def _model_disagrees(verdict: ModelVerdict) -> bool:
    """True when the model says the line is unsupported, or its answer could not be read."""
    return verdict.supported is not True


def model_check(report: CheckReport, recap: Recap, complete: Callable[[str], str]) -> CheckReport:
    """Ask the model, line by line, whether the cited claims support it. Adds the verdicts to
    the report as warnings. Lines the deterministic check already failed are still asked."""
    known = {c.id: c for c in recap.claims}
    verdicts: list[ModelVerdict] = []
    for number, line in enumerate(report.lines, 1):
        cited = [known[cid] for cid in line.claim_ids if cid in known]
        claims_text = (
            "\n".join(f"[{c.id}] {c.text}" for c in cited) if cited else "none (no claim is cited)"
        )
        prompt = _MODEL_PROMPT.format(
            claims=claims_text,
            speaker=SPEAKERS.get(line.speaker, "the chapter title"),
            text=line.text,
        )
        verdict = _parse_verdict(complete(prompt), number)
        verdicts.append(verdict)
        if _model_disagrees(verdict):
            report.issues.append(
                Issue(number, "warning", "model", verdict.problem or "model: not supported")
            )
    report.model_verdicts = verdicts
    return report
