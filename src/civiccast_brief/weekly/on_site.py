"""What the public site holds now: the text of each item in the last build that was deployed.

The desk's own update records it right after its deploy (``on_site`` in ``weekly-state.json``).
The city scripts deploy in PowerShell after the weekly run's Python has ended, so that run can only
record what it handed over (``handed_items``); the script's log then says whether the deploy worked.
Nothing here is a verdict that can age: the desk compares it with each item when a page is shown.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from civiccast_brief.site.live_check import log_start

#: How a takedown that left only the media behind is said, by the update and by the desk.
AUDIO_LEFT: Final = "the page is down, but its audio is still online"
DEPLOYED: Final = re.compile(r"deploy exit code 0\b")


@dataclass(frozen=True)
class OnSite:
    """``items`` is None when no deploy was ever recorded for the city."""

    items: Mapping[str, str] | None = None
    #: Meetings whose episode is off the site but whose media readers can still open.
    media_left: frozenset[str] = frozenset()


def key(kind: str, meeting_id: str) -> str:
    return f"{kind}:{meeting_id}"


def deployed(data: Mapping[str, Any], logs: Path) -> dict[str, Any] | None:
    """``{"at": time, "items": {key: content hash}}`` of the last deploy that worked, or None."""
    recorded: dict[str, Any] | None = data.get("on_site")
    handed_over = data.get("handed_over")
    items = data.get("handed_items")
    if handed_over is None or items is None:
        return recorded
    at = datetime.fromisoformat(handed_over)
    if recorded is not None and datetime.fromisoformat(recorded["at"]) >= at:
        return recorded
    return {"at": handed_over, "items": items} if _script_deployed(logs, at) else recorded


def _script_deployed(logs: Path, handed_over: datetime) -> bool:
    """A script that was running at the hand-over wrote afterwards that its deploy worked."""
    for log in logs.glob("*.log"):
        written = datetime.fromtimestamp(log.stat().st_mtime, tz=UTC)
        if log_start(log) <= handed_over <= written and DEPLOYED.search(
            log.read_text(encoding="utf-8", errors="replace").lower()
        ):
            return True
    return False


def read(data: Mapping[str, Any], logs: Path) -> OnSite:
    last = deployed(data, logs)
    off = set(data.get("media_off", []))
    left = {meeting for meeting, names in data.get("names", {}).items() if off & set(names)}
    return OnSite(last["items"] if last else None, frozenset(left))
