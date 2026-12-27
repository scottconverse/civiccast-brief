"""The finished story as the only facts a script may use.

The script is written from the story's own ``article.json``: the text ``article stage`` checked,
repaired and saved, and the format the desk exports. Its headline, dek and paragraphs become the
claims of a :class:`Recap`, so the checker maps each spoken line to them as it does for a recap.
"""

from __future__ import annotations

import re
from calendar import month_name
from dataclasses import replace
from pathlib import Path

from civiccast_brief.article.writer import Article, load_article, story_words
from civiccast_brief.script.recap import HEADER_TIMESTAMP, Claim, Recap, load_recap
from civiccast_brief.script.writer import ROUNDUP_ID

#: The news style's short months ("Jan. 12"). They are spoken, and so checked, in full.
_SHORT_MONTH_RE = re.compile(r"\b(Jan|Feb|Mar|Apr|Aug|Sept|Sep|Oct|Nov|Dec)\.(?=\s+\d)")
_MONTHS = {name[:3]: name for name in month_name if name}
HEADLINE_ID, DEK_ID = "headline", "dek"


class StoryError(ValueError):
    """There is no finished story to write a script from."""


def _full_months(text: str) -> str:
    return _SHORT_MONTH_RE.sub(lambda match: _MONTHS[match[1][:3]], text)


def story_recap(recap: Recap, article: Article) -> Recap:
    """``recap`` with the story's parts as its claims, in the story's order. ``recap`` holds the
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
    for section in article.sections:
        for paragraph in section.paragraphs:
            times = dict.fromkeys(said_at[i] for i in paragraph.claim_ids if i in said_at)
            # Every moment the paragraph cites, so the second reader is shown them all.
            said = ", ".join(times)
            body.append(part(f"p{len(body) + 1:02d}", paragraph.text, section.heading or "", said))
    return replace(recap, claims=(*top, *body), story_words=story_words(article))


def load_story(recap: Recap, story: Path) -> Recap:
    """:func:`story_recap` of a saved story, with the evidence saved beside it when there is any."""
    try:
        article = load_article(story)
    except (OSError, ValueError) as exc:
        raise StoryError(f"no finished story could be read, so there is no script: {exc}") from exc
    evidence = Path(story).with_name("story-recap.json")
    if evidence.is_file():
        try:
            recap = replace(recap, claims=load_recap(evidence).claims)
        except (OSError, ValueError):
            pass  # Only the times are lost; the second reader still searches the whole record.
    return story_recap(recap, article)
