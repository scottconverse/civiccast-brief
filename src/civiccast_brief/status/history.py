"""The dashboard's own SQLite history file for 24-hour machine sparklines."""

from __future__ import annotations

import os
import sqlite3
import sys
import threading
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final

RETENTION_DAYS: Final = 30
METRICS: Final[tuple[str, ...]] = (
    "cpu",
    "ram",
    "gpu_util",
    "vram",
    "gpu_temp",
    "disk_c",
    "disk_f",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
    at TEXT PRIMARY KEY,
    cpu REAL,
    ram REAL,
    gpu_util REAL,
    vram REAL,
    gpu_temp REAL,
    disk_c REAL,
    disk_f REAL
)
"""
_INDEX = "CREATE INDEX IF NOT EXISTS samples_at ON samples(at)"


def default_history_path() -> Path:
    """``%LOCALAPPDATA%\\CivicCastBrief\\status\\history.db`` on Windows."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Local"
    else:
        base = os.environ.get("XDG_STATE_HOME")
        root = Path(base) if base else Path.home() / ".local" / "state"
    return root / "CivicCastBrief" / "status" / "history.db"


class HistoryStore:
    """Append one metric sample per collector refresh and keep 30 days."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else default_history_path()
        self._lock = threading.Lock()

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def ensure(self) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            self.ensure_locked(conn)

    def append(self, values: dict[str, float | None], *, at: datetime | None = None) -> None:
        base = (at or datetime.now().astimezone()).astimezone()
        moment = base.isoformat(timespec="seconds")
        cutoff = (base - timedelta(days=RETENTION_DAYS)).isoformat(timespec="seconds")
        row = [values.get(metric) for metric in METRICS]
        with self._lock, closing(self._connect()) as conn, conn:
            self.ensure_locked(conn)
            conn.execute(
                "INSERT OR REPLACE INTO samples"
                " (at, cpu, ram, gpu_util, vram, gpu_temp, disk_c, disk_f)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (moment, *row),
            )
            conn.execute("DELETE FROM samples WHERE at < ?", (cutoff,))

    def ensure_locked(self, conn: sqlite3.Connection) -> None:
        conn.execute(_SCHEMA)
        conn.execute(_INDEX)

    def series(
        self, *, hours: int = 24, now: datetime | None = None
    ) -> dict[str, list[dict[str, object]]]:
        """Return a series for each metric, oldest first, with null gaps preserved."""
        end = (now or datetime.now().astimezone()).astimezone()
        start = end - timedelta(hours=hours)
        output: dict[str, list[dict[str, object]]] = {metric: [] for metric in METRICS}
        if not self.path.is_file():
            return output
        try:
            with self._lock, closing(self._connect()) as conn:
                # A previous version or a concurrent writer may not have created the table yet.
                exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='samples'"
                ).fetchone()
                if exists is None:
                    return output
                rows = conn.execute(
                    "SELECT at, cpu, ram, gpu_util, vram, gpu_temp, disk_c, disk_f"
                    " FROM samples WHERE at >= ? ORDER BY at ASC",
                    (start.isoformat(timespec="seconds"),),
                ).fetchall()
        except (OSError, sqlite3.Error):
            return output
        for row in rows:
            at = str(row["at"])
            for metric in METRICS:
                output[metric].append({"t": at, "v": row[metric]})
        return output
