"""A person whose introduction the check cut is named in full at the next mention, or not at all.

Superior's Historical Commission, December 18, 2026: the check took out "Larry Dorsey, who
introduced himself as the commission's co-chair, welcomed the audience", and the next line went
online as "The presenter was Gail Beaton, who, Dorsey said, ...".

:func:`introduce` acts only on a surname whose full name stood before it and was cut. The full name
goes in only when one person of the story has the surname and the surname plainly speaks or acts
("Dorsey said"), outside a quotation. In every other case the sentence goes: a wrong name is worse
than a missing line. The caller has every changed line checked again.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace

from civiccast_brief.article import names
from civiccast_brief.article.terms import split_sentences
from civiccast_brief.article.writer import Article, Dropped, Paragraph
from civiccast_brief.script.checker import _english_words

_TOKEN_RE = re.compile(r"[^\W\d_](?:[\w'’\-]*\w)?")
_PARTICLES = frozenset({"van", "von", "der", "den", "de", "del", "della", "di", "da", "la", "le"})
_HONORIFICS = frozenset({"mr", "mrs", "ms", "dr"})
_NOT_LAST = (
    names._NON_PERSON_TAIL
    | names._COMPANY_WORDS
    | frozenset({"high", "elementary", "middle", "pool", "management"})
)
#: What stands after a person's name and not after an ordinary word that starts a sentence.
_AFTER_PERSON_RE = re.compile(r"\s*,?\s+who\b|\s+(?:is|was|has|had|will|would|did|also)\b")
_BEFORE_PERSON_RE = re.compile(r"\b(?:said|asked|by)\s+$")
#: The one place a full name is put in: the surname starts its clause, so no title, "of" or "and"
#: stands before it, and a verb of speech or courtesy comes right after it.
_CLAUSE_START_RE = re.compile(
    r"(?:^[\s\"“'‘]*|[,;:][\"”'’]?\s+|[.!?][\"”'’]\s+|\b(?:that|when|while|but|because|as|after)\s+)$",
    re.IGNORECASE,
)
_SPEAKS_RE = re.compile(
    r"\s+(?:also\s+)?(?:said|says|told|asked|thanked|welcomed|explained|testified|spoke|"
    r"recalled|seconded)\b"
)
#: Quotation marks. A single one opens a quotation before a word and closes one after it; one
#: inside a word is an apostrophe.
_QUOTE_RE = re.compile(
    r"(?P<double>[\"“”])|(?P<open>‘|(?<![^\s(\[\"“—–])['’](?=[^\W\d]))|(?P<close>(?<=\S)['’](?!\w))"
)


@dataclass(frozen=True)
class _Token:
    word: str  # without a possessive
    start: int
    end: int
    possessive: bool

    @property
    def low(self) -> str:
        return self.word.lower()

    @property
    def capital(self) -> bool:
        return self.word[:1].isupper()


@dataclass(frozen=True)
class _Full:
    """A full name where a text prints it: "Larry Dorsey"."""

    name: str
    start: int
    end: int
    cue: bool  # the words around it say it is a person's

    @property
    def last(self) -> str:
        return self.name.split()[-1]


def _tokens(text: str) -> list[_Token]:
    out = []
    for match in _TOKEN_RE.finditer(text):
        word = match.group(0)
        bare = re.sub(r"['’]s$", "", word)
        out.append(_Token(bare, match.start(), match.end(), bare != word))
    return out


def _joined(text: str, left: _Token, right: _Token) -> bool:
    """Whether two tokens stand side by side: "Larry Dorsey", "J. Dorsey", "Mr. Dorsey"."""
    gap = text[left.end : right.start]
    dotted = len(left.word) == 1 or left.low in _HONORIFICS
    return not left.possessive and (gap.isspace() or (dotted and gap.strip() == "."))


def _title(word: str) -> bool:
    return names._is_role_word(word) or word.lower() in names._TITLE_NOUNS | _HONORIFICS


def _not_first(word: str) -> bool:
    """Whether a capitalised word before a name is no first name: a title, or a word that is
    capitalised only because it starts the sentence ("When", "Presenter")."""
    ordinary, proper = _english_words()
    low = word.lower()
    return _title(word) or low in names._OPENERS or (low in ordinary and low not in proper)


def _ordinary(word: str) -> bool:
    return word.lower() in _english_words()[0]


def _person_cue(text: str, start: int, end: int, *, sure: bool = False) -> bool:
    """Whether the words around a name say that it is a person's. ``sure`` asks for a title or a
    verb only people do, not for "will" or "was"."""
    before = text[max(0, start - 70) : start]
    title = re.search(r"([\w\-]+)\.?\s+$", before)
    return bool(
        (title and _title(title[1]))
        or names._PERSON_LEAD_RE.search(before)
        or _BEFORE_PERSON_RE.search(before)
        or names._PERSON_VERB_RE.match(text, end)
        or names._PERSON_ROLE_AFTER_RE.match(text, end)
        or (not sure and _AFTER_PERSON_RE.match(text, end))
    )


def _full_names(text: str) -> Iterator[_Full]:
    """Every full name in a text."""
    run: list[_Token] = []
    for token in [*_tokens(text), None]:
        named = token and (token.capital or token.low in _PARTICLES)
        if token and named and run and _joined(text, run[-1], token):
            run.append(token)
            continue
        while run and not run[-1].capital:
            run.pop()
        first = max((i + 1 for i, t in enumerate(run[:-1]) if _title(t.word)), default=0)
        while first < len(run) and _not_first(run[first].word):
            first += 1
        found = run[first:]
        if len(found) > 1 and len(found[0].word) > 1 and found[-1].low not in _NOT_LAST:
            words = [*text[found[0].start : found[-1].start].split(), found[-1].word]
            start, end = found[0].start, found[-1].end
            cue = _person_cue(text, start, end, sure=_ordinary(found[-1].word))
            yield _Full(" ".join(words), start, end, cue)
        run = [token] if token and token.capital else []


@dataclass(frozen=True)
class _Line:
    """A sentence of the story before the cut."""

    text: str
    named: frozenset[str]  # the full names printed before it
    paragraph: int  # -1 for a headline, dek or heading
    at: int  # where it starts in its paragraph


@dataclass(frozen=True)
class _Quotes:
    """The places of one paragraph that are inside a quotation, also one an earlier paragraph
    opened, and whether it is open at the paragraph's start and end."""

    states: tuple[tuple[int, bool, bool], ...]

    def inside(self, at: int) -> bool:
        return next(d or s for start, d, s in reversed(self.states) if start <= at)

    @property
    def end(self) -> tuple[bool, bool]:
        return self.states[-1][1:]


