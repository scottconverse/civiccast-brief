"""Read the nightly backup's visible state and retained folder sizes."""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

_DATE_FOLDER = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_FINISH = re.compile(
    r"=== Backup finish (?P<at>\d{4}-\d{2}-\d{2} \d{2}:\d{2}) : (?P<status>OK|FAIL) ==="
)
_TOTAL = re.compile(r"TOTAL (?P<mb>\d+(?:\.\d+)?) MB")
RETENTION_DAYS = 30


class SizeCache:
    """Cache immutable backup folder sizes by directory mtime."""

    def __init__(self) -> None:
        self._sizes: dict[Path, tuple[int, int]] = {}

    def size(self, path: Path, *, fresh: bool = False) -> int:
        if not fresh:
            try:
                stat = path.stat()
                cached = self._sizes.get(path)
                if cached is not None and cached[0] == stat.st_mtime_ns:
                    return cached[1]
            except OSError:
                return 0
        total = 0
        stack = [path]
        while stack:
            folder = stack.pop()
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                stack.append(Path(entry.path))
                            elif entry.is_file(follow_symlinks=False):
                                total += entry.stat(follow_symlinks=False).st_size
                        except OSError:
                            continue
            except OSError:
                continue
        try:
            self._sizes[path] = (path.stat().st_mtime_ns, total)
        except OSError:
            pass
        return total


def _parse_result_line(text: str) -> dict[str, Any] | None:
    parts = " ".join(text.strip().splitlines()[:1]).split(maxsplit=3)
    if len(parts) < 3 or parts[0].upper() not in ("OK", "FAIL"):
        return None
    try:
        at = datetime.strptime(f"{parts[1]} {parts[2]}", "%Y-%m-%d %H:%M").astimezone()
    except ValueError:
        return None
    status = parts[0].upper()
    rest = parts[3].strip() if len(parts) > 3 else ""
    total_mb: float | None = None
    reason = ""
    if status == "OK":
        try:
            total_mb = float(rest.split()[0]) if rest else None
        except ValueError:
            total_mb = None
        if rest and total_mb is None:
            reason = rest
    else:
        reason = rest
    return {
        "status": status,
        "at": at.isoformat(),
        "total_mb": total_mb,
        "reason": reason,
        "raw": text.strip(),
    }


def _last_from_log(path: Path) -> dict[str, Any] | None:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()[-400:]
    except OSError:
        return None
    finish: re.Match[str] | None = None
    total_mb: float | None = None
    for line in lines:
        match = _FINISH.search(line)
        if match is not None:
            finish = match
        total = _TOTAL.search(line)
        if total is not None:
            try:
                total_mb = float(total["mb"])
            except ValueError:
                pass
    if finish is None:
        return None
    try:
        at = datetime.strptime(finish["at"], "%Y-%m-%d %H:%M").astimezone()
    except ValueError:
        return None
    status = finish["status"].upper()
    return {
        "status": status,
        "at": at.isoformat(),
        "total_mb": total_mb if status == "OK" else None,
        "reason": "" if status == "OK" else "backup log reports FAIL",
        "raw": finish.group(0),
    }


def collect_backups(
    backups: Path,
    *,
    now: datetime | None = None,
    size_cache: SizeCache | None = None,
) -> dict[str, Any]:
    """Read last-result.txt, backup.log and daily folders; never writes anything."""
    current = (now or datetime.now().astimezone()).astimezone()
    cache = size_cache or SizeCache()
    result: dict[str, Any] = {
        "available": False,
        "path": str(backups),
        "last_result": None,
        "age_hours": None,
        "days_kept": 0,
        "retention_days": RETENTION_DAYS,
        "folders": [],
        "total_bytes": 0,
        "total_gb": 0.0,
        "error": "",
    }
    if not backups.is_dir():
        result["error"] = "backup folder not found"
        return result
    result["available"] = True
    last = None
    result_file = backups / "last-result.txt"
    if result_file.is_file():
        try:
            last = _parse_result_line(result_file.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            last = None
    if last is None:
        last = _last_from_log(backups / "backup.log")
    if last is not None:
        result["last_result"] = last
        at = datetime.fromisoformat(str(last["at"])).astimezone()
        result["age_hours"] = round(max(0.0, (current - at).total_seconds() / 3600.0), 2)
    daily = backups / "daily"
    folders: list[dict[str, Any]] = []
    total = 0
    if daily.is_dir():
        dated = sorted(
            (path for path in daily.iterdir() if path.is_dir() and _DATE_FOLDER.match(path.name)),
            key=lambda path: path.name,
            reverse=True,
        )
        for folder in dated:
            fresh = folder.name == current.date().isoformat()
            size = cache.size(folder, fresh=fresh)
            total += size
            folders.append(
                {
                    "date": folder.name,
                    "size_bytes": size,
                    "size_mb": round(size / (1024 * 1024), 2),
                }
            )
    result["folders"] = folders
    result["days_kept"] = len(folders)
    result["total_bytes"] = total
    result["total_gb"] = round(total / (1024 * 1024 * 1024), 2)
    return result
