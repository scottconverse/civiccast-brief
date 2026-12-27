"""The finished story as the only facts a script may use.

The script is written from the story's own ``article.json``: the text ``article stage`` checked,
repaired and saved, and the format the desk exports. Its headline, dek and paragraphs become the
claims of a :class:`Recap`, one for each sentence, so the checker maps each spoken line to them as it
does for a recap.
"""

from __future__ import annotations

import json
import re
from calendar import month_name
from dataclasses import replace
from pathlib import Path

from civiccast_brief.article import ground
from civiccast_brief.article.terms import split_sentences
from civiccast_brief.article.writer import Article, load_article, story_words
from civiccast_brief.script.recap import HEADER_TIMESTAMP, Claim, Recap, load_recap
from civiccast_brief.script.writer import ROUNDUP_ID

#: The news style's short months ("Jan. 12"). They are spoken, and so checked, in full.
_SHORT_MONTH_RE = re.compile(r"\b(Jan|Feb|Mar|Apr|Aug|Sept|Sep|Oct|Nov|Dec)\.(?=\s+\d)")
_MONTHS = {name[:3]: name for name in month_name if name}
#: More short words that end no sentence ("Gov. Jared Polis", "Baseline Rd. and"). A real end after
#: one of them only leaves two sentences in one claim.
_SHORT_WORD_END_RE = re.compile(
    r"\b(?:Gov|Lt|Sens?|Reps?|Rev|Prof|Capt|Sgt|Col|Gen|Hon|Ave|Blvd|Rd|Dept|Ph\.D|etc)\.$"
)
#: A sentence that ends in a quote: '... "vote their conscience." The board ...'.
_QUOTE_END_RE = re.compile(r"(?<=\.[\"”])\s+(?=[A-Z])")
HEADLINE_ID, DEK_ID = "headline", "dek"


class StoryError(ValueError):
    """There is no finished story to write a script from."""


def _full_months(text: str) -> str:
    return _SHORT_MONTH_RE.sub(lambda match: _MONTHS[match[1][:3]], text)


def _sentences(text: str) -> list[str]:
    out: list[str] = []
    for piece in split_sentences(text):
        if out and _SHORT_WORD_END_RE.search(out[-1]):
            out[-1] = f"{out[-1]} {piece}"
        else:
            out.append(piece)
    return [part for sentence in out for part in _QUOTE_END_RE.split(sentence)]


def story_recap(recap: Recap, article: Article) -> Recap:
    """``recap`` with the story's sentences as its claims, in its order: "p03-2" is the second
    sentence of the third paragraph. ``recap`` holds the
    claims the story cites: they say when in the meeting each part was said."""
    if recap.video_id == ROUNDUP_ID:
        raise StoryError("a roundup has no one story; write its script from its recap")
    if not article.paragraphs:
        raise StoryError("the story has no paragraphs, so there is no script")
    said_at = {claim.id: claim.timestamp for claim in recap.claims}

    def part(part_id: str, text: str, topic: str = "", said: str = "") -> Claim:
        text = _full_months(text)
        return Claim(part_id, _full_months(topic), text, said or HEADER_TIMESTAMP, text)

    top = [part(HEADLINE_ID, article.headline)]
    if article.dek:
        top.append(part(DEK_ID, article.dek))
    body: list[Claim] = []
    number = 0
    for section in article.sections:
        for paragraph in section.paragraphs:
            number += 1
            times = dict.fromkeys(said_at[i] for i in paragraph.claim_ids if i in said_at)
            # Every moment the paragraph cites, so the second reader is shown them all.
            said = ", ".join(times)
            body += [
                part(f"p{number:02d}-{place}", sentence, section.heading or "", said)
                for place, sentence in enumerate(_sentences(_full_months(paragraph.text)), 1)
            ]
    return replace(recap, claims=(*top, *body), story_words=story_words(article))


def _refused(story: Path, article: Article, meeting_id: str, db: Path | None) -> str:
    """Why this story may not be spoken, or "". The desk (``db``) knows best, then the ``item.json``
    of a desk export, then the second reader's findings a run saves beside its story."""
    if db is not None and db.is_file():
        from civiccast_brief.review.store import ReviewStore

        with ReviewStore(db) as store:
            item = store.item_for(meeting_id, "article")
        if item is None:
            return "it is not on the desk"
        if item.status == "published" or (item.status == "review" and item.checks_passed):
            return ""
        return f"on the desk it is {item.status}, and it did not pass or was stopped"
    try:
        meta = json.loads(story.with_name("item.json").read_text(encoding="utf-8"))
        return "" if meta["status"] == "published" else f"it is {meta['status']}"
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return f"its item.json cannot be read: {exc}"
    findings = story.with_name(ground.CHECK_NAME)
    if not findings.is_file():
        return "nothing beside it says that it passed its checks"
    check = ground.load_check(findings)
    if why := check.unread(article):
        return why
    issues = check.issues_in(article, "headline", "dek", "heading", "paragraph")
    return issues[0].message if issues else ""


def load_story(recap: Recap, story: Path, db: Path | None = None) -> Recap:
    """:func:`story_recap` of a saved story, with the evidence saved beside it when there is any.
    A story that did not pass its checks, or that the desk ``db`` stopped, is refused."""
    try:
        article = load_article(story)
    except (OSError, ValueError) as exc:
        raise StoryError(f"no finished story could be read, so there is no script: {exc}") from exc
    if why := _refused(Path(story), article, recap.video_id, db):
        raise StoryError(f"the story did not pass, so there is no script: {why}")
    evidence = Path(story).with_name("story-recap.json")
    if evidence.is_file():
        try:
            recap = replace(recap, claims=load_recap(evidence).claims)
        except (OSError, ValueError):
            pass  # Only the times are lost; the second reader still searches the whole record.
    return story_recap(recap, article)
