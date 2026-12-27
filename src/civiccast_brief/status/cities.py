"""Read-only collectors for each city's weekly state, desk database and logs."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, cast
from urllib.parse import quote

from civiccast_brief.review import plain
from civiccast_brief.review.store import DID_NOT_RUN, SiteChange, _row_to_item
from civiccast_brief.station.runner import under_way
from civiccast_brief.status.log_parser import (
    LogSummary,
    ModelCall,
    log_started_at,
    parse_log_file,
)
from civiccast_brief.status.models import CITIES, city_folder_name, city_name
from civiccast_brief.weekly import on_site
from civiccast_brief.weekly.on_site import OnSite
from civiccast_brief.weekly.run import AUDIO_KEY, ROUNDUPS_KEY

_LOG_NAME = re.compile(r"^(publish-)?\d{4}-\d{2}-\d{2}_\d{4}\.log$")
_WEEKLY_LOG = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{4}\.log$")
#: The desk queues the site update a moment after it records the press.
JUST_PRESSED = timedelta(minutes=2)
_EMPTY_COUNTS: dict[str, int] = {"published": 0, "held": 0, "review": 0, "killed": 0}


def _dict(value: object) -> dict[str, Any]:
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def _list(value: object) -> list[Any]:
    return cast(list[Any], value) if isinstance(value, list) else []


def _float(value: object, default: float = 0.0) -> float:
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return default


def _int(value: object, default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return int(value)
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return default


def open_sqlite_readonly(path: str | Path) -> sqlite3.Connection:
    """Open a city database read-only without creating SQLite sidecar files.

    The live desk uses WAL mode.  When both WAL sidecars already exist, opening with
    ``mode=ro`` reads the current live state.  Otherwise ``immutable=1`` lets SQLite read
    the checked-in database without creating ``-wal`` or ``-shm`` files in the city folder.
    """
    db = Path(path)
    if not db.is_file():
        raise FileNotFoundError(db)
    resolved = db.resolve()
    uri_path = quote(resolved.as_posix(), safe="/:")
    wal = Path(f"{resolved}-wal")
    shm = Path(f"{resolved}-shm")
    mode = "ro" if wal.is_file() and shm.is_file() else "ro&immutable=1"
    conn = sqlite3.connect(f"file:{uri_path}?mode={mode}", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def _read_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def _moment(value: object) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment.astimezone() if moment.tzinfo is None else moment


def _date_text(value: object) -> str:
    text = str(value or "").strip()
    if len(text) >= 10 and text[4] == "-":
        return text[:10]
    # The desk stores "November 19, 2026", or for a roundup "December 7, 2026 and
    # December 14, 2026": the last date is the one that counts.
    for part in reversed(text.split(" and ")):
        try:
            return datetime.strptime(part.strip(), "%B %d, %Y").date().isoformat()
        except ValueError:
            continue
    return text


def _week_start(value: datetime) -> str:
    day = value.date() - timedelta(days=value.weekday())
    return day.isoformat()


def _find_city_dir(folder: Path, city: str) -> Path | None:
    cities = folder / "cities"
    if cities.is_dir():
        exact = cities / city
        if exact.is_dir():
            return exact
        try:
            for child in cities.iterdir():
                if child.is_dir() and child.name.lower() == city.lower():
                    return child
        except OSError:
            pass
    single = folder / "city"
    return single if single.is_dir() else None


def _city_config(folder: Path, city: str) -> dict[str, Any]:
    candidates: list[Path] = []
    city_dir = _find_city_dir(folder, city)
    if city_dir is not None:
        candidates.append(city_dir / "city.json")
    candidates.extend([folder / "cities" / city / "city.json", folder / "city.json"])
    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = _read_json(path)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            return cast(dict[str, Any], data)
    return {}


def city_site_url(folder: Path, city: str) -> tuple[str, str]:
    """Return (site URL, display name) from site.json/city.json, with the live fallback."""
    config = _city_config(folder, city)
    name = str(config.get("name") or city_name(city)).strip() or city_name(city)
    site_file = folder / "site.json"
    if site_file.is_file():
        try:
            site_data = _dict(_read_json(site_file))
            base_url = str(site_data.get("base_url") or "").strip()
            if base_url:
                return base_url, name
        except (OSError, ValueError):
            pass
    slug = str(config.get("slug") or city).strip() or city
    for key in ("site_url", "base_url"):
        value = str(config.get(key) or "").strip()
        if value:
            return value, name
    return f"https://{slug}.civiccastbrief.org", name


def find_city_folder(scratch: Path, city: str, *, now: datetime | None = None) -> Path:
    """The city's working folder, allowing weekly-longmont as a fixture alias."""
    del now
    preferred = scratch / city_folder_name(city)
    if preferred.exists() or city != "longmont":
        return preferred
    alias = scratch / "weekly-longmont"
    return alias if alias.exists() else preferred


