"""The story rows the hub's lists share, and the presses made on them.

Both the hub's pages and a city's Items page (in hub mode) draw their rows from here, with the
macros in ``templates/_story_row.html``. Every press goes through :func:`run_batch`, which uses
each city's own desk, so a press on a list does exactly what the same press on the story does.
"""

from __future__ import annotations

import logging
import re
import secrets
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Final
from urllib.parse import urlencode

from civiccast_brief.review.plain import SiteLine
from civiccast_brief.review.store import DeskItem, HistoryEntry, ReviewError

logger = logging.getLogger(__name__)

#: Rows on a Held, Published or Killed page before Show more.
PAGE_SIZE: Final = 200

#: The Held tabs after All, in the order their sections are shown.
HELD_TABS: Final = (("did_not_run", "Did not run"), ("held", "Held"), ("old_story", "Old stories"))

#: Each press and the states a story can be in when it is made.
ALLOWED_FROM: Final = {
    "publish": ("review", "held"),
    "hold": ("review",),
    "kill": ("review", "held", "published"),
    "unpublish": ("published",),
}

#: The buttons on a row, by the story's state.
ROW_ACTIONS: Final = {
    "review": ("publish", "hold", "kill"),
    "held": ("publish", "kill"),
    "published": ("unpublish", "kill"),
    "killed": (),
}

PAST: Final = {
    "publish": "Published",
    "hold": "Held",
    "kill": "Killed",
    "unpublish": "Unpublished",
}

_STATE_WORDS: Final = {
    "review": "waiting for review",
    "held": "held",
    "published": "published",
    "killed": "killed",
}

_PICK: Final = re.compile(
    r"^([a-z0-9_-]+):([0-9]{1,18}):(review|held|published|killed):([0-9a-f]{16})$"
)


@dataclass
class ListRow:
    """One story on a list, with the links that row needs."""

    slug: str
    city: str
    item: DeskItem
    held_entry: HistoryEntry | None = None
    #: Where the story's last press stands on the public site, when it has one.
    site: SiteLine | None = None
    #: How a press on it reaches readers (``DeskApp.reach``).
    reach: str = "weekly"
    open: bool = False
    read_url: str = ""
    close_url: str = ""

    @property
    def key(self) -> str:
        return f"{self.slug}:{self.item.id}"

    @property
    def anchor(self) -> str:
        return f"row-{self.slug}-{self.item.id}"

    @property
    def pick(self) -> str:
        return f"{self.key}:{self.item.status}:{self.item.content_hash[:16]}"

    @property
    def headline(self) -> str:
        return self.item.headline or self.item.title

    @property
    def actions(self) -> tuple[str, ...]:
        return ROW_ACTIONS[self.item.status]

    @property
    def edit_url(self) -> str:
        return f"/c/{self.slug}/items/{self.item.id}?edit=1#edit-text"


def link_rows(rows: Sequence[ListRow], path: str, params: dict[str, Any], read: str) -> None:
    """Give each row its Read and Close links, and open the one ``read`` names, if any."""
    kept = {key: value for key, value in params.items() if value}
    query = urlencode(kept)
    base = f"{path}?{query}" if query else path
    for row in rows:
        row.open = row.key == read
        row.read_url = f"{path}?{urlencode({**kept, 'read': row.key})}#{row.anchor}"
        row.close_url = f"{base}#{row.anchor}"


def city_rows(slug: str, city: str, desk: Any) -> dict[str, list[ListRow]]:
    """A city Items page's three lists, in the order that page shows them."""
    store = desk.store
    lines = desk.site_lines()
    everything = store.list_items()
    out: dict[str, list[ListRow]] = {}
    for status in ("review", "held", "published"):
        out[status] = []
        for item in everything:
            if item.status != status:
                continue
            history = store.history(item.id) if status == "held" else []
            entry = history[0] if history else None
            out[status].append(ListRow(slug, city, item, entry, lines.get(item.id), desk.reach))
    return out


