"""Collect, cache and publish the full dashboard snapshot."""

from __future__ import annotations

import copy
import logging
import os
import socket
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, cast

import httpx

from civiccast_brief.status import audience as audience_collector
from civiccast_brief.status import backups as backups_collector
from civiccast_brief.status import cities as cities_collector
from civiccast_brief.status import problems as problems_collector
from civiccast_brief.status import summary as summary_collector
from civiccast_brief.status.history import HistoryStore
from civiccast_brief.status.machine import MachineCollector
from civiccast_brief.status.models import CITIES, city_name
from civiccast_brief.status.tasks import (
    TaskInfo,
    next_scheduled_run,
    next_scheduled_run_note,
    read_tasks,
)

logger = logging.getLogger(__name__)

SiteProbe = Callable[[str], object]
DeskProbe = Callable[[str], object]
TaskReader = Callable[[], object]
BackupReader = Callable[[], object]
AudienceReader = Callable[[list[dict[str, Any]]], object]


class MachineSampleCollector(Protocol):
    """The one machine method the status collector calls; tests can supply a double."""

    def collect(self, *, now: datetime | None = None) -> dict[str, Any]: ...


def _aware(value: datetime) -> datetime:
    return value.astimezone() if value.tzinfo is None else value


def _now() -> datetime:
    return datetime.now().astimezone()


def probe_site(url: str) -> dict[str, Any]:
    """HTTP GET one public city site with a ten-second timeout."""
    started = time.perf_counter()
    try:
        reply = httpx.get(
            url,
            timeout=10.0,
            follow_redirects=True,
            headers={"User-Agent": "CivicCastBrief-status/1"},
        )
        elapsed = round((time.perf_counter() - started) * 1000.0, 1)
        return {
            "available": True,
            "ok": 200 <= reply.status_code < 400,
            "status_code": reply.status_code,
            "ms": elapsed,
            "checked_at": _now().isoformat(),
            "url": url,
            "error": "",
        }
    except httpx.HTTPError as exc:
        elapsed = round((time.perf_counter() - started) * 1000.0, 1)
        return {
            "available": True,
            "ok": False,
            "status_code": None,
            "ms": elapsed,
            "checked_at": _now().isoformat(),
            "url": url,
            "error": type(exc).__name__,
        }


def probe_desk(url: str) -> dict[str, Any]:
    """Check that the local editor desk answers, including redirects to sign-in."""
    started = time.perf_counter()
    try:
        reply = httpx.get(url, timeout=2.0, follow_redirects=False)
        elapsed = round((time.perf_counter() - started) * 1000.0, 1)
        return {
            "ok": 200 <= reply.status_code < 500,
            "status_code": reply.status_code,
            "ms": elapsed,
            "checked_at": _now().isoformat(),
            "url": url,
        }
    except httpx.HTTPError as exc:
        elapsed = round((time.perf_counter() - started) * 1000.0, 1)
        return {
            "ok": False,
            "status_code": None,
            "ms": elapsed,
            "checked_at": _now().isoformat(),
            "url": url,
            "error": type(exc).__name__,
        }


#: A panel whose reading has taken this long is reported, though its last value is still shown.
PANEL_STALE_SECONDS = 600.0
#: While a panel has no value at all, the page looks again this soon.
FIRST_READ_RETRY_SECONDS = 5.0
STILL_READING = "Still being read"