def _state_data(folder: Path) -> dict[str, Any]:
    path = folder / "runs" / "weekly" / "weekly-state.json"
    if not path.is_file():
        return {}
    return _dict(_read_json(path))


def _latest_week_from(entries: dict[str, Any]) -> str:
    weeks: list[str] = []
    for entry in entries.values():
        week = _date_text(_dict(entry).get("week"))
        if week:
            weeks.append(week)
    return max(weeks) if weeks else ""


def _roundups_on(state: dict[str, Any]) -> bool:
    """Whether the city's last whole run made roundups. They are off by default, so what is left
    of an older one (its state entry, its log line, its desk items) is then no problem."""
    return state.get(ROUNDUPS_KEY) is True


def _audio_on(state: dict[str, Any]) -> bool:
    """Whether the city's last whole run made podcasts. While they are off, one that failed or is
    held from before is no problem."""
    return state.get(AUDIO_KEY) is True


def _state_summary(state: dict[str, Any]) -> dict[str, Any]:
    meetings = _dict(state.get("meetings"))
    roundups = _dict(state.get("roundups"))
    built = _dict(state.get("built"))

    latest_meeting_week = _latest_week_from(meetings)
    roundup_weeks = sorted(
        _date_text(key) for key, value in roundups.items() if key and _dict(value)
    )
    latest_roundup_week = roundup_weeks[-1] if roundup_weeks else ""
    latest_week = latest_meeting_week or latest_roundup_week

    week_entries: list[dict[str, Any]] = []
    for entry in meetings.values():
        entry_dict = _dict(entry)
        if entry_dict and _date_text(entry_dict.get("week")) == latest_week:
            week_entries.append(entry_dict)
    done_entries = [entry for entry in week_entries if str(entry.get("status") or "") == "done"]
    failed_meetings: list[dict[str, Any]] = []
    for key, entry in meetings.items():
        entry_dict = _dict(entry)
        if not entry_dict:
            continue
        if _date_text(entry_dict.get("week")) != latest_week:
            continue
        if str(entry_dict.get("status") or "") != "failed":
            continue
        if not _audio_on(state) and "article" in _list(entry_dict.get("done")):
            continue  # it has its story; only its podcast failed
        failed_meetings.append(
            {
                "key": str(key),
                "title": str(entry_dict.get("title") or key),
                "day": _date_text(entry_dict.get("day")),
                "error": str(entry_dict.get("error") or ""),
            }
        )

    roundup_entry = _dict(roundups.get(latest_week)) if latest_week else {}
    roundup_week = latest_week
    if roundup_entry:
        roundup_status = str(roundup_entry.get("status") or "pending")
    elif len(done_entries) >= 2:
        roundup_status = "pending"
    elif latest_roundup_week:
        roundup_entry = _dict(roundups.get(latest_roundup_week))
        roundup_week = latest_roundup_week
        roundup_status = str(roundup_entry.get("status") or "pending")
    else:
        roundup_status = "not_made" if week_entries else "none"

    roundup = {
        "week": roundup_week,
        "status": roundup_status,
        "error": str(roundup_entry.get("error") or ""),
        "meetings": len(_list(roundup_entry.get("meetings"))),
        "done": list(_list(roundup_entry.get("done"))),
    }
    if not _roundups_on(state):
        roundup = {"week": "", "status": "off", "error": "", "meetings": 0, "done": []}
    return {
        "latest_week": latest_week,
        "meetings_found": len(week_entries),
        "meetings_built": len(done_entries),
        "meetings_processed": sum(
            1 for entry in meetings.values() if str(_dict(entry).get("status") or "") == "done"
        ),
        "failed_meetings": failed_meetings,
        "roundup": roundup,
        "built_count": len(built),
        "available": bool(state),
    }


