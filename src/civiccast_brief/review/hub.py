"""Several cities in one desk window, with one sign-in.

``--cities DIR`` holds one subfolder per city. A plain city folder keeps the original layout::

    DIR/<slug>/city/            the city folder (city.json, roster.json, sources.json)
    DIR/<slug>/desk.db          that city's items, and its weekly job's runs
    DIR/<slug>/runs/weekly/     that city's weekly work folder

A weekly run folder instead holds one city under ``cities/``::

    DIR/weekly-<name>/cities/<city>/    the city folder
    DIR/weekly-<name>/desk.db           that city's items
    DIR/weekly-<name>/runs/weekly/      that city's weekly work folder

The slug is the city folder's slug (``city.json``'s slug, else its folder name), so
``weekly-real/cities/longmont`` is served as ``longmont``. Every path the hub uses comes from
:func:`resolve_cities`. The hub's own ``--db`` holds only the accounts; every city desk shares
one :class:`DeskAuth`, and the session cookie is ``Path=/``, so signing in at the hub covers
every city.

Each city is mounted at ``/c/<slug>/`` through a small dispatcher: it looks the slug up when
the request arrives, so a city added while the hub runs answers without a restart. The hub
starts and stops each city's Station itself, because Starlette does not run a mounted app's
lifespan. A weekly run folder keeps its Station off the weekly schedule, because the
per-city Windows tasks already run that job; editor-driven runs and publishes still work.
"""

from __future__ import annotations

import hmac
import json
import logging
import re
import secrets
import sqlite3
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, closing, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from jinja2 import Environment, FileSystemLoader
from starlette.concurrency import run_in_threadpool
from starlette.types import Receive, Scope, Send

from civiccast_brief import city as city_file
from civiccast_brief import setup_check
from civiccast_brief.hosts import REFUSAL as HOST_REFUSAL
from civiccast_brief.hosts import host_allowed
from civiccast_brief.review import (
    listing,
    plain,
    setup_wizard,
    site_settings,
    weekly_job,
    weekly_task,
)
from civiccast_brief.review.auth import SESSION_COOKIE, SESSION_SECONDS, AuthError, DeskAuth
from civiccast_brief.review.store import STATUSES, DeskItem, HistoryEntry, ReviewError, ReviewStore
from civiccast_brief.review.web import (
    MAX_FORM_BYTES,
    SECURITY_HEADERS,
    STATIC_DIR,
    TEMPLATE_DIR,
    _address,
    _cross_site,
    _declared_size,
    _redirect,
    _route_path,
    city_desk,
    font_response,
    is_open_path,
    local_time,
    short_time,
    site_problem,
)
from civiccast_brief.station.runner import WEEKDAYS, Station, StationError

logger = logging.getLogger(__name__)


class HubError(ValueError):
    """A city cannot be added; the message says why."""


#: What the Every week page says after a successful action.
WEEKLY_NOTICES: Final = {
    "saved": "Saved. Every city runs on that schedule.",
    "installed": "The Windows task is set up.",
    "removed": "The Windows task is removed.",
}


@dataclass(frozen=True)
class CityLayout:
    """One city's paths, resolved from either supported folder layout."""

    slug: str
    folder: Path
    city_dir: Path
    db: Path
    weekly_work: Path
    weekly_run: bool = False


@dataclass
class CityScan:
    """One city's read-only state for the hub pages.

    ``failed`` means the city's desk could not be read (for example, a locked or corrupt
    ``desk.db``). The hub shows the remaining cities and names this one instead of failing.
    """

    slug: str
    name: str
    state: str
    review: list[DeskItem] = field(default_factory=list)
    held: list[DeskItem] = field(default_factory=list)
    published: list[DeskItem] = field(default_factory=list)
    killed: list[DeskItem] = field(default_factory=list)
    held_history: dict[int, HistoryEntry] = field(default_factory=dict)
    site_lines: dict[int, plain.SiteLine] = field(default_factory=dict)
    #: How a press reaches this city's readers (``DeskApp.reach``).
    reach: str = "weekly"
    failed: bool = False
    error: str = ""


@dataclass(frozen=True)
class HubItem:
    """One item in a hub list, with the city it belongs to."""

    slug: str
    city: str
    item: DeskItem
    held_entry: HistoryEntry | None = None
    site: plain.SiteLine | None = None
    reach: str = "weekly"

    @property
    def headline(self) -> str:
        return self.item.headline or self.item.title


@dataclass
class CityDesk:
    """One city's open store, its Station and its mounted desk app."""

    layout: CityLayout
    store: ReviewStore
    station: Station
    app: FastAPI
    allow_schedule: bool = True

    @property
    def slug(self) -> str:
        return self.layout.slug

    @property
    def folder(self) -> Path:
        return self.layout.folder

    @property
    def city_dir(self) -> Path:
        return self.layout.city_dir

    @property
    def db(self) -> Path:
        return self.layout.db

    @property
    def weekly_work(self) -> Path:
        return self.layout.weekly_work


def slug_from_name(name: str) -> str:
    """The city folder name for a city name: lowercase words joined by single hyphens."""
    return re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")


def _plain_paths(folder: Path, slug: str | None = None) -> CityLayout:
    """The original DIR/<slug>/ paths for one city; the one place they are built."""
    return CityLayout(
        slug=slug if slug is not None else folder.name,
        folder=folder,
        city_dir=folder / "city",
        db=folder / "desk.db",
        weekly_work=folder / "runs" / "weekly",
    )


def _plain_layout(entry: Path) -> CityLayout | None:
    """The original DIR/<slug>/ layout, unchanged, or None."""
    if not city_file._SLUG_RE.match(entry.name) or not (entry / "city").is_dir():
        return None
    return _plain_paths(entry)


def _weekly_run_layout(entry: Path) -> CityLayout | None:
    """A weekly run folder with one city under cities/, or None."""
    db = entry / "desk.db"
    cities = entry / "cities"
    if not db.is_file() or not cities.is_dir():
        return None
    try:
        city_dirs = sorted(
            child
            for child in cities.iterdir()
            if child.is_dir() and (child / "city.json").is_file()
        )
    except OSError:
        return None
    if len(city_dirs) != 1:
        return None
    city_dir = city_dirs[0]
    slug = site_settings.city_slug(city_dir)
    if not city_file._SLUG_RE.match(slug):
        return None
    return CityLayout(
        slug=slug,
        folder=entry,
        city_dir=city_dir,
        db=db,
        weekly_work=entry / "runs" / "weekly",
        weekly_run=True,
    )


def _layout_for(entry: Path) -> CityLayout | None:
    plain = _plain_layout(entry)
    if plain is not None:
        return plain
    return _weekly_run_layout(entry)


def _changed(layout: CityLayout) -> str:
    """When the desk's items last changed, read-only; a WAL-only change counts. Opening a desk
    touches its -wal/-shm files, so their times say nothing; the file time is the fallback."""
    try:
        uri = layout.db.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            row = conn.execute("SELECT MAX(updated_at) FROM items").fetchone()
        if row and row[0]:
            return str(row[0])[:19]
    except (OSError, sqlite3.Error):
        pass
    try:
        return datetime.fromtimestamp(layout.db.stat().st_mtime).isoformat(timespec="seconds")
    except OSError:
        return ""


def resolve_cities(cities_dir: str | Path) -> list[CityLayout]:
    """Every city under ``cities_dir``, in sorted child-folder order.

    A plain ``DIR/<slug>/city/`` folder keeps the original layout first. Otherwise a child
    with ``desk.db`` and exactly one ``cities/<city>/city.json`` is a weekly run folder.
    Anything else is skipped. A duplicate slug keeps the child whose ``desk.db`` changed most
    recently (the live one, not an old copy; ties keep the first) and logs a warning.
    """
    try:
        entries = sorted(Path(cities_dir).iterdir())
    except OSError:
        return []
    layouts: list[CityLayout] = []
    by_slug: dict[str, CityLayout] = {}
    for entry in entries:
        try:
            layout = _layout_for(entry)
        except OSError:
            continue
        if layout is None:
            continue
        first = by_slug.get(layout.slug)
        if first is not None:
            keep, skip = (layout, first) if _changed(layout) > _changed(first) else (first, layout)
            logger.warning(
                "duplicate city slug %r: keeping %s and skipping %s",
                layout.slug,
                keep.folder,
                skip.folder,
            )
            if keep is layout:
                layouts[layouts.index(first)] = by_slug[layout.slug] = layout
            continue
        by_slug[layout.slug] = layout
        layouts.append(layout)
    return layouts


def city_slugs(cities_dir: str | Path) -> list[str]:
    """Every resolved city slug, in sorted child-folder order."""
    return [layout.slug for layout in resolve_cities(cities_dir)]


_OLD_STATUS = {"draft": "review", "approved": "published", "rejected": "killed"}


def _timestamp(value: str | None) -> float:
    """A timestamp that can be compared across stores, or zero when it cannot be read."""
    text = str(value or "").strip()
    if not text:
        return 0.0
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return 0.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def _today_label() -> str:
    today = date.today()
    return f"{today.strftime('%A, %B')} {today.day}"


