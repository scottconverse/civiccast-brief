"""A person is named in full where a story first names them, also after the check cut lines.

Superior's Historical Commission, December 18, 2026: the check took out "Larry Dorsey, who
introduced himself as the commission's co-chair, welcomed the audience", and the next line went
online as "The presenter was Gail Beaton, who, Dorsey said, ...". :func:`introduce` compares the
story before the cut with what is left. A surname that now stands alone before its full name takes
the first name the story printed. Where that cannot be done safely (inside a quotation, "the
Dorsey plan", two people with the surname) the sentence goes.

The caller has every changed line checked again.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace

from civiccast_brief.article import names
from civiccast_brief.article.terms import split_sentences
from civiccast_brief.article.writer import Article, Dropped, Paragraph, printed_parts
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
class _Name:
    """A full name as the story printed it: "Mary J." and "Van Dyke"'s last word, "Dyke"."""

    words: tuple[str, ...]

    @property
    def last(self) -> str:
        return self.words[-1]

    def same_person(self, first: str) -> bool:
        """ "Jenn" and "Jennifer" with one surname are one person."""
        mine, other = self.words[0].lower(), first.lower()
        return mine.startswith(other) or other.startswith(mine)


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


def _full_names(text: str) -> Iterator[tuple[_Name, bool]]:
    """Every full name in a text, and whether its words say that it is a person's."""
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
        if 2 <= len(found) <= 5 and len(found[0].word) > 1 and found[-1].low not in _NOT_LAST:
            words = text[found[0].start : found[-1].start].split()
            sure = _ordinary(found[-1].word)
            cue = _person_cue(text, found[0].start, found[-1].end, sure=sure)
            yield _Name((*words, found[-1].word)), cue
        run = [token] if token and token.capital else []


def _people(texts: Sequence[str]) -> dict[str, list[_Name]]:
    """Surname -> the people the story named in full with it, each as first printed. A surname
    counts when the words around it, once at least, are those around a person."""
    found: dict[str, list[_Name]] = {}
    sure: set[str] = set()
    for text in texts:
        for name, cue in _full_names(text):
            same = found.setdefault(name.last, [])
            if not any(other.same_person(name.words[0]) for other in same):
                same.append(name)
            if cue:
                sure.add(name.last)
    for text in texts:
        for token in _tokens(text):
            if token.word not in found:
                continue
            if _person_cue(text, token.start, token.end, sure=_ordinary(token.word)):
                sure.add(token.word)
    return {last: _whole(same) for last, same in found.items() if last in sure}


def _whole(same: list[_Name]) -> list[_Name]:
    """The names without the surnames of two words among them ("Van Dyke" of "Mary Van Dyke")."""
    inner = {word.lower() for name in same for word in name.words[1:-1]}
    return [name for name in same if name.words[0].lower() not in inner]


def _in_quotation(text: str, at: int) -> bool:
    """Whether a place is inside a quotation, also one that ends in a later paragraph."""
    before = text[:at]
    return before.count('"') % 2 == 1 or before.count("“") > before.count("”")


def _first_problem(
    text: str, people: dict[str, list[_Name]], known: set[_Name], *, body: bool
) -> tuple[int, str] | None:
    """The first surname in ``text`` that stands alone before its person was introduced: where,
    and the first name to put there, or "" when it cannot be. Adds to ``known`` the people the
    text names in full before that."""
    tokens = _tokens(text)
    for i, token in enumerate(tokens):
        same = people.get(token.word)
        if not same:
            continue
        inner = {word.lower() for name in same for word in name.words[1:-1]}
        at = i  # the start of the surname: "Van Dyke"
        while at and _joined(text, tokens[at - 1], tokens[at]) and tokens[at - 1].low in inner:
            at -= 1
        before = tokens[at - 1] if at else None
        nickname = bool(re.search(r"[\w][\"”)] $", text[: tokens[at].start]))
        beside = before if before and _joined(text, before, tokens[at]) else None
        if nickname or (beside and len(beside.word) == 1):
            known.update(same)  # 'Lawrence "Larry" Dorsey', "L. Dorsey"
            continue
        opens = beside is not None and names._at_sentence_start(text, beside.start)
        lead = beside is not None and (_title(beside.word) or (opens and _not_first(beside.word)))
        if beside and beside.capital and not lead:
            known.update(name for name in same if name.same_person(beside.word))
            continue
        missing = [name for name in same if name not in known]
        after = tokens[i + 1] if i + 1 < len(tokens) else None
        thing = after is not None and _joined(text, token, after)
        if thing and (after.capital or after.low in names._THING_TAIL):  # "Dorsey Street"
            continue
        if beside and beside.low in {"in", "at", "near"} and not token.possessive:
            continue  # a place
        article = beside is not None and beside.low in {"the", "a", "an", "this", "that"}
        starts = names._at_sentence_start(text, tokens[at].start)
        ordinary = _ordinary(token.word) and not token.possessive
        cue = _person_cue(text, tokens[at].start, token.end)
        if (starts or article) and ordinary and not cue:
            continue  # "Price increases are planned"
        if not missing or not body:
            continue
        if len(same) > 1 or article or _in_quotation(text, tokens[at].start):
            return tokens[at].start, ""
        words = missing[0].words
        return tokens[at].start, " ".join(words[: len(words) - 1 - (i - at)])
    return None


def _without_sentence(text: str, at: int, *, rest: bool) -> tuple[str, list[str]]:
    """The text without the sentence at ``at`` (and with ``rest`` those after it), and what
    went. All of it goes when half a quotation would be left."""
    sentences = split_sentences(text)
    end = 0
    for number, sentence in enumerate(sentences):
        end = text.index(sentence.split()[0], end) + len(sentence)
        if at < end:
            break
    last = len(sentences) if rest else number + 1
    left = " ".join([*sentences[:number], *sentences[last:]])
    if _in_quotation(left, len(left)) or left.count("“") != left.count("”"):
        return "", sentences
    return left, sentences[number:last]


def introduce(before: Article, after: Article, *, reread: bool = True) -> tuple[Article, Dropped]:
    """``after``, a story cut down from ``before``, with each person named in full where the body
    first names them, and what changed.

    Without ``reread`` no second reader looks at the sentences after a dropped one, which may lean
    on it, so they go with it."""
    people = _people([before.headline, before.dek, *(p.text for p in printed_parts(before))])
    changes = Dropped()
    known: set[_Name] = set()
    for text in (after.headline, after.dek):
        _first_problem(text, people, known, body=False)
    sections = []
    for section in after.sections:
        _first_problem(section.heading or "", people, known, body=False)
        kept: list[Paragraph] = []
        for paragraph in section.paragraphs:
            text = paragraph.text
            while text:
                seen = set(known)
                problem = _first_problem(text, people, seen, body=True)
                if problem is None:
                    known = seen
                    break
                at, first = problem
                if first:
                    text = f"{text[:at]}{first} {text[at:]}"
                    changes.named.append(" ".join([first, *text[at + len(first) :].split()[:1]]))
                else:
                    text, gone = _without_sentence(text, at, rest=not reread)
                    changes.sentences += gone if text else []
            if text:
                kept.append(replace(paragraph, text=text) if text != paragraph.text else paragraph)
            else:
                changes.paragraphs.append(paragraph)
        if kept:
            sections.append(replace(section, paragraphs=tuple(kept)))
    return replace(after, sections=tuple(sections)), changes