def _episode_files(folder: Path) -> list[dict[str, Any]]:
    """Approved episode JSON files from the weekly output, with a built-site fallback."""
    for candidate in (folder / "live" / "episodes", folder / "live" / "site" / "episodes"):
        if not candidate.is_dir():
            continue
        files = sorted(candidate.glob("*.json"))
        if not files:
            continue
        found: list[dict[str, Any]] = []
        for path in files:
            if path.name.lower() in ("city.json", "roster.json"):
                continue
            try:
                data = _dict(_read_json(path))
            except (OSError, ValueError):
                continue
            if data.get("approved") is not True:
                continue
            audio = _dict(data.get("audio"))
            seconds = max(0.0, _float(audio.get("duration_s")))
            found.append(
                {
                    "id": str(data.get("id") or path.stem),
                    "meeting_date": _date_text(data.get("meeting_date")),
                    "published": str(data.get("published") or data.get("meeting_date") or ""),
                    "seconds": seconds,
                }
            )
        return found
    return []


def _empty_desk() -> dict[str, Any]:
    return {
        "available": False,
        "counts": dict(_EMPTY_COUNTS),
        "last_episode_date": None,
        "roundup_item": None,
        "did_not_run": [],
        "review_older_than_3d": None,
        "review_items": [],
        "published_episodes": [],
    }


#: How long the dashboard reports a story that did not run, from the first time it was held.
DID_NOT_RUN_SHOWN_DAYS = 14


def _did_not_run(
    conn: sqlite3.Connection, now: datetime, roundups: bool, audio: bool
) -> tuple[list[dict[str, Any]], set[int]]:
    """Stories the weekly run holds because they still fail their checks: the ones to report,
    and every one's id. One an editor has since set aside, published or killed is neither."""
    out: list[dict[str, Any]] = []
    held: set[int] = set()
    for row in conn.execute(
        "SELECT i.id, i.title, i.updated_at,"
        " (SELECT h.note FROM history h WHERE h.item_id = i.id AND h.action = 'held'"
        "  ORDER BY h.id DESC LIMIT 1) AS note"
        " FROM items i WHERE i.status = 'held' AND (? OR i.meeting_id NOT LIKE 'roundup %')"
        " AND (? OR i.kind != 'episode') ORDER BY i.id",
        (roundups, audio),
    ):
        note = str(row["note"] or "")
        if note.startswith(DID_NOT_RUN):
            held.add(int(row["id"]))
            first = conn.execute(
                "SELECT at FROM history WHERE item_id = ? AND action = 'held' AND note LIKE ?"
                " ORDER BY id LIMIT 1",
                (row["id"], DID_NOT_RUN + "%"),
            ).fetchone()
            since = _moment(first["at"])
            if since is not None and now - since > timedelta(days=DID_NOT_RUN_SHOWN_DAYS):
                continue
            out.append(
                {
                    "id": int(row["id"]),
                    "title": str(row["title"]),
                    "reason": note.removeprefix(DID_NOT_RUN),
                    "updated_at": str(row["updated_at"] or ""),
                }
            )
    return out, held