def _row_value(row: sqlite3.Row, columns: set[str], name: str, default: Any = None) -> Any:
    return row[name] if name in columns else default


def _desk_item_from_row(row: sqlite3.Row, columns: set[str]) -> DeskItem:
    """Read one row from either the producer schema or the desk schema, read-only."""
    raw_status = str(_row_value(row, columns, "status", "review") or "review")
    status = _OLD_STATUS.get(raw_status, raw_status)
    if status not in STATUSES:
        raise ValueError(f"unknown item status {raw_status!r}")
    kind = str(_row_value(row, columns, "kind", "episode") or "episode")
    article: dict[str, Any] | None = None
    if kind == "article":
        raw_article = _row_value(row, columns, "article", "")
        if isinstance(raw_article, dict):
            article = raw_article
        elif raw_article:
            try:
                parsed = json.loads(str(raw_article))
            except (TypeError, ValueError):
                parsed = None
            if isinstance(parsed, dict):
                article = parsed
    raw_speakers = _row_value(row, columns, "speakers", "{}")
    try:
        speakers = json.loads(str(raw_speakers or "{}"))
    except (TypeError, ValueError):
        speakers = {}
    if not isinstance(speakers, dict):
        speakers = {}
    raw_checks = _row_value(row, columns, "checks_passed", None)
    if raw_checks is None:
        checks_passed: bool | None = None
    else:
        try:
            checks_passed = bool(int(raw_checks))
        except (TypeError, ValueError):
            checks_passed = bool(raw_checks)
    updated_at = str(
        _row_value(row, columns, "updated_at", "")
        or _row_value(row, columns, "approved_at", "")
        or _row_value(row, columns, "meeting_date", "")
        or ""
    )
    approved_at = _row_value(row, columns, "approved_at", None)
    approved_hash = _row_value(row, columns, "approved_hash", None)
    published_at = _row_value(row, columns, "published_at", None)
    if published_at is None and status == "published":
        published_at = approved_at
    published_hash = _row_value(row, columns, "published_hash", None)
    if published_hash is None and status == "published":
        published_hash = approved_hash
    published_by = _row_value(row, columns, "published_by", None)
    if published_by is None and status == "published" and approved_hash is not None:
        published_by = "producer screen (approved before the desk)"
    return DeskItem(
        id=int(_row_value(row, columns, "id", 0) or 0),
        kind=kind,
        meeting_id=str(_row_value(row, columns, "meeting_id", "") or ""),
        body=str(_row_value(row, columns, "body", "") or ""),
        title=str(_row_value(row, columns, "title", "") or ""),
        meeting_date=str(_row_value(row, columns, "meeting_date", "") or ""),
        speakers={str(k): str(v) for k, v in speakers.items()},
        recap=str(_row_value(row, columns, "recap", "") or ""),
        script=str(_row_value(row, columns, "script", "") or ""),
        article=article if kind == "article" else None,
        status=status,
        checks_passed=checks_passed,
        checks_note=str(_row_value(row, columns, "checks_note", "") or ""),
        note=str(_row_value(row, columns, "note", "") or ""),
        published_at=str(published_at) if published_at else None,
        published_hash=str(published_hash) if published_hash else None,
        published_by=str(published_by) if published_by else None,
        updated_at=updated_at,
    )