class _Panel[T]:
    """One source read in its own thread, so a slow one does not hold up the others.

    The first look at a large backup folder or at months of logs can take minutes."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.value: T | None = None
        self._thread: threading.Thread | None = None
        self._started = 0.0

    def start(self, read: Callable[[], T]) -> None:
        """Begin a new reading, unless the last one is still going."""
        if self.reading:
            return

        def run() -> None:
            self.value = read()

        self._started = time.monotonic()
        self._thread = threading.Thread(target=run, name=f"status-{self.name}", daemon=True)
        self._thread.start()

    def wait(self, deadline: float) -> T | None:
        """The new value, or after ``deadline`` the last known one; None when there is none."""
        if self._thread is not None:
            self._thread.join(max(0.0, deadline - time.monotonic()))
        return self.value

    @property
    def reading(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def stale(self) -> bool:
        return self.reading and time.monotonic() - self._started >= PANEL_STALE_SECONDS


@dataclass(frozen=True)
class StatusConfig:
    """Where the dashboard reads its sources; every path is read-only except history."""

    scratch: Path
    backups: Path
    history_path: Path | None = None
    desk_url: str = "http://127.0.0.1:8765"
    machine_name: str = field(default_factory=socket.gethostname)
    cities: tuple[str, ...] = CITIES


class StatusCollector:
    """Refresh all panels independently and keep the last complete snapshot."""

    def __init__(
        self,
        config: StatusConfig,
        *,
        site_probe: SiteProbe = probe_site,
        desk_probe: DeskProbe = probe_desk,
        task_reader: TaskReader = read_tasks,
        backup_reader: BackupReader | None = None,
        audience_reader: AudienceReader | None = None,
        machine_collector: MachineSampleCollector | None = None,
        history: HistoryStore | None = None,
        clock: Callable[[], datetime] | None = None,
        cloudflare_environ: Mapping[str, str] | None = None,
        cloudflare_read_credential: Callable[[str], str | None] | None = None,
        refresh_seconds: float = 60.0,
        cache_seconds: float = 300.0,
    ) -> None:
        self.config = config
        self.site_probe = site_probe
        self.desk_probe = desk_probe
        self.task_reader = task_reader
        self.clock = clock or _now
        self.refresh_seconds = refresh_seconds
        self.cache_seconds = cache_seconds
        #: How long one refresh waits for its panels, all together.
        self.panel_wait_seconds = 10.0
        self._tasks_panel = _Panel[tuple[bool, dict[str, TaskInfo], str]]("scheduled tasks")
        self._cities_panel = _Panel[cities_collector.CitiesCollection]("cities")
        self._backups_panel = _Panel[dict[str, Any]]("backups")
        self._machine_panel = _Panel[dict[str, Any]]("machine")
        self._audience_panel = _Panel[dict[str, Any]]("audience")
        #: The panels that the last refresh had no value for. Taken from what its waits gave: a
        #: value that comes later in the same refresh is not in the snapshot.
        self._unread: list[str] = []
        self.log_cache = cities_collector.LogCache()
        self.backup_size_cache = backups_collector.SizeCache()
        self._audience_reader = audience_reader
        self._cloudflare_environ = (
            cloudflare_environ if cloudflare_environ is not None else os.environ
        )
        self._cloudflare_read_credential = cloudflare_read_credential
        self._backup_reader = backup_reader
        if machine_collector is None:
            history_store = history
            if history_store is None and config.history_path is not None:
                history_store = HistoryStore(config.history_path)
            if history_store is None:
                history_store = HistoryStore()
            machine_collector = MachineCollector(history_store)
        self.machine_collector = machine_collector
        self._site_cache: tuple[datetime, dict[str, dict[str, Any]]] | None = None
        self._audience_cache: tuple[datetime, dict[str, Any]] | None = None
        self._lock = threading.Lock()
        self._thread_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._snapshot: dict[str, Any] = self._empty_snapshot()
        self._updated_at: datetime | None = None

    def _empty_city(self, slug: str) -> dict[str, Any]:
        return {
            "slug": slug,
            "name": city_name(slug),
            "available": False,
            "site_url": "",
            "last_run": None,
            "next_run": None,
            "latest_week": "",
            "meetings_found": 0,
            "meetings_built": 0,
            "meetings_processed": 0,
            "items": {"published": 0, "held": 0, "review": 0, "killed": 0},
            "roundup": {},
            "last_deploy": None,
            "site": {},
            "last_episode_date": None,
            "audio_minutes": 0.0,
            "desk_available": False,
        }

    def _empty_snapshot(self) -> dict[str, Any]:
        current = _aware(self.clock())
        return {
            "ready": False,
            "updated_at": None,
            "server_time": current.isoformat(),
            "machine_name": self.config.machine_name,
            "overall": {"level": "amber", "reason": "Collecting status data"},
            "problems": [],
            "problems_available": False,
            "next_run": None,
            "next_run_note": None,
            "cities": [self._empty_city(city) for city in self.config.cities],
            "timeline": {"available": False, "past": [], "future": []},
            "machine": {"available": False},
            "model_usage": {"available": False, "periods": {}, "share": {}, "by_day": []},
            "output": {
                "available": False,
                "weeks": [],
                "cities": [],
                "meetings_processed": 0,
                "audio_minutes": 0.0,
                "episodes_published": 0,
            },
            "audience": audience_collector.not_connected(),
            "backups": {"available": False},
            "health": {"desk": {"ok": False}, "tasks": {"available": False}, "sites": {}},
        }

    def _fresh(self, cached: tuple[datetime, Any] | None, now: datetime) -> bool:
        if cached is None:
            return False
        age = (now - cached[0]).total_seconds()
        return 0 <= age < self.cache_seconds

    def _probe_sites(
        self, cities: list[cities_collector.CityData], now: datetime
    ) -> dict[str, dict[str, Any]]:
        if self._fresh(self._site_cache, now):
            assert self._site_cache is not None
            return copy.deepcopy(self._site_cache[1])
        results: dict[str, dict[str, Any]] = {}
        pending = [(city.slug, city.site_url) for city in cities if city.site_url]
        url_by_slug = dict(pending)
        if pending:
            with ThreadPoolExecutor(max_workers=min(8, len(pending))) as pool:
                futures = {pool.submit(self.site_probe, url): slug for slug, url in pending}
                for future in as_completed(futures):
                    slug = futures[future]
                    try:
                        result_obj = future.result()
                        if not isinstance(result_obj, dict):
                            raise TypeError("site probe returned no object")
                        result = dict(cast(dict[str, Any], result_obj))
                        result["url"] = str(result.get("url") or url_by_slug[slug])
                    except Exception as exc:  # noqa: BLE001 - one probe must not break the page
                        result = {
                            "available": False,
                            "ok": False,
                            "status_code": None,
                            "ms": None,
                            "error": type(exc).__name__,
                            "url": url_by_slug[slug],
                        }
                    results[slug] = result
        for city in cities:
            if city.slug not in results:
                results[city.slug] = {
                    "available": False,
                    "ok": False,
                    "status_code": None,
                    "ms": None,
                    "error": "no site URL",
                    "url": city.site_url,
                }
        self._site_cache = (now, copy.deepcopy(results))
        return results

    def _audience_for(
        self, cities: list[cities_collector.CityData], now: datetime
    ) -> dict[str, Any]:
        if self._fresh(self._audience_cache, now):
            assert self._audience_cache is not None
            return copy.deepcopy(self._audience_cache[1])
        sites = [
            {"slug": city.slug, "name": city.name, "site_url": city.site_url} for city in cities
        ]
        result_obj: object = None
        try:
            if self._audience_reader is not None:
                result_obj = self._audience_reader(sites)
            else:
                result_obj = audience_collector.collect_audience(
                    sites,
                    now=now,
                    environ=self._cloudflare_environ,
                    read_credential=self._cloudflare_read_credential,
                )
        except Exception:  # noqa: BLE001 - optional source; show unavailable, not a crash
            result_obj = None
        if not isinstance(result_obj, dict):
            fallback = audience_collector.not_connected()
            fallback.update({"state": "unavailable", "message": "Cloudflare stats unavailable"})
            result: dict[str, Any] = fallback
        else:
            result = cast(dict[str, Any], result_obj)
        self._audience_cache = (now, copy.deepcopy(result))
        return result

    def _read_tasks(self) -> tuple[bool, dict[str, TaskInfo], str]:
        try:
            raw_tasks = self.task_reader()
            if not isinstance(raw_tasks, dict) or not raw_tasks:
                raise RuntimeError("no task data")
            tasks = cast(dict[str, TaskInfo], raw_tasks)
            return True, tasks, ""
        except Exception as exc:  # noqa: BLE001
            return False, {}, f"Task Scheduler unavailable ({type(exc).__name__})"

    def _read_backups(self, now: datetime) -> dict[str, Any]:
        try:
            if self._backup_reader is not None:
                result_obj = self._backup_reader()
            else:
                result_obj = backups_collector.collect_backups(
                    self.config.backups, now=now, size_cache=self.backup_size_cache
                )
            if not isinstance(result_obj, dict):
                raise TypeError("backup collector returned no object")
            return cast(dict[str, Any], result_obj)
        except Exception:  # noqa: BLE001
            return self._no_backups("backup collector unavailable")

    def _no_backups(self, error: str) -> dict[str, Any]:
        return {
            "available": False,
            "path": str(self.config.backups),
            "error": error,
            "last_result": None,
            "age_hours": None,
            "days_kept": 0,
            "retention_days": backups_collector.RETENTION_DAYS,
            "folders": [],
            "total_bytes": 0,
            "total_gb": 0.0,
        }

    def _read_cities(self, now: datetime) -> cities_collector.CitiesCollection:
        try:
            return cities_collector.collect_cities(
                self.config.scratch,
                now=now,
                cities=self.config.cities,
                log_cache=self.log_cache,
            )
        except Exception as exc:  # noqa: BLE001
            return self._no_cities(type(exc).__name__, now)

    def _no_cities(self, error: str, now: datetime) -> cities_collector.CitiesCollection:
        return cities_collector.CitiesCollection(
            available=False,
            cities=[
                cities_collector.CityData(
                    slug=slug,
                    name=city_name(slug),
                    folder=str(
                        cities_collector.find_city_folder(self.config.scratch, slug, now=now)
                    ),
                    folder_exists=False,
                    site_url="",
                    available=False,
                    error=error,
                )
                for slug in self.config.cities
            ],
            error=error,
        )

    def _audience(
        self, collection: cities_collector.CitiesCollection | None, now: datetime
    ) -> dict[str, Any]:
        if collection is not None:
            self._audience_panel.start(lambda: self._audience_for(collection.cities, now))
        audience = self._audience_panel.wait(time.monotonic() + self.panel_wait_seconds)
        if audience is None:
            audience = audience_collector.not_connected()
            audience.update({"state": "unavailable", "message": STILL_READING})
        return audience

    def _machine(self, now: datetime) -> dict[str, Any]:
        try:
            return self.machine_collector.collect(now=now)
        except Exception:  # noqa: BLE001
            return {
                "available": False,
                "sampled_at": now.isoformat(),
                "error": "machine metrics unavailable",
            }

    def _desk(self) -> dict[str, Any]:
        try:
            result_obj = self.desk_probe(self.config.desk_url)
            if not isinstance(result_obj, dict):
                raise TypeError("desk probe returned no object")
            return cast(dict[str, Any], result_obj)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "status_code": None, "ms": None, "error": type(exc).__name__}

    def _empty_output(self) -> dict[str, Any]:
        return {
            "available": False,
            "weeks": [],
            "cities": [],
            "meetings_processed": 0,
            "audio_minutes": 0.0,
            "episodes_published": 0,
        }

    def refresh(self, *, now: datetime | None = None) -> dict[str, Any]:
        """Collect every panel in isolation and atomically replace the snapshot."""
        try:
            current = _aware(now if now is not None else self.clock())
            deadline = time.monotonic() + self.panel_wait_seconds
            self._tasks_panel.start(self._read_tasks)
            self._cities_panel.start(lambda: self._read_cities(current))
            self._backups_panel.start(lambda: self._read_backups(current))
            self._machine_panel.start(lambda: self._machine(current))
            tasks_read = self._tasks_panel.wait(deadline)
            tasks_ok, tasks, tasks_message = tasks_read or (False, {}, STILL_READING)
            cities_read = self._cities_panel.wait(deadline)
            collection = cities_read or self._no_cities(STILL_READING, current)
            for city in collection.cities:
                city.next_run = None  # the last known cities may come round again
                task = self._city_task(tasks, city)
                if (
                    task is not None
                    and task.installed
                    and task.state != "Disabled"
                    and task.next_run is not None
                ):
                    city.next_run = {
                        "at": _aware(task.next_run).isoformat(),
                        "task": task.name,
                    }

            try:
                sites = {} if cities_read is None else self._probe_sites(collection.cities, current)
            except Exception as exc:  # noqa: BLE001
                sites = {
                    city.slug: {
                        "available": False,
                        "ok": False,
                        "status_code": None,
                        "ms": None,
                        "error": type(exc).__name__,
                        "url": city.site_url,
                    }
                    for city in collection.cities
                }
            for city in collection.cities:
                city.site = sites.get(city.slug, {"available": False, "ok": False})
            desk = self._desk()
            backups_read = self._backups_panel.wait(deadline)
            backups = backups_read or self._no_backups(STILL_READING)
            machine_read = self._machine_panel.wait(deadline)
            machine = machine_read or {
                "available": False,
                "sampled_at": current.isoformat(),
                "error": STILL_READING,
            }
            values = (tasks_read, cities_read, backups_read, machine_read)
            self._unread = [
                panel.name
                for panel, value in zip(self._watched(), values, strict=True)
                if value is None
            ]
            audience = self._audience(cities_read, current)

            model_usage: dict[str, Any]
            try:
                model_usage = summary_collector.summarize_models(
                    collection.model_calls, now=current, available=collection.available
                )
            except Exception:  # noqa: BLE001
                model_usage = {
                    "available": False,
                    "periods": {},
                    "share": {},
                    "by_day": [],
                }
            if collection.available:
                try:
                    output = cities_collector.aggregate_output(collection.cities, now=current)
                except Exception:  # noqa: BLE001
                    output = self._empty_output()
            else:
                output = self._empty_output()

            try:
                problem_list = problems_collector.build_problems(
                    cities=collection.cities,
                    tasks=tasks,
                    backups=backups,
                    machine=machine,
                    desk=desk,
                    tasks_available=tasks_ok,
                    now=current,
                    unread=self._unread,
                    stale=[
                        panel.name
                        for panel in self._watched()
                        if panel.stale and panel.name not in self._unread
                    ],
                )
                problems_available = True
                problem_dicts = [problem.to_dict() for problem in problem_list]
                overall = problems_collector.overall_status(problem_list)
            except Exception:  # noqa: BLE001
                problems_available = False
                problem_dicts = []
                overall = {"level": "amber", "reason": "Problem check unavailable"}
            timeline: dict[str, Any]
            try:
                timeline = summary_collector.build_timeline(
                    city_events=collection.events,
                    tasks=tasks,
                    backups=backups,
                    now=current,
                )
                timeline["available"] = True
            except Exception:  # noqa: BLE001
                timeline = {"available": False, "past": [], "future": []}
            next_run_note: str | None = None
            try:
                next_run = next_scheduled_run(tasks, current) if tasks_ok else None
                if tasks_ok and next_run is None:
                    next_run_note = next_scheduled_run_note(tasks)
            except Exception:  # noqa: BLE001
                next_run = None
                next_run_note = None

            completed = current if now is not None else _aware(self.clock())
            snapshot: dict[str, Any] = {
                "ready": True,
                "updated_at": completed.isoformat(),
                "machine_name": self.config.machine_name,
                "overall": overall,
                "problems": problem_dicts,
                "problems_available": problems_available,
                "next_run": next_run,
                "next_run_note": next_run_note,
                "cities": [city.public_dict() for city in collection.cities],
                "timeline": timeline,
                "machine": machine,
                "model_usage": model_usage,
                "output": output,
                "audience": audience,
                "backups": backups,
                "health": {
                    "desk": desk,
                    "tasks": {
                        "available": tasks_ok,
                        "message": tasks_message,
                        "items": [task.to_dict() for task in tasks.values()],
                    },
                    "sites": sites,
                },
            }
            with self._lock:
                self._snapshot = snapshot
                self._updated_at = completed
            return snapshot
        except Exception as exc:  # noqa: BLE001 - the page must still answer
            current = _aware(self.clock())
            fallback = self._empty_snapshot()
            fallback.update(
                {
                    "ready": True,
                    "updated_at": current.isoformat(),
                    "overall": {"level": "amber", "reason": "Status collection incomplete"},
                    "problems_available": False,
                    "error": type(exc).__name__,
                }
            )
            with self._lock:
                self._snapshot = fallback
                self._updated_at = current
            return fallback

    def _watched(self) -> tuple[_Panel[Any], ...]:
        """The panels that problems are read from. The audience numbers are optional."""
        return self._tasks_panel, self._cities_panel, self._backups_panel, self._machine_panel

    @staticmethod
    def _city_task(tasks: dict[str, TaskInfo], city: cities_collector.CityData) -> TaskInfo | None:
        wanted = f"CivicCast Brief weekly ({city.name})".lower()
        for name, task in tasks.items():
            if name.lower() in (wanted, f"CivicCast Brief weekly ({city.slug})".lower()):
                return task
        return None

    def snapshot(self) -> dict[str, Any]:
        """Return the current snapshot with fresh clock fields."""
        current = _aware(self.clock())
        with self._lock:
            data = copy.deepcopy(self._snapshot)
            updated = self._updated_at
        data["server_time"] = current.isoformat()
        data["updated_seconds_ago"] = (
            max(0.0, (current - updated).total_seconds()) if updated is not None else None
        )
        return data

    def start(self) -> None:
        """Start the background collector thread; it refreshes immediately and every 60 s."""
        with self._thread_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run, name="civiccast-status-collector", daemon=True
            )
            self._thread.start()

    def _refresh_quietly(self) -> None:
        try:
            self.refresh()
        except Exception as exc:  # noqa: BLE001 - refresh already isolates sources
            logger.warning("Status collector refresh failed: %s", type(exc).__name__)

    def _run(self) -> None:
        self._refresh_quietly()
        while not self._stop.wait(self._pause()):
            self._refresh_quietly()

    def _pause(self) -> float:
        if self._unread:
            return min(FIRST_READ_RETRY_SECONDS, self.refresh_seconds)
        return self.refresh_seconds

    def stop(self) -> None:
        self._stop.set()
        with self._thread_lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)
            if not thread.is_alive():
                with self._thread_lock:
                    if self._thread is thread:
                        self._thread = None