def _quotes(text: str, double: bool = False, single: bool = False) -> _Quotes:
    states = [(0, double, single)]
    marks = list(_QUOTE_RE.finditer(text))
    for i, mark in enumerate(marks):
        sign = mark.group(0)
        if not text[: mark.start()].strip() and sign in "\"“'‘":
            # A quotation that goes on opens again in each new paragraph.
            double, single = double or sign in '"“', single or sign in "'‘"
        elif mark["double"]:
            inches = sign == '"' and not double and text[mark.start() - 1].isdigit()
            double = not (double or inches) if sign == '"' else sign == "“"
        elif mark["open"]:
            single = True
        elif single:
            # "the members' hope": it may be no closing mark when another one follows.
            later = next((m for m in marks[i + 1 :] if m["open"] or m["close"]), None)
            single = text[mark.start() - 1] == "s" and later is not None and bool(later["close"])
        states.append((mark.end(), double, single))
    return _Quotes(tuple(states))


class _Before:
    """The story before the cut, in reading order."""

    def __init__(self, article: Article):
        self.lines: list[_Line] = []
        self.quotes: list[_Quotes] = []
        named: set[str] = set()

        def add(text: str, paragraph: int, at: int) -> None:
            self.lines.append(_Line(text, frozenset(named), paragraph, at))
            named.update(full.name for full in _full_names(text))

        add(article.headline, -1, 0)
        add(article.dek, -1, 0)
        state = (False, False)
        for section in article.sections:
            add(section.heading or "", -1, 0)
            for paragraph in section.paragraphs:
                at, sentences = 0, split_sentences(paragraph.text)
                for sentence in sentences:
                    add(sentence, len(self.quotes), at)
                    at += len(sentence) + 1
                self.quotes.append(_quotes(" ".join(sentences), *state))
                state = self.quotes[-1].end
        self.named = frozenset(named)
        self._next = 0

    def find(self, sentence: str) -> _Line | None:
        """The sentence where it stood: a cut keeps the order of what it leaves."""
        for i in range(self._next, len(self.lines)):
            if self.lines[i].text == sentence and self.lines[i].paragraph >= 0:
                self._next = i + 1
                return self.lines[i]
        return None

    def rewind(self) -> None:
        self._next = 0

    def quotation(self, paragraph: int) -> set[int]:
        """The paragraphs one quotation holds together with this one, and itself."""
        out = {paragraph}
        for step in (-1, 1):
            i = paragraph
            while 0 <= i + step < len(self.quotes) and any(self.quotes[min(i, i + step)].end):
                i += step
                out.add(i)
        return out