class Hub:
    """The cities and their desks, discovered from the folder and opened when needed."""

    def __init__(
        self, hub_db: str | Path, cities_dir: str | Path, *, no_schedule: bool = False
    ) -> None:
        self.hub_db = Path(hub_db)
        self.cities_dir = Path(cities_dir)
        self.cities_dir.mkdir(parents=True, exist_ok=True)
        #: True turns the scheduler off for every city; weekly run folders are always off.
        self.no_schedule = no_schedule
        #: One account store for every city desk; the session cookie is Path=/.
        self.accounts = DeskAuth(self.hub_db)
        self.token = secrets.token_urlsafe(24)
        self.templates = Environment(loader=FileSystemLoader(TEMPLATE_DIR), autoescape=True)
        self.templates.filters["localtime"] = local_time
        self.templates.filters["short_time"] = short_time
        self.templates.filters["check_issue"] = plain.check_issue
        self.templates.filters["check_summary"] = plain.check_summary
        self.templates.filters["stop_reason"] = plain.stop_reason
        self.templates.filters["held_reason"] = plain.held_reason
        self.templates.filters["held_kind"] = plain.held_kind
        self.templates.filters["held_label"] = plain.held_label
        self.templates.filters["history_sentence"] = plain.history_sentence
        self.templates.filters["history_note"] = plain.history_note
        self.desks: dict[str, CityDesk] = {}
        #: What recent list presses did, for the message on the page they return to.
        self.flashes = listing.Flashes()
        #: The setup wizard's one background job (Find or Check), shared by every city.
        self.setup_jobs = setup_wizard.SetupJobs()
        #: The setup wizard's Test every city job, one city at a time.
        self.test_jobs = setup_wizard.TestJobs(
            station_for=lambda city: self.load(city.slug).station,
            steps_for=self._test_steps,
            review_count=self._review_count,
        )
        #: Runs PowerShell for the Windows task page; tests give a fake.
        self.task_runner = weekly_task.run_powershell
        #: True between lifespan startup and shutdown, when loaded cities' Stations run.
        self.running = False

    def token_ok(self, form: dict[str, str]) -> bool:
        given = str(form.get("token", ""))
        return hmac.compare_digest(given.encode("utf-8"), self.token.encode("utf-8"))

    # ----- discovery ------------------------------------------------------------------------

    def layouts(self) -> list[CityLayout]:
        """Every city in either supported layout, in sorted child-folder order."""
        return resolve_cities(self.cities_dir)

    def layout(self, slug: str) -> CityLayout | None:
        """The first layout for ``slug``, or None when the hub has no such city."""
        return next((layout for layout in self.layouts() if layout.slug == slug), None)

    def slugs(self) -> list[str]:
        """Every resolved city slug, in sorted child-folder order."""
        return [layout.slug for layout in self.layouts()]

    def _safe_identity(self, layout: CityLayout) -> dict[str, str]:
        """Read a city's display identity; a bad city.json must not take the hub down."""
        try:
            return city_file.read_identity(layout.city_dir)
        except (city_file.CityError, OSError, ValueError) as exc:
            logger.warning("could not read identity for city %s: %s", layout.slug, exc)
            return {}

    def _identity_rows(self) -> list[dict[str, str]]:
        """Every city in discovery order: name and state, else just the slug."""
        out: list[dict[str, str]] = []
        for layout in self.layouts():
            identity = self._safe_identity(layout)
            out.append(
                {
                    "slug": layout.slug,
                    "name": identity.get("name") or layout.slug,
                    "state": identity.get("state", ""),
                }
            )
        return out

    def _scan_db(self, layout: CityLayout, scan: CityScan) -> CityScan:
        """Read one city's desk.db without opening or migrating its ReviewStore."""
        if not layout.db.is_file():
            return scan
        try:
            uri = layout.db.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=0.05)) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA query_only=ON")
                tables = {
                    str(row["name"])
                    for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
                }
                if "items" not in tables:
                    return scan
                rows = conn.execute("SELECT * FROM items").fetchall()
                items = [_desk_item_from_row(row, set(row.keys())) for row in rows]
                held_history: dict[int, HistoryEntry] = {}
                if "history" in tables:
                    try:
                        history_rows = conn.execute(
                            "SELECT item_id, at, action, status, note FROM history "
                            "WHERE action = 'held' ORDER BY id DESC"
                        ).fetchall()
                        for entry in history_rows:
                            item_id = int(entry["item_id"])
                            held_history.setdefault(
                                item_id,
                                HistoryEntry(
                                    str(entry["at"] or ""),
                                    str(entry["action"] or ""),
                                    str(entry["status"] or ""),
                                    str(entry["note"] or ""),
                                ),
                            )
                    except sqlite3.Error as exc:
                        logger.warning("could not read history for city %s: %s", layout.slug, exc)
            scan.review = sorted(
                [item for item in items if item.status == "review"],
                key=lambda item: (_timestamp(item.updated_at), item.id),
                reverse=True,
            )
            scan.held = sorted(
                [item for item in items if item.status == "held"],
                key=lambda item: (_timestamp(item.updated_at), item.id),
                reverse=True,
            )
            scan.published = sorted(
                [item for item in items if item.status == "published"],
                key=lambda item: (_timestamp(item.updated_at), item.id),
                reverse=True,
            )
            scan.killed = sorted(
                [item for item in items if item.status == "killed"],
                key=lambda item: (_timestamp(item.updated_at), item.id),
                reverse=True,
            )
            scan.held_history = held_history
            desk = self.desks.get(layout.slug)
            if desk is not None:
                scan.site_lines = desk.app.state.desk.item_lines()
                scan.reach = desk.app.state.desk.reach
        except (OSError, sqlite3.Error, ValueError, TypeError) as exc:
            logger.warning("could not read desk for city %s: %s", layout.slug, exc)
            scan.review = []
            scan.held = []
            scan.published = []
            scan.killed = []
            scan.held_history = {}
            scan.failed = True
            scan.error = str(exc)
        return scan

    def _scan_layout(self, layout: CityLayout) -> CityScan:
        identity = self._safe_identity(layout)
        scan = CityScan(
            slug=layout.slug,
            name=identity.get("name") or layout.slug,
            state=identity.get("state", ""),
        )
        return self._scan_db(layout, scan)

    def snapshot(self) -> list[CityScan]:
        """Read every city's current counts and lists, without opening a city desk."""
        return [self._scan_layout(layout) for layout in self.layouts()]

    def rows(self, scans: list[CityScan] | None = None) -> list[dict[str, Any]]:
        """Every city in discovery order, with true read-only review and held counts."""
        out: list[dict[str, Any]] = []
        for scan in scans if scans is not None else self.snapshot():
            review = len(scan.review)
            held = len(scan.held)
            out.append(
                {
                    "slug": scan.slug,
                    "name": scan.name,
                    "state": scan.state,
                    "review": review,
                    "held": held,
                    "published": len(scan.published),
                    "waiting": review + held,
                    "failed": scan.failed,
                }
            )
        return out

    def rows_by_need(self, scans: list[CityScan] | None = None) -> list[dict[str, Any]]:
        """The hub rows, with the most waiting items first; ties keep discovery order."""
        return sorted(self.rows(scans), key=lambda row: (-row["waiting"], -row["review"]))

    def switcher(self) -> list[tuple[str, str]]:
        """(slug, display name) for every city, for the header's city switcher."""
        return [(row["slug"], row["name"]) for row in self._identity_rows()]

    def menu(self, scans: list[CityScan] | None = None) -> dict[str, Any]:
        """The left-side menu's true totals over every city."""
        current = scans if scans is not None else self.snapshot()
        return {
            "review": sum(len(scan.review) for scan in current),
            "held": sum(len(scan.held) for scan in current),
            "published": sum(len(scan.published) for scan in current),
            "killed": sum(len(scan.killed) for scan in current),
            "cities": len(current),
            "failed": [scan.name for scan in current if scan.failed],
        }

    def waiting(self, scans: list[CityScan] | None = None) -> list[HubItem]:
        """Every waiting story in every city, newest ``updated_at`` first."""
        rows = [
            HubItem(scan.slug, scan.name, item, reach=scan.reach)
            for scan in (scans if scans is not None else self.snapshot())
            for item in scan.review
        ]
        return sorted(
            rows,
            key=lambda row: (_timestamp(row.item.updated_at), row.item.id, row.slug),
            reverse=True,
        )

    def site_problems(self, scans: list[CityScan]) -> list[HubItem]:
        """Every story the public site does not show as the desk last asked."""
        return [
            HubItem(scan.slug, scan.name, item, site=line)
            for scan in scans
            for item in (*scan.review, *scan.held, *scan.published, *scan.killed)
            if (line := scan.site_lines.get(item.id)) is not None and line.state == "failed"
        ]

    def queue(
        self,
        status: str,
        city: str = "",
        scans: list[CityScan] | None = None,
    ) -> list[HubItem]:
        """Held, published or killed stories across cities, newest first."""
        if status not in ("held", "published", "killed"):
            return []
        rows: list[HubItem] = []
        for scan in scans if scans is not None else self.snapshot():
            if city and scan.slug != city:
                continue
            items = {"held": scan.held, "published": scan.published, "killed": scan.killed}[status]
            rows.extend(
                HubItem(
                    scan.slug,
                    scan.name,
                    item,
                    scan.held_history.get(item.id),
                    scan.site_lines.get(item.id),
                    scan.reach,
                )
                for item in items
            )
        return sorted(
            rows,
            key=lambda row: (_timestamp(row.item.updated_at), row.item.id, row.slug),
            reverse=True,
        )

    def list_rows(
        self, view: str, city: str = "", tab: str = "", scans: list[CityScan] | None = None
    ) -> list[listing.ListRow]:
        """One hub list's rows in the order it shows them: today, held, published or killed.
        The Held list comes grouped by kind, and ``tab`` keeps one kind."""
        if view == "today":
            found = self.waiting(scans)
        else:
            found = self.queue(view, city, scans)
        if view == "held":
            found = [
                row
                for key, _ in listing.HELD_TABS
                if tab in ("", key)
                for row in found
                if plain.held_kind(row.held_entry) == key
            ]
        return [
            listing.ListRow(r.slug, r.city, r.item, r.held_entry, r.site, r.reach) for r in found
        ]

    def press_rows(self, view: str, city: str, tab: str) -> list[listing.ListRow]:
        """The rows of the list a press was made on, to find where to land afterwards."""
        if view != "city":
            return self.list_rows(view, city, tab)
        desk = self.ensure(city)
        if desk is None:
            return []
        name = dict(self.switcher()).get(city, city)
        sections = listing.city_rows(city, name, desk.app.state.desk)
        return [row for rows in sections.values() for row in rows]

    def desk_app(self, slug: str) -> Any | None:
        """A city's DeskApp, the one its own buttons run through; None for an unknown city."""
        desk = self.ensure(slug)
        return None if desk is None else desk.app.state.desk

    def item_ref(self, slug: str, item_id: int) -> HubItem | None:
        """One item in any status, read-only, for a server-built action notice."""
        layout = self.layout(slug)
        if layout is None:
            return None
        scan = self._scan_layout(layout)
        for item in (*scan.review, *scan.held, *scan.published, *scan.killed):
            if item.id == item_id:
                return HubItem(
                    scan.slug,
                    scan.name,
                    item,
                    scan.held_history.get(item.id),
                    scan.site_lines.get(item.id),
                )
        return None

    def action_notice(self, code: str, from_city: str, from_item: str) -> dict[str, str] | None:
        """Resolve a short hub action notice from an allow-listed code and a server lookup."""
        labels = {"published": "Published", "held": "Held", "killed": "Killed"}
        if code not in labels or not from_city or not from_item:
            return None
        try:
            item_id = int(from_item)
        except (TypeError, ValueError):
            return None
        ref = self.item_ref(from_city, item_id)
        if ref is None:
            return None
        return {
            "text": f"{labels[code]}: {ref.headline}." + (f" {ref.site.text}" if ref.site else ""),
            "href": f"/c/{ref.slug}/items/{ref.item.id}",
        }

    # ----- the setup wizard's Test step -----------------------------------------------------

    def _test_steps(self, city: setup_wizard.CitySpec) -> list[list[str]]:
        """The Test one meeting command for a city, exactly as the desk's button builds it."""
        desk = self.load(city.slug)
        try:
            settings = weekly_job.load(desk.city_dir)
        except weekly_job.WeeklyJobError:
            settings = weekly_job.DEFAULT
        return weekly_job.test_steps(settings, desk.city_dir, desk.store.path, desk.weekly_work)

    def _review_count(self, city: setup_wizard.CitySpec) -> int:
        return len(self.load(city.slug).store.list_items("review"))

    def test_state(self, city: setup_wizard.CitySpec) -> tuple[str, str, int | None]:
        """A city's Test row when no job is running: (state, message, run id).

        Read from the city's own ``station_runs`` and desk: the newest test run must have
        ended ``ok`` and at least one item must wait for review."""
        desk = self.load(city.slug)
        job_row = self.test_jobs.row(city.slug)
        if job_row is not None:
            return job_row.state, job_row.message, job_row.run_id
        try:
            runs = [run for run in desk.station.runs() if run.trigger == "test"]
        except Exception:  # noqa: BLE001 - a station without run history is simply untested
            runs = []
        newest = runs[0] if runs else None
        if newest is None:
            return "waiting", "", None
        if newest.status == "running":
            return "running", "", newest.id
        if newest.status == "ok":
            if self._review_count(city):
                return "ok", "", newest.id
            return "failed", "The test run finished, but no item waits for review.", newest.id
        return (
            "failed",
            setup_wizard.last_line(newest.log) or f"The run {newest.status}.",
            newest.id,
        )

    def test_done(self, city: setup_wizard.CitySpec) -> bool:
        return self.test_state(city)[0] == "ok"

    # ----- cities ---------------------------------------------------------------------------

    def _load_layout(self, layout: CityLayout) -> CityDesk:
        slug = layout.slug
        if slug in self.desks:
            return self.desks[slug]
        store = ReviewStore(layout.db)
        allow_schedule = not (self.no_schedule or layout.weekly_run)
        try:
            app, station = city_desk(
                store,
                layout.city_dir,
                weekly_work=layout.weekly_work,
                auth=self.accounts,
                root=f"/c/{slug}",
                cities=self.switcher,
                current=slug,
                allow_schedule=allow_schedule,
                external_runs=layout.weekly_run,
                hub=self,
                token=self.token,
            )
        except (ReviewError, StationError, OSError, sqlite3.Error):
            store.close()
            raise
        desk = CityDesk(layout, store, station, app, allow_schedule)
        self.desks[slug] = desk
        if self.running:
            station.start()
        return desk

    def load(self, slug: str) -> CityDesk:
        """Open a city's store and build its desk app, once. A newly loaded Station starts at
        once when the hub is already running."""
        if slug in self.desks:
            return self.desks[slug]
        layout = self.layout(slug)
        if layout is None:
            raise HubError(f"No city {slug!r} is here.")
        return self._load_layout(layout)

    def ensure(self, slug: str) -> CityDesk | None:
        """A city's desk, opening it if its layout is valid; None for an unknown slug."""
        if slug in self.desks:
            return self.desks[slug]
        if not city_file._SLUG_RE.match(slug):
            return None
        layout = self.layout(slug)
        if layout is None:
            return None
        return self._load_layout(layout)

    def add(self, name: str, state: str = "") -> str:
        """Make a new city's folders and mount it; returns its slug. ``state`` only prefills
        the Find page, so nothing is written into the city folder yet."""
        slug = slug_from_name(name)
        if not slug or not city_file._SLUG_RE.match(slug):
            raise HubError(
                "Enter the city's name, like Longmont or Fort Collins. The folder name is made "
                "from it with lowercase letters, digits and single hyphens."
            )
        layout = _plain_paths(self.cities_dir / slug, slug)
        if self.layout(slug) is not None or layout.folder.exists():
            raise HubError(f"A city named {name.strip()!r} is already here ({slug}).")
        layout.city_dir.mkdir(parents=True)
        layout.weekly_work.mkdir(parents=True)
        self.load(slug)
        return slug

    # ----- lifespan -------------------------------------------------------------------------

    def start(self) -> None:
        """Start every readable city's Station, opening each city's desk first.

        One city with a broken or locked desk.db must not take the whole hub down. The hub
        logs that city, keeps it out of the open desks, and starts the rest; the read-only
        hub pages will name the failed city.
        """
        for slug in self.slugs():
            try:
                self.load(slug).station.start()
            except (ReviewError, StationError, OSError, sqlite3.Error) as exc:
                logger.warning("could not start city %s: %s", slug, exc)
        # Only now, so load() during startup does not also start each Station.
        self.running = True

    def stop(self) -> None:
        """Stop every Station and close every city's store and the accounts."""
        self.running = False
        for desk in self.desks.values():
            desk.station.stop()
            desk.store.close()
        self.desks.clear()
        self.accounts.close()