def next_anchor(before: Sequence[ListRow], after: Sequence[ListRow], picks: Sequence[str]) -> str:
    """The row to land on after a press: the first pressed row if it is still where it was,
    else the next row that is, else the one before it. Empty when there is none."""
    keys = {pick.rsplit(":", 2)[0] for pick in picks}
    start = next((number for number, row in enumerate(before) if row.key in keys), None)
    if start is None:
        return ""
    stayed = {(row.key, row.item.status) for row in after}
    for row in [*before[start:], *reversed(before[:start])]:
        if (row.key, row.item.status) in stayed:
            return row.anchor
    return ""


@dataclass
class Outcome:
    """What one press did: the headlines it changed, and why each other story was left."""

    action: str
    done: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    nothing_ticked: bool = False
    #: The press started a site update.
    updating: bool = False
    #: Cities whose site follows with their next weekly run, and those it cannot follow for now.
    weekly: list[str] = field(default_factory=list)
    stuck: list[str] = field(default_factory=list)

    @property
    def message(self) -> str:
        if len(self.done) == 1 and not self.failed:
            return f"{PAST[self.action]}: {self.done[0].rstrip('.')}."
        if not self.done:
            return ""
        noun = "story" if len(self.done) == 1 else "stories"
        return f"{PAST[self.action]} {len(self.done)} {noun}."


def run_batch(desk_for: Callable[[str], Any | None], action: str, picks: Sequence[str]) -> Outcome:
    """Do one press on every picked story, each through its own city's desk.

    ``picks`` are ``slug:id:shown_status:shown_text_hash``. A story whose state or text is no
    longer what the page showed is left alone. One story's failure is its own; the rest still go through. Each city
    whose public pages changed is told once, after the batch.
    """
    outcome = Outcome(action, nothing_ticked=not picks)
    changed: dict[str, Any] = {}
    for pick in dict.fromkeys(picks):
        match = _PICK.match(pick)
        if match is None:
            outcome.failed.append("One ticked row could not be read. Reload the page.")
            continue
        slug, item_id, shown = match[1], int(match[2]), match[3]
        name = f"Story {item_id} in {slug}"
        try:
            desk = desk_for(slug)
            if desk is None:
                outcome.failed.append(f"{name}: that city is not in this desk.")
                continue
            item = desk.store.get_item(item_id)
            if item is None:
                outcome.failed.append(f"{name}: it is not on the desk.")
                continue
            name = item.headline or item.title
            if item.status != shown:
                outcome.failed.append(
                    f"{name}: it changed after this page was shown (it is now "
                    f"{_STATE_WORDS[item.status]}). Nothing was changed."
                )
                continue
            if action == "publish" and item.content_hash[:16] != match[4]:
                outcome.failed.append(
                    f"{name}: its text changed after this page was shown. Read it again. "
                    "Nothing was changed."
                )
                continue
            if item.status not in ALLOWED_FROM[action]:
                outcome.failed.append(
                    f"{name}: it is {_STATE_WORDS[item.status]}, so it cannot be "
                    f"{PAST[action].lower()}. Nothing was changed."
                )
                continue
            desk.run_action(action, item, {"hash": item.content_hash})
            if desk.changes_site(item):
                changed[slug] = desk
            outcome.done.append(name)
        except ReviewError as exc:
            outcome.failed.append(f"{name}: {exc}")
        except Exception:
            logger.exception("%s failed for %s", action, pick)
            outcome.failed.append(f"{name}: the desk could not do this. The server log has why.")
    for slug, desk in changed.items():
        try:
            if desk.on_public_change is not None:
                desk.on_public_change()
            reach = desk.reach
            if reach == "now":
                outcome.updating = True
            else:
                (outcome.weekly if reach == "weekly" else outcome.stuck).append(desk.city_name)
        except Exception:
            logger.exception("could not queue the website update for %s", slug)
            outcome.failed.append(f"The website update for {slug} could not be queued.")
    return outcome


class Flashes:
    """What recent presses did, kept here so no headline or reason goes in a URL."""

    def __init__(self, keep: int = 50) -> None:
        self._keep = keep
        self._kept: OrderedDict[str, Outcome] = OrderedDict()

    def put(self, outcome: Outcome) -> str:
        key = secrets.token_urlsafe(8)
        self._kept[key] = outcome
        while len(self._kept) > self._keep:
            self._kept.popitem(last=False)
        return key

    def get(self, key: str) -> Outcome | None:
        return self._kept.get(key)