def _people(article: Article) -> dict[str, set[str]]:
    """Surname -> every full name the story prints with it. A surname counts when the words
    around it, once at least, are those around a person."""
    found: dict[str, set[str]] = {}
    sure: set[str] = set()
    texts = [article.headline, article.dek, *(s.heading or "" for s in article.sections)]
    texts += [p.text for p in article.paragraphs]
    for text in texts:
        for full in _full_names(text):
            found.setdefault(full.last, set()).add(full.name)
            if full.cue:
                sure.add(full.last)
    for text in texts:
        for token in _tokens(text):
            if token.word not in found:
                continue
            if _person_cue(text, token.start, token.end, sure=_ordinary(token.word)):
                sure.add(token.word)
    return {last: _whole(same) for last, same in found.items() if last in sure}


def _whole(same: set[str]) -> set[str]:
    """The names without a surname of two words among them: "Van Dyke" of "Mary Van Dyke"."""
    return {
        name
        for name in same
        if name.split()[0].lower() not in _PARTICLES
        or not any(other.endswith(f" {name}") for other in same)
    }


def _simple(name: str) -> bool:
    """A first name and a surname, with initials or "van" between them at most. A longer run of
    capitals may hold a job or a place, and is no name to print again."""
    first, *middle, _last = name.split()
    plain = all(len(word.rstrip(".")) == 1 or word.lower() in _PARTICLES for word in middle)
    return plain and not _not_first(first)


def _lone_surname(
    text: str, people: dict[str, set[str]], had: frozenset[str], known: set[str]
) -> tuple[int, str] | None:
    """The first surname in a sentence whose introduction was cut: where it stands, and the name
    to put before it, or "" when that is not certain. ``had`` is who was named in full before the
    sentence, and ``known`` who still is; the names the sentence prints are added to it."""
    fulls = {full.end: full for full in _full_names(text)}
    tokens = _tokens(text)
    for i, token in enumerate(tokens):
        same = people.get(token.word)
        if same is None:
            continue
        cut = {name for name in same & had if name not in known}
        full = fulls.get(token.end)
        if full is not None and full.name in same:
            if any(name.endswith(f" {full.name}") for name in cut):
                return full.start, ""  # "Ann Price", after "Jo Ann Price" was cut
            known.add(full.name)
            continue
        if not cut:
            continue
        if len(same) == 1 and (name := next(iter(same))) in cut and _simple(name):
            words = name.split()[:-1]
            at = i
            while at and words[-1].lower() in _PARTICLES and tokens[at - 1].word == words[-1]:
                at, words = at - 1, words[:-1]
            start = tokens[at].start
            if _CLAUSE_START_RE.search(text[:start]) and _SPEAKS_RE.match(text, token.end):
                return start, " ".join(words)
        return token.start, ""
    return None


