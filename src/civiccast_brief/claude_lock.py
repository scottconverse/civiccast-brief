"""One Claude run at a time on this PC.

Each city's weekly run is its own process, and every run that writes a story calls
``claude -p`` on the same subscription. Two runs in the same hours therefore share one
5-hour limit and one of them fails with "You've hit your 5-hour limit" (Boulder and
Louisville, Nov 26). ``claude_turn`` takes a lock on a file beside the other CivicCast
Brief state for the length of one ``claude -p`` call, so a second run waits its turn.

The lock is a byte-locked file, so the OS frees it if the process dies. A hung run is stopped at
its own time limit (45 minutes at most) with everything it started, which frees the lock too.
The wait itself has no time limit: a turn always ends, and giving up would fail a meeting, and use
up one of its few attempts, only because another city was busy.

Only the batch weekly run takes turns: it sets ``CIVICCAST_CLAUDE_TURNS`` to ``"1"``
before it starts. Every other caller (a desk button, the sign-in check) runs at once.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable, Iterator
from pathlib import Path

from civiccast_brief.file_lock import DEFAULT_POLL_S, held

#: Set to ``"1"`` by the batch weekly run; only then does a call take a turn.
TURNS_ENV = "CIVICCAST_CLAUDE_TURNS"
#: Said once, when the turn has to wait for another run.
WAITING_LINE = "claude: waiting for another Claude run on this PC to finish"


def lock_path() -> Path:
    """``$CIVICCAST_CLAUDE_LOCK``, else the per-user state folder's ``claude.lock``."""
    configured = os.environ.get("CIVICCAST_CLAUDE_LOCK", "").strip()
    if configured:
        return Path(configured)
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "CivicCastBrief" / "claude.lock"
    return Path.home() / ".cache" / "civiccast-brief" / "claude.lock"


@contextlib.contextmanager
def claude_turn(
    *, say: Callable[[str], None] = print, poll_s: float = DEFAULT_POLL_S
) -> Iterator[None]:
    """Hold the PC's Claude lock for one ``claude -p`` call, waiting for another run.

    Takes a turn only when ``CIVICCAST_CLAUDE_TURNS`` is ``"1"`` (the batch weekly run);
    every other caller runs at once and touches no file.
    """
    if os.environ.get(TURNS_ENV) != "1":
        yield
        return
    with held(lock_path(), who="claude", waiting=WAITING_LINE, say=say, poll_s=poll_s):
        yield
