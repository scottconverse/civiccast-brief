"""One holder at a time, across processes: a byte lock on a small file.

The OS frees the lock when its holder ends, however it ends, so a crashed or stopped run never
blocks the next one.
"""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Callable, Iterator
from pathlib import Path

DEFAULT_POLL_S = 5.0


def _try_lock(fd: int) -> bool:
    """Take the lock without waiting; False when another holder has it."""
    if os.name == "nt":
        import msvcrt

        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _unlock(fd: int) -> None:
    if os.name == "nt":
        import msvcrt

        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
    else:
        import fcntl

        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)


@contextlib.contextmanager
def held(
    path: Path,
    *,
    who: str,
    waiting: str,
    say: Callable[[str], None] = print,
    poll_s: float = DEFAULT_POLL_S,
) -> Iterator[None]:
    """Hold the lock on ``path``, waiting for another holder first.

    ``waiting`` is said once when there is a wait, and then how long ``who`` waited."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+b")  # noqa: SIM115 - the handle is the lock; closed below
    try:
        fd = handle.fileno()
        if os.name == "nt" and os.fstat(fd).st_size == 0:
            # Windows locks a byte in the file; an empty file has none at position 0.
            handle.write(b"\0")
            handle.flush()
        waited_from: float | None = None
        while not _try_lock(fd):
            if waited_from is None:
                say(waiting)
                waited_from = time.monotonic()
            time.sleep(poll_s)
        if waited_from is not None:
            say(f"{who}: waited {time.monotonic() - waited_from:.0f} s")
        try:
            yield
        finally:
            _unlock(fd)
    finally:
        handle.close()