def introduce(
    before: Article, after: Article, whole: Article | None = None, *, reread: bool = True
) -> tuple[Article, Dropped]:
    """``after``, a story cut down from ``before``, without a surname whose introduction the cut
    took out, and what changed. ``whole`` is the story before any cut, when this is a later one.

    Without ``reread`` no second reader looks at the sentences after a dropped one, which may lean
    on it, so they go with it."""
    people, old, gone = _people(whole or before), _Before(before), Dropped()
    while True:
        article, changes, quotation = _pass(old, after, people, reread)
        if not quotation:
            changes.add(gone)
            return article, changes
        # A quotation goes whole. What it named is gone too, so the rest is looked at again.
        numbered = iter(range(len(after.paragraphs)))
        sections = []
        for section in after.sections:
            kept = [(p, next(numbered) in quotation) for p in section.paragraphs]
            gone.paragraphs += [p for p, out in kept if out]
            sections.append(replace(section, paragraphs=tuple(p for p, out in kept if not out)))
        after = replace(after, sections=tuple(s for s in sections if s.paragraphs))


def _pass(
    old: _Before, after: Article, people: dict[str, set[str]], reread: bool
) -> tuple[Article, Dropped, set[int]]:
    """One reading of ``after``; or, when a sentence of a longer quotation has to go, the numbers
    of the paragraphs that hold the quotation."""
    changes = Dropped()
    known: set[str] = set()
    sentences = [split_sentences(p.text) for p in after.paragraphs]
    old.rewind()
    lines = [[old.find(sentence) for sentence in paragraph] for paragraph in sentences]
    sections = []
    number = -1
    known.update(f.name for text in (after.headline, after.dek) for f in _full_names(text))
    for section in after.sections:
        known.update(full.name for full in _full_names(section.heading or ""))
        kept: list[Paragraph] = []
        for paragraph in section.paragraphs:
            number += 1
            left: list[str] = []
            for i, sentence in enumerate(sentences[number]):
                line = lines[number][i]
                if line is not None:
                    had, quotes, at = line.named, old.quotes[line.paragraph], line.at
                else:  # not found as it is: it counts as one after every introduction
                    had, quotes = old.named, _quotes(paragraph.text)
                    at = paragraph.text.find(sentence)
                seen = set(known)
                new, added = _named_in_full(sentence, people, had, seen, quotes, at)
                if new:
                    left.append(new)
                    known = seen
                    changes.named += added
                    continue
                if quotes.inside(at) or quotes.inside(at + len(sentence)):
                    parts = old.quotation(line.paragraph) if line else set()
                    held = {
                        n for n, ls in enumerate(lines) for f in ls if f and f.paragraph in parts
                    }
                    return after, changes, held | {number}
                changes.sentences.append(sentence)
                if not reread:
                    changes.sentences += sentences[number][i + 1 :]
                    break
            if left == sentences[number]:
                kept.append(paragraph)
            elif left:
                kept.append(replace(paragraph, text=" ".join(left)))
        if kept:
            sections.append(replace(section, paragraphs=tuple(kept)))
    return replace(after, sections=tuple(sections)), changes, set()


def _named_in_full(
    sentence: str,
    people: dict[str, set[str]],
    had: frozenset[str],
    known: set[str],
    quotes: _Quotes,
    at: int,
) -> tuple[str, list[str]]:
    """The sentence with the full names it needs, and those names; or "" when it has to go."""
    text, added = sentence, []
    while (problem := _lone_surname(text, people, had, known)) is not None:
        start, first = problem
        # What was put in stands before this place.
        if not first or quotes.inside(at + start - (len(text) - len(sentence))):
            return "", []
        text = f"{text[:start]}{first} {text[start:]}"
        name = next(n for n in had - known if n.startswith(f"{first} ") and n in text)
        known.add(name)
        added.append(name)
    return text, added