def _not_on_site(conn: sqlite3.Connection, site: OnSite, now: datetime) -> list[dict[str, str]]:
    """The changes made on the desk that the public site does not show, and that nothing is working
    on: the update failed, its process died, or none ever started. The desk itself says the same
    of each item."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'site_changes'").fetchone():
        return []  # a desk from before the desk updated the site
    missing: list[dict[str, str]] = []
    busy = under_way(conn, now)
    for row in conn.execute("SELECT * FROM site_changes WHERE state != 'done' ORDER BY id"):
        change = SiteChange(**dict(row))
        found = conn.execute("SELECT * FROM items WHERE id = ?", (change.item_id,)).fetchone()
        if found is None:
            continue
        item = _row_to_item(found)
        pressed = _moment(item.updated_at)
        just_pressed = pressed is not None and now - pressed < JUST_PRESSED
        if change.state != "failed" and (busy or just_pressed):
            continue
        line = plain.site_line(change, item, site, going="")
        if line is not None and line.state == "failed":
            missing.append({"title": item.title, "reason": line.text})
    return missing


def _site_record(folder: Path, state: dict[str, Any]) -> tuple[OnSite, dict[str, Any] | None]:
    """What the public site holds, and the last deploy that worked as ``last_deploy`` has it. The
    desk's own deploys are in the city's state only, not in ``live/logs``."""
    logs = folder / "live" / "logs"
    try:
        last = on_site.deployed(state, logs)
        site = on_site.read(state, logs)
        if last is None:
            return site, None
        at = datetime.fromisoformat(last["at"]).astimezone()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return OnSite(), None
    return site, {"at": at.isoformat(), "ok": True, "exit_code": 0, "url": "", "log": ""}


def _later_deploy(
    one: dict[str, Any] | None, other: dict[str, Any] | None
) -> dict[str, Any] | None:
    if one is None or other is None:
        return one or other
    return max(one, other, key=lambda deploy: datetime.fromisoformat(deploy["at"]).timestamp())


def _desk_summary(
    db_path: Path,
    now: datetime,
    site: OnSite = OnSite(),  # noqa: B008 - a frozen value
    roundups: bool = True,
    audio: bool = True,
) -> dict[str, Any]:
    """What the desk holds. With ``roundups`` off, a roundup item is counted and not reported;
    with ``audio`` off, so is an episode."""
    if not db_path.is_file():
        return _empty_desk()
    conn = open_sqlite_readonly(db_path)
    try:
        counts = dict(_EMPTY_COUNTS)
        for row in conn.execute("SELECT status, COUNT(*) AS n FROM items GROUP BY status"):
            counts[str(row["status"])] = int(row["n"])
        published_episodes: list[str] = []
        for row in conn.execute(
            "SELECT published_at, meeting_date FROM items"
            " WHERE kind = 'episode' AND status = 'published'"
            " ORDER BY COALESCE(published_at, meeting_date) DESC"
        ):
            stamp = str(row["published_at"] or "") or str(row["meeting_date"] or "")
            if stamp:
                published_episodes.append(stamp)
        last_episode = None
        for row in conn.execute(
            "SELECT published_at, meeting_date FROM items"
            " WHERE kind = 'episode' AND status = 'published'"
            " ORDER BY published_at DESC LIMIT 1"
        ):
            last_episode = _date_text(row["published_at"] or row["meeting_date"]) or None
        roundup_item = None
        for row in conn.execute(
            "SELECT id, kind, title, status, meeting_date, updated_at FROM items"
            " WHERE ? AND meeting_id LIKE 'roundup %'"
            " ORDER BY COALESCE(updated_at, meeting_date) DESC, id DESC LIMIT 1",
            (roundups,),
        ):
            roundup_item = {
                "id": int(row["id"]),
                "kind": str(row["kind"]),
                "title": str(row["title"]),
                "status": str(row["status"]),
                "meeting_date": _date_text(row["meeting_date"]),
                "updated_at": str(row["updated_at"] or ""),
            }
        did_not_run, system_held = _did_not_run(conn, now, roundups, audio)
        if roundup_item is not None:
            roundup_item["system_held"] = roundup_item["id"] in system_held
        cutoff = now - timedelta(days=3)
        review_items: list[dict[str, Any]] = []
        for row in conn.execute(
            "SELECT id, title, kind, meeting_date, updated_at FROM items"
            " WHERE status = 'review' AND (? OR meeting_id NOT LIKE 'roundup %')"
            " AND (? OR kind != 'episode')",
            (roundups, audio),
        ):
            updated = _moment(row["updated_at"])
            if updated is not None and updated < cutoff:
                review_items.append(
                    {
                        "id": int(row["id"]),
                        "title": str(row["title"]),
                        "kind": str(row["kind"]),
                        "meeting_date": _date_text(row["meeting_date"]),
                        "updated_at": updated.isoformat(),
                    }
                )
        review_items.sort(key=lambda item: str(item["updated_at"]))
        review_old = None
        if review_items:
            review_old = {
                "count": len(review_items),
                "oldest_title": review_items[0]["title"],
                "oldest_since": review_items[0]["updated_at"],
            }
        return {
            "available": True,
            "counts": counts,
            "last_episode_date": last_episode,
            "roundup_item": roundup_item,
            "did_not_run": did_not_run,
            "review_older_than_3d": review_old,
            "review_items": review_items,
            "published_episodes": published_episodes,
            "off_site": _not_on_site(conn, site, now),
        }
    finally:
        conn.close()


class LogCache:
    """Cache parsed logs by mtime and size so a 60-second refresh is cheap."""

    def __init__(self) -> None:
        self._entries: dict[Path, tuple[tuple[int, int], LogSummary]] = {}

    def get(self, path: Path, now: datetime) -> LogSummary:
        try:
            stat = path.stat()
            key = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            return parse_log_file(path, now=now)
        cached = self._entries.get(path)
        if cached is not None and cached[0] == key:
            return cached[1]
        parsed = parse_log_file(path, now=now)
        self._entries[path] = (key, parsed)
        return parsed


def _safe_log_started(path: Path, fallback: datetime) -> datetime:
    try:
        return log_started_at(path)
    except OSError:
        return fallback


def _stopped(run: LogSummary, now: datetime) -> bool:
    """Whether a run that never said how it ended can no longer be going."""
    started = run.started_at
    return run.run_exit_code is None and (started is None or now - started >= timedelta(hours=20))


def _log_summary(folder: Path, city: str, now: datetime, cache: LogCache) -> dict[str, Any]:
    logs_dir = folder / "live" / "logs"
    if not logs_dir.is_dir():
        return {
            "available": False,
            "last_run": None,
            "last_deploy": None,
            "events": [],
            "model_calls": [],
        }
    files = sorted(
        (path for path in logs_dir.iterdir() if path.is_file() and _LOG_NAME.match(path.name)),
        key=lambda path: _safe_log_started(path, now),
    )
    summaries = [(path, cache.get(path, now)) for path in files]
    weekly = [(path, item) for path, item in summaries if _WEEKLY_LOG.match(path.name)]
    newest = weekly[-1][1] if weekly else (summaries[-1][1] if summaries else None)
    if newest is not None and _stopped(newest, now) and summaries[-1][1].run_exit_code == 0:
        newest = summaries[-1][1]  # a publish that worked came after it
    last_run = None
    if newest is not None:
        code = newest.run_exit_code
        if code is not None:
            status = "ok" if code == 0 else "failed"
        else:
            status = "unknown" if _stopped(newest, now) else "running"
        last_run = {
            "started_at": newest.started_at.isoformat() if newest.started_at else None,
            "finished_at": newest.finished_at.isoformat() if newest.finished_at else None,
            "status": status,
            "exit_code": code,
            "roundup_status": newest.roundup_status,
            "roundup_detail": newest.roundup_detail,
            "check_result": newest.check_result,
            "check_failures": list(newest.check_failures),
            "check_evidence": newest.check_evidence,
            "meeting_failures": list(newest.meeting_failures),
            "meeting_evidence": newest.meeting_evidence,
            "source_problems": list(newest.source_problems),
            "partial_problems": list(newest.partial_problems),
            "document_problems": list(newest.document_problems),
            "audio_problems": list(newest.audio_problems),
            "traceback": newest.traceback,
            "log": str(newest.path or ""),
        }
    last_deploy = None
    for path, item in reversed(summaries):
        if item.deploy_exit_code is None and not item.deploy_url:
            continue
        deploy_at = item.finished_at or item.started_at or _safe_log_started(path, now)
        code = item.deploy_exit_code
        last_deploy = {
            "at": deploy_at.isoformat(),
            "ok": code in (None, 0),
            "exit_code": code,
            "url": item.deploy_url,
            "log": str(path),
        }
        break
    recent = now - timedelta(days=7)
    usage = now - timedelta(days=30)
    events: list[dict[str, Any]] = []
    model_calls: list[ModelCall] = []
    for path, item in summaries:
        started = item.started_at or _safe_log_started(path, now)
        if started >= recent:
            for event in item.events:
                events.append(
                    {
                        "at": event.at.isoformat(),
                        "kind": event.kind,
                        "ok": event.ok,
                        "label": f"{city_name(city)}: {event.label}",
                        "city": city,
                        "detail": event.detail,
                    }
                )
        if started >= usage:
            model_calls.extend(item.model_calls)
    return {
        "available": True,
        "last_run": last_run,
        "last_deploy": last_deploy,
        "events": events,
        "model_calls": model_calls,
    }


@dataclass
class CityData:
    slug: str
    name: str
    folder: str
    folder_exists: bool
    site_url: str
    available: bool
    error: str = ""
    last_run: dict[str, Any] | None = None
    next_run: dict[str, Any] | None = None
    latest_week: str = ""
    meetings_found: int = 0
    meetings_built: int = 0
    meetings_processed: int = 0
    items: dict[str, int] = field(default_factory=dict[str, int])
    roundup: dict[str, Any] = field(default_factory=dict[str, Any])
    last_deploy: dict[str, Any] | None = None
    site: dict[str, Any] = field(default_factory=dict[str, Any])
    last_episode_date: str | None = None
    audio_seconds: float = 0.0
    published_episodes: list[str] = field(default_factory=list[str])
    review_older_than_3d: dict[str, Any] | None = None
    roundup_item: dict[str, Any] | None = None
    did_not_run: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    #: Changes made on the desk that the public site does not show: {"title", "reason"}.
    off_site: list[dict[str, str]] = field(default_factory=list[dict[str, str]])
    failed_meetings: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    desk_available: bool = False
    desk_error: str = ""
    logs_error: str = ""
    review_items: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])

    def public_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "name": self.name,
            "folder": self.folder,
            "folder_exists": self.folder_exists,
            "site_url": self.site_url,
            "available": self.available,
            "error": self.error,
            "last_run": self.last_run,
            "next_run": self.next_run,
            "latest_week": self.latest_week,
            "meetings_found": self.meetings_found,
            "meetings_built": self.meetings_built,
            "meetings_processed": self.meetings_processed,
            "items": {
                "published": _int(self.items.get("published")),
                "held": _int(self.items.get("held")),
                "review": _int(self.items.get("review")),
                "killed": _int(self.items.get("killed")),
            },
            "roundup": self.roundup,
            "roundup_item": self.roundup_item,
            "did_not_run": self.did_not_run,
            "off_site": self.off_site,
            "last_deploy": self.last_deploy,
            "site": self.site,
            "last_episode_date": self.last_episode_date,
            "audio_minutes": round(self.audio_seconds / 60.0, 1),
            "desk_available": self.desk_available,
            "desk_error": self.desk_error,
            "logs_error": self.logs_error,
        }


@dataclass
class CitiesCollection:
    available: bool
    cities: list[CityData]
    events: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    model_calls: list[ModelCall] = field(default_factory=list[ModelCall])
    error: str = ""


def collect_cities(
    scratch: Path,
    *,
    now: datetime | None = None,
    cities: tuple[str, ...] = CITIES,
    log_cache: LogCache | None = None,
) -> CitiesCollection:
    """Read all city folders without writing any city file or database."""
    current = (now or datetime.now().astimezone()).astimezone()
    cache = log_cache or LogCache()
    collected: list[CityData] = []
    events: list[dict[str, Any]] = []
    calls: list[ModelCall] = []
    for slug in cities:
        folder = find_city_folder(scratch, slug)
        display = city_name(slug)
        item = CityData(
            slug=slug,
            name=display,
            folder=str(folder),
            folder_exists=folder.is_dir(),
            site_url="",
            available=False,
        )
        try:
            if not folder.is_dir():
                item.error = "run folder not found"
                collected.append(item)
                continue
            site_url, configured_name = city_site_url(folder, slug)
            item.site_url = site_url
            item.name = configured_name or display
            state = _state_data(folder)
            roundups = _roundups_on(state)
            state_summary = _state_summary(state)
            item.available = bool(state_summary.get("available") or folder.is_dir())
            item.latest_week = str(state_summary.get("latest_week") or "")
            item.meetings_found = _int(state_summary.get("meetings_found"))
            item.meetings_built = _int(state_summary.get("meetings_built"))
            item.meetings_processed = _int(state_summary.get("meetings_processed"))
            item.roundup = _dict(state_summary.get("roundup"))
            item.failed_meetings = _list(state_summary.get("failed_meetings"))
            site, recorded_deploy = _site_record(folder, state)
            try:
                desk = _desk_summary(folder / "desk.db", current, site, roundups, _audio_on(state))
            except (OSError, sqlite3.Error, ValueError, TypeError) as exc:
                desk = _empty_desk()
                item.desk_error = f"{type(exc).__name__}: {exc}"
            item.desk_available = bool(desk.get("available"))
            item.items = dict(_dict(desk.get("counts")))
            item.last_episode_date = cast(str | None, desk.get("last_episode_date"))
            item.roundup_item = cast(dict[str, Any] | None, desk.get("roundup_item"))
            item.did_not_run = cast(list[dict[str, Any]], _list(desk.get("did_not_run")))
            item.off_site = cast(list[dict[str, str]], _list(desk.get("off_site")))
            item.review_older_than_3d = cast(
                dict[str, Any] | None, desk.get("review_older_than_3d")
            )
            item.review_items = [
                cast(dict[str, Any], value)
                for value in _list(desk.get("review_items"))
                if isinstance(value, dict)
            ]
            item.published_episodes = [
                str(value) for value in _list(desk.get("published_episodes")) if value
            ]
            try:
                episodes = _episode_files(folder)
            except (OSError, ValueError, TypeError):
                episodes = []
            item.audio_seconds = sum(_float(episode.get("seconds")) for episode in episodes)
            if not item.last_episode_date and episodes:
                dated = [_date_text(episode.get("meeting_date")) for episode in episodes]
                item.last_episode_date = max((d for d in dated if d), default=None)
            if not item.published_episodes:
                item.published_episodes = [
                    str(episode.get("published") or "")
                    for episode in episodes
                    if episode.get("published")
                ]
            try:
                logs = _log_summary(folder, slug, current, cache)
            except (OSError, ValueError, TypeError) as exc:
                logs = {"available": False, "last_run": None, "last_deploy": None}
                item.logs_error = f"{type(exc).__name__}: {exc}"
            item.last_run = cast(dict[str, Any] | None, logs.get("last_run"))
            if item.last_run is not None and not roundups:
                item.last_run.update(roundup_status="off", roundup_detail="")
            item.last_deploy = _later_deploy(
                cast(dict[str, Any] | None, logs.get("last_deploy")), recorded_deploy
            )
            events.extend(cast(list[dict[str, Any]], logs.get("events") or []))
            calls.extend(cast(list[ModelCall], logs.get("model_calls") or []))
        except Exception as exc:  # noqa: BLE001 - one city must not break the page
            item.available = False
            item.error = f"{type(exc).__name__}: {exc}"
            if not item.site_url:
                try:
                    item.site_url, _ = city_site_url(folder, slug)
                except (OSError, ValueError):
                    pass
        collected.append(item)
    return CitiesCollection(
        available=any(city.available for city in collected),
        cities=collected,
        events=events,
        model_calls=calls,
    )


def aggregate_output(cities: list[CityData], *, now: datetime) -> dict[str, Any]:
    """Build the eight-week episode chart and per-city output totals."""
    current_week = datetime.fromisoformat(_week_start(now)).astimezone()
    weeks: list[dict[str, Any]] = []
    for offset in range(7, -1, -1):
        start = current_week - timedelta(days=7 * offset)
        weeks.append(
            {
                "week_start": start.date().isoformat(),
                "label": start.strftime("%b %d"),
                "episodes": 0,
            }
        )
    week_index = {str(week["week_start"]): week for week in weeks}
    city_totals: list[dict[str, Any]] = []
    for city in cities:
        published_episodes = 0
        for stamp in city.published_episodes:
            parsed = _moment(stamp)
            if parsed is None:
                continue
            published_episodes += 1
            key = _week_start(parsed)
            if key in week_index:
                week_index[key]["episodes"] = _int(week_index[key].get("episodes")) + 1
        city_totals.append(
            {
                "slug": city.slug,
                "name": city.name,
                "episodes": published_episodes,
                "published_items": _int(city.items.get("published")),
                "held_items": _int(city.items.get("held")),
                "review_items": _int(city.items.get("review")),
                "meetings_processed": city.meetings_processed,
                "audio_minutes": round(city.audio_seconds / 60.0, 1),
                "available": city.available,
            }
        )
    return {
        "available": True,
        "weeks": weeks,
        "cities": city_totals,
        "meetings_processed": sum(c.meetings_processed for c in cities),
        "audio_minutes": round(sum(c.audio_seconds for c in cities) / 60.0, 1),
        "episodes_published": sum(_int(week["episodes"]) for week in weeks),
    }