class CityDispatcher:
    """The ASGI app mounted at ``/c``: pick the city by slug, then hand the request to its app.

    Starlette's Mount strips ``/c`` and sets ``root_path`` to it before calling this. The city's
    desk sees ``root_path`` ``/c/<slug>`` and the path inside the city, as a mounted app would.
    The lookup happens on every request, so a city added later answers without a restart.
    """

    def __init__(self, hub: Hub) -> None:
        self.hub = hub
        self.hub_logger = logger

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            raise RuntimeError(f"{scope['type']} is not served under /c")
        path = str(scope.get("path", ""))
        root = str(scope.get("root_path", "")).rstrip("/")
        if root and path.startswith(root):
            path = path[len(root) :]
        slug, _, rest = path.lstrip("/").partition("/")
        if not slug:
            response = PlainTextResponse("No city here.\n", status_code=404)
            await response(scope, receive, send)
            return
        try:
            desk = self.hub.ensure(slug)
        except (ReviewError, StationError, OSError, sqlite3.Error) as exc:
            self.hub_logger.warning("could not open city %s: %s", slug, exc)
            desk = None
            response = PlainTextResponse("This city's desk could not be opened.\n", status_code=503)
            await response(scope, receive, send)
            return
        if desk is None:
            response = PlainTextResponse("No city here.\n", status_code=404)
            await response(scope, receive, send)
            return
        child = dict(scope)
        child["root_path"] = f"{root}/{slug}"
        child["path"] = "/" + rest
        await desk.app(child, receive, send)


def make_hub_app(
    hub_db: str | Path, cities_dir: str | Path, *, no_schedule: bool = False
) -> FastAPI:
    """The desk for several cities: a city list, Add a city, and ``/c/<slug>/`` per city.

    ``hub_db`` holds the accounts only; each city's items live in its own ``desk.db``. One
    sign-in covers every city. The lifespan starts each city's Station and stops them all, and
    closes every store, on shutdown. ``no_schedule`` keeps every city's weekly job off its
    in-process schedule; weekly run folders always keep it off because their Windows tasks run
    it. Editor-driven runs and publishes still work."""
    hub = Hub(hub_db, cities_dir, no_schedule=no_schedule)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        hub.start()
        try:
            yield
        finally:
            hub.stop()

    app = FastAPI(
        title="CivicCast Brief editor desk",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.hub = hub
    app.state.token = hub.token

    @app.middleware("http")
    async def guard(request: Request, call_next):  # type: ignore[no-untyped-def]
        if not host_allowed(request.headers.get("host", "")):
            response: Response = PlainTextResponse(HOST_REFUSAL, status_code=400)
        elif request.method not in ("GET", "POST", "HEAD"):
            response = PlainTextResponse(
                "Use GET or POST.\n", status_code=405, headers={"Allow": "GET, POST"}
            )
        elif (size := _declared_size(request)) is None:
            response = PlainTextResponse("The Content-Length is not a size.\n", status_code=400)
        elif size > MAX_FORM_BYTES:
            response = PlainTextResponse("The form is too large.\n", status_code=413)
        elif _cross_site(request):
            response = PlainTextResponse(
                "Forbidden: cross-site request blocked.\n", status_code=403
            )
        elif is_open_path(_route_path(request)):
            response = await call_next(request)
        else:
            user = await run_in_threadpool(
                hub.accounts.user_for, request.cookies.get(SESSION_COOKIE)
            )
            if user is not None:
                request.state.user = user
                response = await call_next(request)
            elif request.method == "POST":
                response = PlainTextResponse("Sign in first: /sign-in\n", status_code=401)
            else:
                response = _redirect("/sign-in")
        response.headers.update(SECURITY_HEADERS)
        return response

    async def read_form(request: Request) -> dict[str, str] | None:
        form = {k: str(v) for k, v in (await request.form()).items()}
        return form if hub.token_ok(form) else None

    def bad_token() -> PlainTextResponse:
        return PlainTextResponse(
            "The form token is missing or wrong. Reload the desk and try again.\n",
            status_code=403,
        )

    def page(name: str, status: int = 200, **context: Any) -> HTMLResponse:
        context.setdefault("signed_in", True)
        context.setdefault("hub", True)
        if context["signed_in"]:
            context.setdefault("sidebar", hub.menu())
        html = hub.templates.get_template(name).render(token=hub.token, root="", **context)
        return HTMLResponse(html, status_code=status)

    def sign_in_page(error: str = "", email: str = "", status: int = 200) -> HTMLResponse:
        return page(
            "signin.html",
            status=status,
            title="Sign in",
            signed_in=False,
            first=not hub.accounts.has_owner(),
            error=error,
            email=email,
        )

    def with_session(token: str, to: str = "/") -> Response:
        response = _redirect(to)
        response.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=SESSION_SECONDS,
            path="/",
            secure=True,
            httponly=True,
            samesite="lax",
        )
        return response

    def refused(exc: AuthError, email: str) -> HTMLResponse:
        response = sign_in_page(error=str(exc), email=email, status=exc.status)
        if exc.retry_after is not None:
            response.headers["Retry-After"] = str(exc.retry_after)
        return response

    def cities_page(
        error: str = "",
        form: dict[str, str] | None = None,
        status: int = 200,
        scans: list[CityScan] | None = None,
    ) -> HTMLResponse:
        current = scans if scans is not None else hub.snapshot()
        return page(
            "hub.html",
            status=status,
            title="Cities",
            city_rows=hub.rows_by_need(current),
            failed_cities=[scan.name for scan in current if scan.failed],
            form=form or {},
            error=error,
            hub_current="cities",
            sidebar=hub.menu(current),
        )

    def queue_page(
        kind: str,
        city: str = "",
        show: str = "",
        tab: str = "",
        read: str = "",
        done: str = "",
        status: int = 200,
    ) -> HTMLResponse:
        scans = hub.snapshot()
        known = {scan.slug: scan.name for scan in scans}
        error = ""
        if city and city not in known:
            error = f"No city {city!r} is in this desk."
            status = 400
        if kind != "held" or tab not in dict(listing.HELD_TABS):
            tab = ""
        everything = [] if error else hub.list_rows(kind, city, "", scans)
        kinds = [plain.held_kind(row.held_entry) for row in everything]
        rows = [r for r, key in zip(everything, kinds, strict=True) if tab in ("", key)]
        total = len(rows)
        try:
            requested = int(show) if show else listing.PAGE_SIZE
        except ValueError:
            requested = listing.PAGE_SIZE
        limit = min(max(listing.PAGE_SIZE, requested), total) if total else 0
        visible_rows = rows[:limit]
        shown = str(limit) if limit > listing.PAGE_SIZE else ""
        listing.link_rows(visible_rows, f"/{kind}", {"tab": tab, "city": city, "show": shown}, read)
        held_sections: list[dict[str, Any]] = []
        held_tabs: list[dict[str, Any]] = []
        if kind == "held":
            for key, label in (("", "All"), *listing.HELD_TABS):
                query = urlencode({k: v for k, v in (("tab", key), ("city", city)) if v})
                count = kinds.count(key) if key else len(everything)
                held_tabs.append(
                    {
                        "key": key,
                        "label": label,
                        "count": count,
                        "url": f"/held?{query}" if query else "/held",
                    }
                )
                section_rows = [r for r in visible_rows if plain.held_kind(r.held_entry) == key]
                if section_rows:
                    held_sections.append(
                        {"key": key, "label": label, "count": count, "rows": section_rows}
                    )
        more_url = ""
        if limit < total:
            params: dict[str, Any] = {"show": min(limit + listing.PAGE_SIZE, total)}
            if city:
                params["city"] = city
            if tab:
                params["tab"] = tab
            more_url = f"/{kind}?{urlencode(params)}"
        label = {"held": "Held", "published": "Published", "killed": "Killed"}[kind]
        return page(
            "queue.html",
            status=status,
            title=label,
            kind=kind,
            label=label,
            rows=visible_rows,
            held_sections=held_sections,
            held_tabs=held_tabs,
            tab=tab,
            shown=shown,
            total=total,
            city_total=len(everything),
            city=city,
            city_name=known.get(city, ""),
            cities=[(scan.slug, scan.name) for scan in scans],
            failed_cities=[scan.name for scan in scans if scan.failed],
            error=error,
            more_url=more_url,
            flash=hub.flashes.get(done),
            hub_current=kind,
            sidebar=hub.menu(scans),
        )

    @app.get("/sign-in", response_class=HTMLResponse)
    def sign_in_get(request: Request) -> Response:
        if hub.accounts.user_for(request.cookies.get(SESSION_COOKIE)) is not None:
            return _redirect("/")
        return sign_in_page()

    @app.post("/sign-in")
    async def sign_in_post(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        email = form.get("email", "")
        try:
            token = await run_in_threadpool(
                hub.accounts.sign_in, email, form.get("password", ""), _address(request)
            )
        except AuthError as exc:
            return refused(exc, email)
        return with_session(token)

    @app.post("/sign-up")
    async def sign_up_post(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        email = form.get("email", "")
        if form.get("password", "") != form.get("confirm", ""):
            return sign_in_page(error="The two passwords differ.", email=email, status=400)
        try:
            token = await run_in_threadpool(
                hub.accounts.create_owner, email, form.get("password", ""), _address(request)
            )
        except AuthError as exc:
            return refused(exc, email)
        # A new owner starts at step 1. "/" would ask /setup, which skips a This computer step
        # that already passes and lands them on Cities (2026-11-25).
        return with_session(token, "/" if hub.slugs() else "/setup/computer")

    @app.post("/sign-out")
    async def sign_out_post(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        hub.accounts.sign_out(request.cookies.get(SESSION_COOKIE))
        response = _redirect("/sign-in")
        response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True)
        return response

    @app.get("/static/desk.js")
    def script() -> Response:
        return Response(
            (STATIC_DIR / "desk.js").read_text(encoding="utf-8"), media_type="text/javascript"
        )

    @app.get("/static/fonts/{name}")
    def font(name: str) -> Response:
        return font_response(name)

    @app.get("/", response_class=HTMLResponse)
    def home(
        notice: str = "",
        from_city: str = "",
        from_item: str = "",
        read: str = "",
        done: str = "",
    ) -> Response:
        # A new install has no city yet, so the desk opens on the setup wizard.
        scans = hub.snapshot()
        if not scans:
            return _redirect("/setup")
        waiting = hub.list_rows("today", scans=scans)
        listing.link_rows(waiting, "/", {}, read)
        return page(
            "today.html",
            title="Today",
            today_label=_today_label(),
            city_count=len(scans),
            waiting=waiting,
            site_problems=hub.site_problems(scans),
            failed_cities=[scan.name for scan in scans if scan.failed],
            hub_notice=hub.action_notice(notice, from_city, from_item),
            flash=hub.flashes.get(done),
            hub_current="today",
            sidebar=hub.menu(scans),
        )

    @app.get("/cities", response_class=HTMLResponse)
    def cities() -> HTMLResponse:
        return cities_page()

    @app.get("/held", response_class=HTMLResponse)
    def held(
        city: str = "", show: str = "", tab: str = "", read: str = "", done: str = ""
    ) -> HTMLResponse:
        return queue_page("held", city, show, tab, read, done)

    @app.get("/published", response_class=HTMLResponse)
    def published(city: str = "", show: str = "", read: str = "", done: str = "") -> HTMLResponse:
        return queue_page("published", city, show, read=read, done=done)

    @app.get("/killed", response_class=HTMLResponse)
    def killed(city: str = "", show: str = "", read: str = "", done: str = "") -> HTMLResponse:
        return queue_page("killed", city, show, read=read, done=done)

    @app.post("/stories/{action}")
    async def stories_action(action: str, request: Request) -> Response:
        """One press from a list: one row's button, or a button over the ticked rows."""
        if action not in listing.ALLOWED_FROM:
            return PlainTextResponse("Not found.\n", status_code=404)
        # Read once with room for every row of a long list; read_form gets this same form.
        raw = await request.form(max_fields=100_000)
        form = await read_form(request)
        if form is None:
            return bad_token()
        view, tab = form.get("view", ""), form.get("tab", "")
        city, show = form.get("city", ""), form.get("show", "")
        if (
            view not in ("today", "held", "published", "city")
            or tab not in ("", *dict(listing.HELD_TABS))
            or (city and city not in hub.slugs())
            or (view == "city" and not city)
            or (show and not (show.isascii() and show.isdigit() and len(show) < 7))
        ):
            return PlainTextResponse(
                "That list is not known. Reload the desk and try again.\n", status_code=400
            )
        picks = [str(value) for value in raw.getlist("pick")]

        def press() -> tuple[listing.Outcome, str]:
            before = hub.press_rows(view, city, tab)
            done = listing.run_batch(hub.desk_app, action, picks)
            return done, listing.next_anchor(before, hub.press_rows(view, city, tab), picks)

        # Off the event loop, so a city's locked file never stops the other pages.
        outcome, anchor = await run_in_threadpool(press)
        params = {"tab": tab, "city": "" if view == "city" else city, "show": show}
        params["done"] = hub.flashes.put(outcome)
        path = {"today": "/", "city": f"/c/{city}/"}.get(view, f"/{view}")
        query = urlencode({key: value for key, value in params.items() if value})
        return _redirect(f"{path}?{query}" + (f"#{anchor}" if anchor else ""))

    @app.get("/settings", response_class=HTMLResponse)
    def settings() -> HTMLResponse:
        scans = hub.snapshot()
        return page(
            "hub_settings.html",
            title="Settings",
            cities=[
                {"slug": scan.slug, "name": scan.name, "failed": scan.failed} for scan in scans
            ],
            failed_cities=[scan.name for scan in scans if scan.failed],
            hub_current="settings",
            sidebar=hub.menu(scans),
        )

    @app.post("/cities/add")
    async def add_city(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        name = form.get("name", "").strip()
        region = form.get("state", "").strip()
        if not name:
            return cities_page(error="Enter the city's name.", form=form, status=400)
        try:
            slug = hub.add(name, region)
        except HubError as exc:
            return cities_page(error=str(exc), form=form, status=400)
        params = {key: value for key, value in (("name", name), ("state", region)) if value}
        target = f"/c/{slug}/sources/find"
        return _redirect(f"{target}?{urlencode(params)}" if params else target)

    # ----- the setup wizard -----------------------------------------------------------------

    def city_specs() -> list[setup_wizard.CitySpec]:
        specs: list[setup_wizard.CitySpec] = []
        for layout in hub.layouts():
            setup = setup_wizard.read_setup(layout.folder, city_dir=layout.city_dir)
            specs.append(
                setup_wizard.CitySpec(
                    layout.slug,
                    layout.folder,
                    setup,
                    city_folder=layout.city_dir,
                )
            )
        return specs

    def display_name(spec: setup_wizard.CitySpec) -> str:
        return spec.setup.name or spec.slug

    def setup_page(name: str, step: str, status: int = 200, **context: Any) -> HTMLResponse:
        context["setup_steps"] = [
            {"key": key, "label": label, "number": number, "current": key == step}
            for number, (key, label) in enumerate(setup_wizard.STEPS, start=1)
        ]
        context.setdefault("title", "Set up")
        context.setdefault("hub_current", "settings")
        return page(name, status=status, **context)

    def first_unfinished(checks: list[setup_check.Check]) -> str:
        """The first step whose files (or the PC) do not yet meet its rule."""
        if not setup_wizard.computer_ready(checks, require_signin=False):
            return "computer"
        specs = city_specs()
        if not specs:
            return "cities"
        if any(not setup_wizard.has_sources(spec.city_dir) for spec in specs):
            return "find"
        if any(
            not setup_wizard.check_all_read(setup_wizard.read_proofs(spec.city_dir))
            for spec in specs
        ):
            return "check"
        if any(not setup_wizard.rosters(spec.city_dir) for spec in specs):
            return "rosters"
        return "models-voices"

    @app.get("/setup", response_class=HTMLResponse)
    async def setup_start() -> Response:
        checks = await run_in_threadpool(setup_check.run_checks)
        return _redirect(f"/setup/{first_unfinished(checks)}")

    def computer_step(checks: list[setup_check.Check], notice: str) -> HTMLResponse:
        return setup_page(
            "computer.html",
            "computer",
            title="This computer",
            checks=checks,
            notice=notice,
            setup_next_ready=setup_wizard.computer_ready(checks, require_signin=True),
            setup_blockers=setup_wizard.blocking_rows(checks),
        )

    @app.get("/setup/computer", response_class=HTMLResponse)
    async def setup_computer_get() -> HTMLResponse:
        checks = await run_in_threadpool(setup_check.run_checks)
        return computer_step(checks, "")

    @app.post("/setup/computer")
    async def setup_computer_post(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        signed_in = form.get("claude") == "1"
        checks = await run_in_threadpool(setup_check.run_checks, claude_signin=signed_in)
        notice = "Claude sign-in checked." if signed_in else "Checked again."
        return computer_step(checks, notice)

    def cities_step(
        text: str = "",
        errors: list[setup_wizard.LineError] | None = None,
        added: list[str] | None = None,
        kept: list[str] | None = None,
        failed: list[str] | None = None,
        status: int = 200,
    ) -> HTMLResponse:
        return setup_page(
            "setup_cities.html",
            "cities",
            status=status,
            title="Cities",
            text=text,
            errors=errors or [],
            added=added or [],
            kept=kept or [],
            failed=failed or [],
            city_rows=hub.rows(),
            setup_next_ready=bool(hub.slugs()),
        )

    @app.get("/setup/cities", response_class=HTMLResponse)
    def setup_cities_get() -> HTMLResponse:
        return cities_step()

    @app.post("/setup/cities")
    async def setup_cities_post(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        text = form.get("cities", "")
        good, bad_lines = setup_wizard.parse_cities(text)
        added: list[str] = []
        kept: list[str] = []
        failed: list[str] = []
        for city in good:
            layout = hub.layout(slug_from_name(city.name))
            if layout is not None:
                kept.append(city.name)
            else:
                try:
                    slug = hub.add(city.name, city.state)
                except HubError as exc:
                    failed.append(f"{city.name} ({exc})")
                    continue
                added.append(city.name)
                layout = hub.layout(slug)
                if layout is None:
                    failed.append(f"{city.name} (its folder could not be read back)")
                    continue
            # Keep a website already saved for this city when the typed line leaves it out.
            previous = setup_wizard.read_setup(layout.folder, city_dir=layout.city_dir)
            setup_wizard.write_setup(
                layout.folder,
                setup_wizard.CitySetup(city.name, city.state, city.website or previous.website),
            )
        return cities_step(
            text=text,
            errors=bad_lines,
            added=added,
            kept=kept,
            failed=failed,
            status=400 if bad_lines else 200,
        )

    def find_rows() -> list[dict[str, Any]]:
        jobs = hub.setup_jobs
        done = {row.slug: row for row in jobs.status()} if jobs.kind == "find" else {}
        rows: list[dict[str, Any]] = []
        for spec in city_specs():
            row = done.get(spec.slug)
            if row is not None:
                state, message, count = row.state, row.message, row.count
            elif setup_wizard.has_sources(spec.city_dir):
                state, message, count = "saved", "", setup_wizard.source_count(spec.city_dir)
            else:
                state, message, count = "waiting", "", 0
            rows.append(
                {
                    "slug": spec.slug,
                    "name": display_name(spec),
                    "state": state,
                    "message": message,
                    "count": count,
                }
            )
        return rows

    def find_step(status: int = 200) -> HTMLResponse:
        specs = city_specs()
        return setup_page(
            "setup_find.html",
            "find",
            status=status,
            title="Find sources",
            rows=find_rows(),
            running=hub.setup_jobs.running() and hub.setup_jobs.kind == "find",
            setup_next_ready=bool(specs)
            and all(setup_wizard.has_sources(spec.city_dir) for spec in specs),
        )

    @app.get("/setup/find", response_class=HTMLResponse)
    def setup_find_get() -> HTMLResponse:
        return find_step()

    @app.post("/setup/find")
    async def setup_find_post(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        todo = [spec for spec in city_specs() if not setup_wizard.has_sources(spec.city_dir)]
        hub.setup_jobs.start_find(todo)
        return _redirect("/setup/find")

    def check_step(error: str = "", status: int = 200) -> HTMLResponse:
        specs = city_specs()
        cities = [
            {
                "slug": spec.slug,
                "name": display_name(spec),
                "proofs": setup_wizard.read_proofs(spec.city_dir) or [],
            }
            for spec in specs
        ]
        jobs = hub.setup_jobs
        names = {spec.slug: display_name(spec) for spec in specs}
        job_rows = [
            {
                "slug": row.slug,
                "name": names.get(row.slug, row.slug),
                "state": row.state,
                "message": row.message,
            }
            for row in jobs.status()
        ]
        return setup_page(
            "setup_check.html",
            "check",
            status=status,
            title="Check sources",
            check_cities=cities,
            job_rows=job_rows,
            running=jobs.running() and jobs.kind == "check",
            error=error,
            setup_next_ready=bool(specs)
            and all(
                setup_wizard.check_all_read(setup_wizard.read_proofs(spec.city_dir))
                for spec in specs
            ),
        )

    @app.get("/setup/check", response_class=HTMLResponse)
    def setup_check_get() -> HTMLResponse:
        return check_step()

    @app.post("/setup/check")
    async def setup_check_post(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        if form.get("action") == "leave-out":
            slug = form.get("slug", "")
            layout = hub.layout(slug)
            if layout is None:
                return check_step(error=f"No city {slug!r} is here.", status=404)
            if hub.setup_jobs.running():
                return check_step(
                    error="Wait until the current Find or Check finishes, then leave the city out.",
                    status=409,
                )
            left_out = hub.cities_dir / "_left-out"
            left_out.mkdir(exist_ok=True)
            target = left_out / layout.folder.name
            if target.exists():
                return check_step(error=f"{target} is already there.", status=400)
            desk = hub.desks.pop(slug, None)
            if desk is not None:
                desk.station.stop()
                desk.store.close()
            try:
                layout.folder.rename(target)
            except OSError as exc:
                # Put the city back so its desk and Station work again.
                with suppress(ReviewError, StationError, OSError, sqlite3.Error):
                    hub.load(slug)
                return check_step(error=f"Could not move {slug}: {exc}", status=500)
            return _redirect("/setup/check")
        hub.setup_jobs.start_check(city_specs())
        return _redirect("/setup/check")

    def rosters_step(error: str = "", status: int = 200) -> HTMLResponse:
        specs = city_specs()
        cities = [
            {
                "slug": spec.slug,
                "name": display_name(spec),
                "rosters": setup_wizard.rosters(spec.city_dir),
                "rows": setup_wizard.roster_body_rows(spec.city_dir),
            }
            for spec in specs
        ]
        jobs = hub.setup_jobs
        names = {spec.slug: display_name(spec) for spec in specs}
        job_rows = [
            {
                "slug": row.slug,
                "name": names.get(row.slug, row.slug),
                "state": row.state,
                "message": row.message,
                "count": row.count,
            }
            for row in jobs.status()
        ]
        return setup_page(
            "setup_rosters.html",
            "rosters",
            status=status,
            title="Rosters",
            roster_cities=cities,
            job_rows=job_rows,
            running=jobs.running() and jobs.kind == "rosters",
            error=error,
            setup_next_ready=bool(cities) and all(city["rosters"] for city in cities),
        )

    @app.get("/setup/rosters", response_class=HTMLResponse)
    def setup_rosters_get() -> HTMLResponse:
        return rosters_step()

    @app.post("/setup/rosters")
    async def setup_rosters_post(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        hub.setup_jobs.start_rosters(city_specs())
        return _redirect("/setup/rosters")

    def models_step(notice: str = "") -> HTMLResponse:
        specs = city_specs()
        first = specs[0] if specs else None
        city_dir = first.city_dir if first is not None else None
        return setup_page(
            "setup_models_voices.html",
            "models-voices",
            title="Models and voices",
            notice=notice,
            first={"slug": first.slug, "name": display_name(first)} if first else None,
            models=setup_wizard.model_rows(city_dir),
            voice=setup_wizard.voice_summary(city_dir),
        )

    @app.get("/setup/models-voices", response_class=HTMLResponse)
    def setup_models_get() -> HTMLResponse:
        return models_step()

    @app.post("/setup/models-voices")
    async def setup_models_post(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        specs = city_specs()
        if not specs:
            return models_step("Add a city on the Cities step first.")
        lines = setup_wizard.copy_settings(
            specs[0].city_dir,
            [spec.city_dir for spec in specs[1:]],
            names={spec.city_dir: display_name(spec) for spec in specs},
        )
        notice = " ".join(lines) or "Every other city already has the same files."
        return models_step(notice)

    # ----- the Website step -----------------------------------------------------------------

    def website_defaults() -> dict[str, str]:
        """The form's starting values: the first city's saved site.json, else the patterns."""
        specs = city_specs()
        if specs:
            first = specs[0]
            settings, _ = site_settings.for_city(first.folder / "desk.db", first.city_dir)
            if settings.target != "none":

                def back(text: str) -> str:
                    return text.replace(first.slug, "{slug}") if first.slug else text

                return {
                    "target": settings.target,
                    "base_url": back(settings.base_url),
                    "media_base_url": back(settings.media_base_url),
                    "out": back(settings.out),
                    "media_out": back(settings.media_out),
                    "project": back(settings.project),
                    "bucket": back(settings.bucket),
                    "prefix": back(settings.prefix),
                    "account": settings.account,
                }
        return {
            "target": "none",
            "base_url": "",
            "media_base_url": "",
            "out": "",
            "media_out": "",
            "project": "civiccast-brief-{slug}",
            "bucket": "",
            "prefix": "{slug}/",
            "account": "",
        }

    def website_rows(values: dict[str, str]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for spec in city_specs():
            settings = site_settings.resolve(values, spec.slug)
            if settings.target == "folder":
                fields = [
                    ("Web root", settings.out),
                    ("Media folder", settings.media_out),
                    ("Site address", settings.base_url),
                    ("Media address", settings.media_base_url),
                ]
            elif settings.target == "cloudflare":
                fields = [
                    ("Site address", settings.base_url),
                    ("Pages project", settings.project),
                    ("Bucket", settings.bucket),
                    ("Prefix", settings.prefix),
                    ("Media address", settings.media_base_url),
                    ("Account id", settings.account or "—"),
                ]
            else:
                fields = []
            rows.append(
                {
                    "slug": spec.slug,
                    "name": display_name(spec),
                    "target": settings.target,
                    "fields": fields,
                    "errors": site_settings.validate(settings),
                }
            )
        return rows

    def website_step(
        values: dict[str, str],
        *,
        notice: str = "",
        cloudflare: tuple[bool, bool] | None = None,
        status: int = 200,
    ) -> HTMLResponse:
        return setup_page(
            "setup_website.html",
            "website",
            status=status,
            title="Website",
            form=values,
            rows=website_rows(values),
            notice=notice,
            cloudflare=cloudflare,
            setup_next_ready=bool(city_specs()),
        )

    @app.get("/setup/website", response_class=HTMLResponse)
    def setup_website_get(notice: str = "") -> HTMLResponse:
        text = "Saved the website settings." if notice == "saved" else ""
        return website_step(website_defaults(), notice=text)

    @app.post("/setup/website")
    async def setup_website_post(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        values = {key: str(form.get(key, "")) for key in website_defaults()}
        if form.get("action") == "check":
            present = await run_in_threadpool(site_settings.credential_exists)
            npx = await run_in_threadpool(site_settings.npx_present)
            return website_step(values, cloudflare=(present, npx))
        specs = city_specs()
        resolved = [(spec, site_settings.resolve(values, spec.slug)) for spec in specs]
        if any(site_settings.validate(settings) for _, settings in resolved):
            return website_step(values, status=400)
        for spec, typed in resolved:
            # The form does not ask for a live city's voices, so what it has now is kept.
            now, _ = site_settings.for_city(spec.folder / "desk.db", spec.city_dir)
            settings = replace(
                typed,
                audio_engine=now.audio_engine,
                audio_fallback_engine=now.audio_fallback_engine,
            )
            site_settings.save(spec.folder / site_settings.SETTINGS_NAME, settings)
            # Read back: a folder with a weekly script updates the site only where that runs.
            settings, warning = site_settings.for_city(spec.folder / "desk.db", spec.city_dir)
            desk = hub.desks.get(spec.slug)
            if desk is not None:
                desk.station.set_publish(
                    site_settings.publish_steps(
                        settings, spec.city_dir, desk.store.path, desk.weekly_work
                    ),
                    site_problem(settings, warning),
                )
        return _redirect("/setup/website?notice=saved")

    # ----- the Test step --------------------------------------------------------------------

    def test_rows() -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for spec in city_specs():
            state, message, run_id = hub.test_state(spec)
            rows.append(
                {
                    "slug": spec.slug,
                    "name": display_name(spec),
                    "state": state,
                    "message": message,
                    "run_id": run_id,
                }
            )
        return rows

    def test_step(status: int = 200, error: str = "") -> HTMLResponse:
        rows = test_rows()
        return setup_page(
            "setup_test.html",
            "test",
            status=status,
            title="Test",
            rows=rows,
            running=hub.test_jobs.running(),
            error=error,
            setup_next_ready=bool(rows) and all(row["state"] == "ok" for row in rows),
        )

    @app.get("/setup/test", response_class=HTMLResponse)
    def setup_test_get() -> HTMLResponse:
        return test_step()

    @app.post("/setup/test")
    async def setup_test_post(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        # A weekly-run city runs from its own Windows task; the wizard does not start it.
        weekly = {layout.slug for layout in hub.layouts() if layout.weekly_run}
        hub.test_jobs.start([spec for spec in city_specs() if spec.slug not in weekly])
        return _redirect("/setup/test")

    # ----- the Every week step --------------------------------------------------------------

    def weekly_defaults() -> dict[str, str]:
        specs = city_specs()
        job = weekly_job.DEFAULT
        if specs:
            try:
                job = weekly_job.load(specs[0].city_dir)
            except weekly_job.WeeklyJobError:
                job = weekly_job.DEFAULT
        values = weekly_job.form_values(job)
        values["diarize"] = "1" if job.diarize else ""
        return values

    def task_status() -> tuple[weekly_task.TaskStatus | None, str]:
        try:
            return weekly_task.status(hub.task_runner), ""
        except weekly_task.WeeklyTaskError as exc:
            return None, str(exc)

    def weekly_rows() -> list[dict[str, Any]]:
        now = datetime.now().astimezone()
        rows: list[dict[str, Any]] = []
        for spec in city_specs():
            row: dict[str, Any] = {
                "slug": spec.slug,
                "name": display_name(spec),
                "enabled": False,
                "next_at": None,
                "problem": "",
            }
            try:
                job = weekly_job.load(spec.city_dir)
            except weekly_job.WeeklyJobError as exc:
                row["problem"] = f"weekly.json could not be read: {exc}"
                rows.append(row)
                continue
            row["enabled"] = job.enabled
            if job.enabled:
                try:
                    row["next_at"] = job.schedule.next_after(now)
                except weekly_job.WeeklyJobError as exc:
                    row["problem"] = str(exc)
            rows.append(row)
        return rows

    def weekly_step(
        form: dict[str, str] | None = None,
        *,
        notice: str = "",
        error: str = "",
        status: int = 200,
        replace_ready: bool = False,
    ) -> HTMLResponse:
        rows = weekly_rows()
        task, task_error = task_status()
        return setup_page(
            "setup_weekly.html",
            "weekly",
            status=status,
            title="Every week",
            form={**weekly_defaults(), **(form or {})},
            rows=rows,
            task=task,
            task_error=task_error,
            other_desk=weekly_task.other_desk(task, hub.cities_dir) if task else "",
            replace_ready=replace_ready,
            notice=notice,
            error=error,
            weekdays=WEEKDAYS,
            setup_next_ready=bool(rows)
            and all(row["enabled"] for row in rows)
            and task is not None
            and task.installed,
        )

    @app.get("/setup/weekly", response_class=HTMLResponse)
    def setup_weekly_get(notice: str = "") -> HTMLResponse:
        return weekly_step(notice=WEEKLY_NOTICES.get(notice, ""))

    @app.post("/setup/weekly")
    async def setup_weekly_post(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        action = form.get("action", "save")
        if action in ("install", "remove"):
            task, _task_error = task_status()
            elsewhere = weekly_task.other_desk(task, hub.cities_dir) if task else ""
            if elsewhere and form.get("replace") != "1":
                if action == "install":
                    error = (
                        f"The Windows task now runs the cities in {elsewhere}. Setting it up "
                        "here replaces it, and those cities stop running every hour. Press the "
                        "button again to replace it."
                    )
                else:
                    error = (
                        f"The Windows task now runs the cities in {elsewhere}. Removing it stops "
                        "those cities running every hour. Press the button again to remove it."
                    )
                return weekly_step(form=dict(form), error=error, status=409, replace_ready=True)
        if action == "install":
            try:
                weekly_task.install(sys.executable, hub.cities_dir, hub.task_runner)
            except weekly_task.WeeklyTaskError as exc:
                return weekly_step(form=dict(form), error=str(exc), status=500)
            return _redirect("/setup/weekly?notice=installed")
        if action == "remove":
            try:
                weekly_task.remove(hub.task_runner)
            except weekly_task.WeeklyTaskError as exc:
                return weekly_step(form=dict(form), error=str(exc), status=500)
            return _redirect("/setup/weekly?notice=removed")
        specs = city_specs()
        if not specs:
            return weekly_step(
                form=dict(form), error="Add a city on the Cities step first.", status=400
            )
        diarize = str(form.get("diarize", "")).strip().lower() in ("1", "on", "true", "yes")
        planned: list[tuple[setup_wizard.CitySpec, weekly_job.WeeklyJob]] = []
        try:
            for spec in specs:
                try:
                    existing = weekly_job.load(spec.city_dir)
                except weekly_job.WeeklyJobError:
                    existing = weekly_job.DEFAULT
                job = weekly_job.WeeklyJob(
                    enabled=True,
                    day=str(form.get("day", "")),
                    at=str(form.get("time", "")),
                    zone=str(form.get("timezone", "")),
                    days=existing.days,
                    diarize=diarize,
                )
                weekly_job.validate(job)
                planned.append((spec, job))
        except weekly_job.WeeklyJobError as exc:
            return weekly_step(form=dict(form), error=f"Not saved: {exc}", status=400)
        for spec, job in planned:
            try:
                weekly_job.save(spec.city_dir, job)
            except (OSError, weekly_job.WeeklyJobError) as exc:
                return weekly_step(form=dict(form), error=f"Not saved: {exc}", status=400)
            desk = hub.desks.get(spec.slug)
            if desk is not None:
                desk.station.reconfigure(
                    steps=weekly_job.job_steps(
                        job, desk.city_dir, desk.store.path, desk.weekly_work
                    ),
                    schedule=job.schedule,
                    scheduled=desk.allow_schedule,
                )
        return _redirect("/setup/weekly?notice=saved")

    # ----- the Everything works step --------------------------------------------------------
    #
    # Every row is read from the files and the dbs at page load, with the same functions the
    # earlier steps use; nothing is stored. A row is OK, or Needs work with one plain sentence
    # and one link to the page that fixes it.

    def done_row(label: str, ok: bool, sentence: str, link: str, link_text: str) -> dict[str, Any]:
        return {
            "label": label,
            "ok": ok,
            "sentence": sentence,
            "link": link,
            "link_text": link_text,
        }

    def sources_row(spec: setup_wizard.CitySpec) -> dict[str, Any]:
        sources_link = f"/c/{spec.slug}/sources"
        count = setup_wizard.source_count(spec.city_dir)
        if count == 0:
            return done_row("Sources", False, "No sources are saved yet.", sources_link, "Sources")
        proofs = setup_wizard.read_proofs(spec.city_dir)
        files = f"{count} source" + ("" if count == 1 else "s")
        if setup_wizard.check_all_read(proofs):
            return done_row("Sources", True, f"{files}, all read.", sources_link, "Sources")
        if proofs is None:
            why = f"{files}, but they are not checked yet."
        else:
            not_read = [
                str(row.get("body") or "a body") for row in proofs if row.get("ok") is not True
            ]
            why = "NOT READ: " + ", ".join(not_read) + "."
        return done_row("Sources", False, why, sources_link, "Sources")

    def rosters_row(spec: setup_wizard.CitySpec) -> dict[str, Any]:
        rosters = setup_wizard.rosters(spec.city_dir)
        missing = [
            str(row["body"])
            for row in setup_wizard.roster_body_rows(spec.city_dir)
            if not row["file"] or row["members"] == 0
        ]
        if missing:
            return done_row(
                "Rosters",
                False,
                "No members for: " + ", ".join(missing) + ".",
                "/setup/rosters",
                "Rosters",
            )
        if not rosters:
            return done_row("Rosters", False, "No roster file yet.", "/setup/rosters", "Rosters")
        members = sum(len(roster.get("members") or []) for roster in rosters)
        files = f"{len(rosters)} roster file" + ("" if len(rosters) == 1 else "s")
        people = f"{members} member" + ("" if members == 1 else "s")
        return done_row("Rosters", True, f"{files}, {people}.", "/setup/rosters", "Rosters")

    def test_brief_row(spec: setup_wizard.CitySpec) -> dict[str, Any]:
        state, message, _ = hub.test_state(spec)
        if state == "ok":
            return done_row(
                "Test brief", True, "A test brief is waiting in Items.", f"/c/{spec.slug}/", "Items"
            )
        if state == "waiting":
            why = "No test run yet."
        else:
            why = message or "The test run did not pass."
        return done_row("Test brief", False, why, "/setup/test", "Test")

    def weekly_row(spec: setup_wizard.CitySpec) -> dict[str, Any]:
        try:
            job = weekly_job.load(spec.city_dir)
        except weekly_job.WeeklyJobError as exc:
            return done_row(
                "Every week",
                False,
                f"weekly.json could not be read: {exc}",
                "/setup/weekly",
                "Every week",
            )
        if not job.enabled:
            return done_row(
                "Every week", False, "The weekly schedule is off.", "/setup/weekly", "Every week"
            )
        try:
            next_at = job.schedule.next_after(datetime.now().astimezone())
        except weekly_job.WeeklyJobError as exc:
            return done_row("Every week", False, str(exc), "/setup/weekly", "Every week")
        when = next_at.strftime("%a %Y-%m-%d %H:%M %Z")
        return done_row(
            "Every week",
            True,
            f"Every {job.day.strip().capitalize()} at {job.at} ({job.zone}); next {when}.",
            "/setup/weekly",
            "Every week",
        )

    def website_row(spec: setup_wizard.CitySpec) -> dict[str, Any]:
        settings, warning = site_settings.for_city(spec.folder / "desk.db", spec.city_dir)
        if warning:
            return done_row("Website", False, warning, "/setup/website", "Website")
        if settings.target == "none":
            return done_row(
                "Website", True, "No website (your choice).", "/setup/website", "Website"
            )
        desk = hub.load(spec.slug)
        _, _, out = site_settings.build_folders(desk.store.path)
        index = out / "index.html"
        if not index.is_file():
            if not desk.store.list_items("published"):
                # publish() only builds the site once a brief is published (weekly/run.py:1047),
                # so this is the desk doing its job, not a failed step.
                return done_row(
                    "Website",
                    True,
                    "The website is built after you publish a brief on the desk.",
                    f"/c/{spec.slug}/",
                    "Items",
                )
            return done_row(
                "Website",
                False,
                "The website is chosen but has not been built yet.",
                "/setup/website",
                "Website",
            )
        built = (
            datetime.fromtimestamp(index.stat().st_mtime).astimezone().strftime("%Y-%m-%d %H:%M")
        )
        if settings.target == "folder" and not (Path(settings.out) / "index.html").is_file():
            return done_row(
                "Website",
                False,
                f"The website was built {built}, but the web root {settings.out} has no index.html.",
                "/setup/website",
                "Website",
            )
        return done_row(
            "Website", True, f"The website was built {built}.", "/setup/website", "Website"
        )

    @app.get("/setup/done", response_class=HTMLResponse)
    async def setup_done_get() -> HTMLResponse:
        checks = await run_in_threadpool(setup_check.run_checks)
        task, task_error = task_status()
        if setup_wizard.computer_ready(checks, require_signin=False):
            computer = done_row(
                "This computer", True, "This computer is ready.", "/setup/computer", "This computer"
            )
        else:
            blockers = ", ".join(setup_wizard.blocking_rows(checks))
            computer = done_row(
                "This computer",
                False,
                f"Still to do: {blockers}.",
                "/setup/computer",
                "This computer",
            )
        if task_error:
            task_row = done_row(
                "Windows task",
                False,
                f"Could not read the Windows task: {task_error}",
                "/setup/weekly",
                "Every week",
            )
        elif task is not None and task.installed:
            elsewhere = weekly_task.other_desk(task, hub.cities_dir)
            if elsewhere:
                task_row = done_row(
                    "Windows task",
                    False,
                    f"The Windows task runs another desk's cities ({elsewhere}), so these "
                    "cities run only while this desk is open.",
                    "/setup/weekly",
                    "Every week",
                )
            else:
                when = (
                    task.next_run.strftime("%a %Y-%m-%d %H:%M %Z")
                    if task.next_run
                    else "not scheduled"
                )
                task_row = done_row(
                    "Windows task",
                    True,
                    f"The Windows task is set up; next run {when}.",
                    "/setup/weekly",
                    "Every week",
                )
        else:
            task_row = done_row(
                "Windows task",
                False,
                "The Windows task is not set up.",
                "/setup/weekly",
                "Every week",
            )
        blocks = [
            {
                "slug": spec.slug,
                "name": display_name(spec),
                "rows": [
                    sources_row(spec),
                    rosters_row(spec),
                    test_brief_row(spec),
                    weekly_row(spec),
                    website_row(spec),
                ],
            }
            for spec in city_specs()
        ]
        rows = [computer, task_row, *(row for block in blocks for row in block["rows"])]
        needs = sum(1 for row in rows if not row["ok"])
        if needs == 0:
            headline = "Everything works."
        else:
            headline = (
                f"{needs} thing"
                + ("" if needs == 1 else "s")
                + (" needs" if needs == 1 else " need")
                + " work."
            )
        return setup_page(
            "setup_done.html",
            "done",
            title="Everything works",
            headline=headline,
            needs=needs,
            global_rows=[computer, task_row],
            blocks=blocks,
        )

    app.mount("/c", CityDispatcher(hub))
    return app
