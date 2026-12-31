"""The editor desk: a FastAPI app served on 127.0.0.1 only.

Pages:
  - ``/``: the items, by state (review, held, published, killed);
  - ``/items/<id>``: one episode or article, with Save, Publish, Hold, Kill, Redraft and, for an
    episode, Regenerate audio;
  - ``/settings``: which model writes each task, per body;
  - ``/city``: the city's name, short web name, state and contact emails (city.json).
  - ``/sources``: the city's meeting sources (add, edit, remove).
  - ``/sources/find``: search a city's site and the meeting platforms, then add what was found.
  - ``/setup/computer``: what this PC has for CivicCast Brief, and what to do about anything
    missing (``civiccast_brief.setup_check``).

Jinja2 autoescaping is on, so editor text is shown as text. A small script (``/static/desk.js``)
shows "Working..." on the pressed button; every action also ends on a page that says what
happened, so the desk works without the script.

Every page but ``/sign-in`` needs a signed-in editor (see ``auth.py``, ported from
TownReporter). The first account made on a desk owns it; after that, sign-up is closed.

Three guards keep other pages open in the same browser from using the desk:
  - every POST must carry the form token that the desk prints in its forms. The token is random
    and is made when the app starts. A page on another site cannot read it;
  - a browser request from another site or a sibling subdomain (Sec-Fetch-Site other than
    same-origin or none, unless it is a top-level GET) is refused, as TownReporter refuses it;
  - the Host header must name this computer or a name the owner set (``hosts.py``), which stops
    DNS-rebinding pages.
The desk also refuses to be framed, so a page cannot place its buttons over this one.
"""

from __future__ import annotations

import dataclasses
import hmac
import json
import logging
import re
import secrets
import shlex
import sys
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from jinja2 import Environment, FileSystemLoader
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from civiccast_brief import __version__, setup_check
from civiccast_brief import city as city_file
from civiccast_brief import models as model_settings
from civiccast_brief import sources as city_sources
from civiccast_brief.agent_ready import mount_public_discovery
from civiccast_brief.citybuild.youtube import ChannelError, resolve_channel
from civiccast_brief.hosts import REFUSAL as HOST_REFUSAL
from civiccast_brief.hosts import host_allowed
from civiccast_brief.review import (
    desk,
    listing,
    live_tasks,
    plain,
    setup_steps,
    setup_wizard,
    site_settings,
    voices,
    weekly_job,
    weekly_summary,
)
from civiccast_brief.review.auth import SESSION_COOKIE, SESSION_SECONDS, AuthError, DeskAuth
from civiccast_brief.review.store import (
    ALWAYS,
    IF_PUBLIC,
    STATUSES,
    DeskItem,
    ReviewError,
    ReviewStore,
    StatusChanged,
    TextChanged,
)
from civiccast_brief.station.runner import WEEKDAYS, Station
from civiccast_brief.weekly import on_site, rosterfill
from civiccast_brief.weekly.on_site import OnSite

logger = logging.getLogger(__name__)

BIND_HOST: Final = "127.0.0.1"
DEFAULT_PORT: Final = 8765
MAX_FORM_BYTES: Final = 2 * 1024 * 1024
#: Paths a visitor reaches before signing in.
OPEN_PATHS: Final = frozenset({"/sign-in", "/sign-up", "/static/desk.js"})
#: Read-only Level 0/2 discovery routes served without editor sign-in (GET/HEAD only).
PUBLIC_DISCOVERY_PATHS: Final = frozenset(
    {"/health", "/robots.txt", "/llms.txt", "/api/public/info", "/api/public/openapi.json"}
)
STATIC_FONT_NAMES: Final = frozenset(
    {
        "bricolage-grotesque-500-normal-latin-ext.woff2",
        "bricolage-grotesque-500-normal-latin.woff2",
        "bricolage-grotesque-700-normal-latin-ext.woff2",
        "bricolage-grotesque-700-normal-latin.woff2",
        "bricolage-grotesque-800-normal-latin-ext.woff2",
        "bricolage-grotesque-800-normal-latin.woff2",
        "literata-400-normal-latin-ext.woff2",
        "literata-400-normal-latin.woff2",
        "literata-500-normal-latin-ext.woff2",
        "literata-500-normal-latin.woff2",
    }
)
HERE: Final = Path(__file__).parent
TEMPLATE_DIR: Final = HERE / "templates"
STATIC_DIR: Final = HERE / "static"
STATIC_FONTS_DIR: Final = STATIC_DIR / "fonts"


def is_open_path(path: str) -> bool:
    """Paths a visitor reaches before signing in, including font requests."""
    return path in OPEN_PATHS or path == "/static/fonts" or path.startswith("/static/fonts/")


def font_response(name: str) -> Response:
    """Serve one of the desk's local fonts, and nothing else."""
    if name not in STATIC_FONT_NAMES:
        return PlainTextResponse("Not found.\n", status_code=404)
    return FileResponse(STATIC_FONTS_DIR / name, media_type="font/woff2")


RegenerateCallback = Callable[[DeskItem], None]

_SOURCE_ID: Final = re.compile(
    r"^(primegov|youtube|granicus|cablecast|webpage|gdrive|civicclerk|escribe|civicweb|civicplus|laserfiche):[A-Za-z0-9._/:~%?=&-]{1,500}$"
)
_ITEM_ACTIONS: Final = ("save", "publish", "unpublish", "hold", "kill", "redraft", "regenerate")
_CSP: Final = (
    "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; font-src 'self'; "
    "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
)
SECURITY_HEADERS: Final = {
    "Content-Security-Policy": _CSP,
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
}
STATE_HELP: Final = {
    "review": "Waiting for the editor.",
    "held": "Set aside until you publish it.",
    "killed": "Will not run. Edit or redraft it to bring it back to review.",
    "published": "Published.",
}


def _duration(seconds: float) -> str:
    """12 s, 4 min 05 s, 1 h 02 min."""
    whole = round(seconds)
    if whole < 60:
        return f"{whole} s"
    if whole < 3600:
        return f"{whole // 60} min {whole % 60:02d} s"
    return f"{whole // 3600} h {whole % 3600 // 60:02d} min"


_MONTHS: Final = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


def local_time(value: str | None) -> str:
    """Show a stored ISO timestamp in local time, e.g. 2026-11-05 23:41 MST."""
    if not value:
        return ""
    return datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d %H:%M %Z")


def short_time(value: str | None) -> str:
    """Show a stored timestamp as Dec 18, 9:50 AM in the computer's local time."""
    if not value:
        return ""
    try:
        parsed = datetime.fromisoformat(value).astimezone()
    except ValueError:
        return str(value)
    hour = parsed.hour % 12 or 12
    meridiem = "AM" if parsed.hour < 12 else "PM"
    return f"{_MONTHS[parsed.month - 1]} {parsed.day}, {hour}:{parsed.minute:02d} {meridiem}"


#: One answer for every city's desk in this program.
LIVE_TASKS: Final = live_tasks.LiveTasks()
NO_WEBSITE: Final = "this desk has no website set up for the city"
TEXT_CHANGED: Final = (
    "The text changed after you opened this page, so nothing was {what}. The new text is below. "
    "Read it, then press again."
)
STATUS_CHANGED: Final = (
    "This item was {before} when you opened this page and is now {now}, so nothing was saved. "
    "What Save does now is said below the text. Read it, then press again."
)
_STATUS_WORDS: Final = {"review": "in review"}
#: What a notice says about the site when this desk does not update it itself.
WEEKLY_ONLY: Final = {
    "published": " It goes on the site with the next weekly run.",
    "saved_published": " The change goes on the site with the next weekly run.",
    "unpublished": " It comes off the site with the next weekly run.",
    "killed": " If it is on the site, it comes off with the next weekly run.",
}


def item_notice(code: str, item: DeskItem, *, site: str | None = None) -> tuple[str, bool] | None:
    """Map a notice code from the query string to (text, is_error). Unknown codes give None.

    ``site`` is where the change stands on the public site now, for a desk that updates the site
    itself ("" when readers never saw the item); None for a desk that leaves it to the weekly
    run."""
    when = local_time(item.published_at)
    if site is None:
        soon = WEEKLY_ONLY.get(code, "")
    else:
        soon = f" {site}" if site else ""
    texts = {
        "saved_unchanged": f"Saved. Nothing changed. State: {item.status}.",
        "saved_review": "Saved. The item is in review. Publish it when it is ready.",
        "saved_reset": "Saved. The item went back to review; publish it again before export.",
        "published": f"Published at {when}.{soon}",
        "saved_published": f"Saved and published again at {when}.{soon}",
        "unpublished": f"Unpublished. It is held; publish it to put it back.{soon}",
        "already_published": f"Already published at {when}. Nothing changed.",
        "held": "Held. Publish it to put it on the site.",
        "already_held": "Already held. Nothing changed.",
        "already_decided": "This story was already decided. Nothing changed.",
        "killed": f"Killed. Edit or redraft it to bring it back.{soon}",
        "already_killed": "Already killed. Nothing changed.",
        "redrafted": "Redrafted with your note. The new draft is below, in review.",
        "regenerate_requested": "Audio regeneration requested. The request is listed below.",
    }
    if code in texts:
        return texts[code], False
    if code == "regenerate_failed":
        return "Audio regeneration failed. The server log has the details.", True
    return None


def _cross_site(request: Request) -> bool:
    """A scripted request from another site or a sibling subdomain (TownReporter's rule)."""
    site = request.headers.get("sec-fetch-site")
    if not site or site in ("same-origin", "none"):
        return False
    dest = request.headers.get("sec-fetch-dest")
    top_level_get = (
        request.headers.get("sec-fetch-mode") == "navigate"
        and request.method in ("GET", "HEAD")
        and dest not in ("object", "embed")
    )
    return not top_level_get


def _address(request: Request) -> str:
    """The visitor's address, which the sign-in throttle counts by.

    No header is read here, because any caller can send one. Behind a web server on this computer
    :func:`serve` has already put the address that server saw in ``request.client``.
    """
    return request.client.host if request.client else ""


class FormLimit:
    """Refuses a request body over :data:`MAX_FORM_BYTES`, for the desk and the hub.

    A body that says its size is refused before it is read. One sent in chunks says none, so what
    arrives is counted, and nothing past the limit is read: the page is told the caller hung up,
    and what it then answers is replaced by the refusal.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        too_large = PlainTextResponse("The form is too large.\n", status_code=413)
        size = Headers(scope=scope).get("content-length") or "0"
        if not re.fullmatch(r"[0-9]{1,18}", size):
            refusal = PlainTextResponse("The Content-Length is not a size.\n", status_code=400)
            await refusal(scope, receive, send)
            return
        if int(size) > MAX_FORM_BYTES:
            await too_large(scope, receive, send)
            return
        arrived = 0

        async def counted() -> Message:
            nonlocal arrived
            if arrived <= MAX_FORM_BYTES:
                message = await receive()
                arrived += len(message.get("body", b""))
            return message if arrived <= MAX_FORM_BYTES else {"type": "http.disconnect"}

        async def answer(message: Message) -> None:
            if arrived <= MAX_FORM_BYTES:
                await send(message)

        try:
            await self.app(scope, counted, answer)
        except Exception:
            if arrived <= MAX_FORM_BYTES:
                raise
        if arrived > MAX_FORM_BYTES:
            await too_large(scope, receive, send)


def article_from_form(article: Mapping[str, Any], form: Mapping[str, str]) -> dict[str, Any]:
    """The article with the editor's headline, dek, headings and paragraph text from the form."""
    new = json.loads(json.dumps(article))
    new["headline"] = form.get("headline", new.get("headline", ""))
    new["dek"] = form.get("dek", new.get("dek", ""))
    for s_no, section in enumerate(new.get("sections") or []):
        if f"s{s_no}_heading" in form:
            section["heading"] = form[f"s{s_no}_heading"]
        for p_no, paragraph in enumerate(section.get("paragraphs") or []):
            key = f"s{s_no}_p{p_no}"
            if key in form:
                paragraph["text"] = form[key]
    return new


def typed_text(form: Mapping[str, str]) -> str:
    """All that an edit form held, as plain text to copy from. A changed article may have other
    paragraphs, so what was typed must not be put back in its fields: it would land on another
    paragraph's citations."""
    parts: list[str] = []
    for name, value in form.items():
        if place := re.fullmatch(r"s(\d+)_(?:heading|p(\d+))", name):
            label = f"Section {int(place[1]) + 1}, "
            label += "heading" if place[2] is None else f"paragraph {int(place[2]) + 1}"
        elif name.startswith("speaker:"):
            label = f"Speaker {name.removeprefix('speaker:')}"
        elif name in ("headline", "dek", "script"):
            label = name.capitalize()
        else:
            continue
        parts.append(f"{label}:\n{value}")
    return "\n\n".join(parts)


class DeskApp:
    """State shared by the routes: the store, the city folder, the token and the callbacks."""

    def __init__(
        self,
        store: ReviewStore,
        *,
        city_dir: str | Path | None = None,
        writer: desk.Writer | None = None,
        regenerate: RegenerateCallback | None = None,
        root: str = "",
        cities: Callable[[], list[tuple[str, str]]] | None = None,
        current: str = "",
        hub: Any | None = None,
        token: str | None = None,
    ) -> None:
        self.store = store
        #: The cities this desk can switch to (slug, display name), or None for one city.
        self.cities = cities
        #: The slug of the city this desk shows, for the switcher's current marker.
        self.current = current
        #: The hub's read-only view, when this city is mounted under a multi-city desk.
        self.hub = hub
        #: Where the desk is mounted ("" or "/desk"); every link and redirect starts with it.
        self.root = root
        self.city_dir = Path(city_dir) if city_dir is not None else None
        self.writer = writer
        self.token = token or secrets.token_urlsafe(24)
        self._regenerate = regenerate or (lambda item: store.record_audio_request(item.id))
        self.templates = Environment(loader=FileSystemLoader(TEMPLATE_DIR), autoescape=True)
        #: Makes the fetcher the city search asks the web through (a test gives its own).
        self.make_fetcher: Callable[[], Any] = _default_fetcher
        #: The last few searches, by id, so Add saves exactly what the editor was shown.
        self.searches: dict[str, Any] = {}
        #: What the last Add from a search did, shown once on the Sources page.
        self.found_lines: list[str] = []
        #: What the last removed source was ("https://... for City Council"), for its notice.
        self.removed: dict[str, str] = {}
        self.templates.filters["localtime"] = local_time
        self.templates.filters["short_time"] = short_time
        self.templates.filters["when"] = lambda v: v.strftime("%a %Y-%m-%d %H:%M %Z")
        self.templates.filters["duration"] = _duration
        self.templates.filters["trigger"] = lambda v: TRIGGER_LABELS.get(v, v)
        self.templates.filters["check_issue"] = plain.check_issue
        self.templates.filters["check_summary"] = plain.check_summary
        self.templates.filters["held_reason"] = plain.held_reason
        self.templates.filters["held_kind"] = plain.held_kind
        self.templates.filters["held_label"] = plain.held_label
        self.templates.filters["stop_reason"] = plain.stop_reason
        self.templates.filters["history_sentence"] = plain.history_sentence
        self.templates.filters["history_note"] = plain.history_note
        #: True in the station, which adds the Weekly job page.
        self.has_station = False
        #: The plain desk's weekly job work folder (the command's --work), if it has one.
        self.weekly_work: Path | None = None
        #: Called after a desk action changes what readers see (the station queues a publish).
        self.on_public_change: Callable[[], None] | None = None
        self.station: Station | None = None
        #: True when the station's publish step records how each press went (station/live.py). A
        #: station.json's own publish commands do not, so nothing is promised about them.
        self.tracks_site = False
        self.templates.filters["pretty"] = lambda v: json.dumps(v, indent=2, ensure_ascii=False)

    def page(self, name: str, status: int = 200, **context: Any) -> HTMLResponse:
        context.setdefault("signed_in", True)
        context.setdefault("cities", self.cities() if self.cities is not None else None)
        context.setdefault("city_slug", self.current)
        if self.hub is not None:
            context.setdefault("hub", True)
            context.setdefault("in_hub", True)
            context.setdefault("hub_current", "cities")
            context.setdefault("sidebar", self.hub.menu())
        # The item's publish note names the city, without adding another lookup route.
        context.setdefault("city_name", self.city_name)
        html = self.templates.get_template(name).render(
            token=self.token,
            city_dir=self.city_dir,
            root=self.root,
            has_station=self.has_station,
            **context,
        )
        return HTMLResponse(html, status_code=status)

    @property
    def city_name(self) -> str:
        cities = self.cities() if self.cities is not None else []
        if name := next((name for slug, name in cities if slug == self.current), ""):
            return name
        if self.city_dir is None:
            return ""
        try:
            return city_file.read_identity(self.city_dir).get("name", "")
        except (OSError, ValueError):
            return ""

    @property
    def goes_out_now(self) -> bool:
        """True when a public change starts a site update, not only the next weekly run."""
        if self.on_public_change is None:
            return False
        if self.station is None:
            return True
        return bool(self.station.publish_steps) and not self.site_problem

    @property
    def site_problem(self) -> str:
        """Why this city's website cannot be updated from this desk now, or ""."""
        return self.station.publish_problem() if self.station is not None else ""

    @property
    def records_presses(self) -> bool:
        """True when each press is recorded until the site shows it. That is so too when the
        site cannot be updated now: the press must stay in sight until it can."""
        if not self.tracks_site or self.station is None:
            return False
        return bool(self.station.publish_steps or self.site_problem)

    def site_lines(self) -> dict[int, plain.SiteLine]:
        """Where each item's last press stands on the public site, by item id."""
        if not self.tracks_site or self.station is None:
            return {}
        changes = self.store.site_changes()
        if not changes:
            return {}
        problem = self.site_problem
        if not problem and not self.station.publish_steps:
            problem = NO_WEBSITE
        if problem:
            changes = {key: change for key, change in changes.items() if change.state != "done"}
        running, about_to = self.station.running(), self.station.about_to_publish()
        site = self.on_site()
        lines: dict[int, plain.SiteLine] = {}
        for key, change in changes.items():
            going = ""
            if running and change.state in ("waiting", "updating"):
                going = "now" if change.state == "updating" else "after"
            elif about_to and change.state in ("waiting", "updating"):
                going = "now"
            item = self.store.get_item(key)
            if item and (line := plain.site_line(change, item, site, going, problem)):
                lines[key] = line
        return lines

    def item_lines(self) -> dict[int, plain.SiteLine]:
        """``site_lines``, and a line for each withdrawn item whose press was never recorded."""
        lines = self.site_lines()
        site = self.on_site()
        when = "weekly run" if self.reach == "weekly" else "update"
        for item in self.store.list_items():
            if item.id not in lines and (line := plain.withdrawn_line(item, site, when)):
                lines[item.id] = line
        return lines

    def weekly_makes(self) -> dict[str, bool]:
        """Whether the weekly run makes ``roundups``, and podcasts (``audio``). A desk with no
        work folder cannot tell."""
        from civiccast_brief.weekly.run import (
            AUDIO_KEY,
            ROUNDUPS_KEY,
            STATE_NAME,
            State,
            StateError,
        )

        if self.weekly_work is None:
            return {"roundups": True, "audio": True}
        try:
            data = State(self.weekly_work / STATE_NAME).data
            return {
                "roundups": data.get(ROUNDUPS_KEY) is True,
                "audio": data.get(AUDIO_KEY) is True,
            }
        except (StateError, OSError):
            return {"roundups": False, "audio": False}

    def on_site(self) -> OnSite:
        """What the city's public site holds now, as far as this computer knows."""
        from civiccast_brief.weekly.run import STATE_NAME, State, StateError

        if self.weekly_work is None:
            return OnSite()
        _, _, out = site_settings.build_folders(self.store.path)
        try:
            data = State(self.weekly_work / STATE_NAME).data
            return on_site.read(data, out.parent / "logs")
        except (StateError, OSError, ValueError, KeyError):
            logger.exception("could not read what the site holds for %s", self.store.path)
            return OnSite()

    @property
    def reach(self) -> str:
        """How a press reaches readers: "now", with the next "weekly" run, or "stuck" while this
        desk cannot update the site."""
        if self.site_problem:
            return "stuck"
        return "now" if self.goes_out_now else "weekly"

    def site_sentence(self, item: DeskItem) -> str | None:
        """``item_notice``'s ``site`` for this item."""
        if line := self.site_lines().get(item.id):
            return line.text
        if self.records_presses:
            return ""
        if not self.goes_out_now:
            return None
        return "The site update starts in about 30 seconds; the Weekly job page shows it."

    def token_ok(self, form: Mapping[str, str]) -> bool:
        given = str(form.get("token", ""))
        return hmac.compare_digest(given.encode("utf-8"), self.token.encode("utf-8"))

    # ----- items ----------------------------------------------------------------------------

    def item_page(
        self,
        item: DeskItem,
        *,
        notice: tuple[str, bool] | None = None,
        hub_notice: dict[str, str] | None = None,
        status: int = 200,
        shown: DeskItem | None = None,
        edit_open: bool = False,
        typed: str = "",
    ) -> HTMLResponse:
        hub_story: dict[str, Any] | None = None
        hub_current = {
            "review": "today",
            "held": "held",
            "published": "published",
            "killed": "killed",
        }.get(item.status)
        if self.hub is not None:
            waiting = self.hub.waiting()
            rank = next(
                (
                    number
                    for number, row in enumerate(waiting, start=1)
                    if row.slug == self.current and row.item.id == item.id
                ),
                0,
            )
            city_name = next(
                (
                    name
                    for slug, name in (self.cities() if self.cities is not None else [])
                    if slug == self.current
                ),
                "",
            )
            back = {
                "held": ("/held", "Held"),
                "published": ("/published", "Published"),
                "killed": ("/killed", "Killed"),
            }.get(item.status, ("/", "Today"))
            hub_story = {
                "back_href": back[0],
                "back_label": back[1],
                "rank": rank if item.status == "review" else 0,
                "total": len(waiting),
                "city": city_name or self.current,
            }
        return self.page(
            "item.html",
            status=status,
            title=item.headline or item.meeting_id,
            item=shown or item,
            saved=item,
            state_help=STATE_HELP,
            history=self.store.history(item.id),
            requests=self.store.list_audio_requests(item.id) if item.kind == "episode" else [],
            notice=notice[0] if notice else None,
            notice_error=bool(notice and notice[1]),
            hub_notice=hub_notice,
            hub_story=hub_story,
            edit_open=edit_open,
            hub_current=hub_current,
            hide_city_context=True,
            has_writer=self.writer is not None,
            typed=typed,
            publishes_now=self.goes_out_now,
            site_problem=self.site_problem.rstrip("."),
            site=self.item_lines().get(item.id),
        )

    def after_hub_action(
        self,
        code: str,
        item: DeskItem,
        next_value: str,
        before: Sequence[Any],
        request: Request,
    ) -> Response:
        """Where a waiting hub item goes after Publish, Hold or Kill.

        A Today row asks for ``today``. A story asks for ``next`` (and an old form with no
        ``next`` uses the same place): the following waiting story in the order shown on
        Today, or Today when there is no later one. The notice carries only the city slug and
        the acted-on id, never a URL; the target page resolves the headline itself.
        """
        assert self.hub is not None
        params = {"notice": code, "from_city": self.current, "from_item": item.id}
        if next_value == "today":
            return _hub_redirect("/?" + urlencode(params), request)
        after = self.hub.waiting()
        after_keys = {(row.slug, row.item.id) for row in after}
        position = next(
            (
                number
                for number, row in enumerate(before)
                if row.slug == self.current and row.item.id == item.id
            ),
            -1,
        )
        chosen = None
        if position >= 0:
            for row in list(before)[position + 1 :]:
                if (row.slug, row.item.id) in after_keys:
                    chosen = row
                    break
        elif after:
            chosen = after[0]
        if chosen is None:
            return _hub_redirect("/?" + urlencode(params), request)
        return _hub_redirect(
            f"/c/{chosen.slug}/items/{chosen.item.id}?" + urlencode(params), request
        )

    def run_action(self, action: str, item: DeskItem, form: Mapping[str, str]) -> str:
        """Do one press. When it changes what readers should see, that is recorded with it for
        the site update, which the caller then starts with ``on_public_change``."""
        site = ""
        if self.records_presses:
            line = self.item_lines().get(item.id)
            site = ALWAYS if line is not None and line.state != "done" else IF_PUBLIC
        return self._act(action, item, form, site)

    def changes_site(self, before: DeskItem) -> bool:
        """True when a press on an item leaves the public site to be updated: readers saw it, or
        should now, or an earlier press on it has not reached the site yet."""
        after = self.store.get_item(before.id)
        if "published" in (before.status, after.status if after is not None else ""):
            return True
        change = self.store.site_change(before.id) if self.tracks_site else None
        return change is not None and change.state != "done"

    def _act(self, action: str, item: DeskItem, form: Mapping[str, str], site: str) -> str:
        note = str(form.get("note", "")).strip()
        read = str(form.get("hash", ""))
        shown_status = str(form.get("status", ""))
        if (action in ("save", "publish") and not read) or (action == "save" and not shown_status):
            raise ReviewError("the page did not say which text it showed; read it here first")
        if action == "save":
            saving = {
                "expected_hash": read,
                "expected_status": shown_status,
                "republish": True,
                "site": site,
            }
            if item.kind == "article":
                update = self.store.update_content(
                    item.id, article=article_from_form(item.article or {}, form), **saving
                )
            else:
                speakers = {
                    label: form.get(f"speaker:{label}", name)
                    for label, name in item.speakers.items()
                }
                # The recap is the run's checked facts. The assembler refuses an episode whose
                # published recap differs from the run folder's, so the desk must not change it.
                update = self.store.update_content(
                    item.id,
                    speakers=speakers,
                    recap=item.recap,
                    script=form.get("script", item.script),
                    **saving,
                )
            if not update.changed:
                return "saved_unchanged"
            if update.previous_status == "published":
                # Publish is immediate: an edit to what went out goes out too.
                return "saved_published"
            return "saved_review" if update.previous_status == "review" else "saved_reset"
        if action == "publish":
            done = self.store.publish(item.id, expected_hash=read, site=site)
            return "published" if done else "already_published"
        if action == "unpublish":
            if item.status != "published":
                raise ReviewError(
                    f"only a published item can be unpublished; this one is {item.status}"
                )
            self.store.hold(item.id, note or "unpublished", site=site)
            return "unpublished"
        if action == "hold":
            return "held" if self.store.hold(item.id, note, site=site) else "already_held"
        if action == "kill":
            return "killed" if self.store.kill(item.id, note, site=site) else "already_killed"
        if action == "redraft":
            if self.writer is None:
                raise ReviewError(
                    "Redraft is not available on this desk. Edit the text by hand instead."
                )
            try:
                desk.redraft(self.store, item.id, note, self.writer, site=site)
            except ReviewError:
                raise
            except Exception as exc:
                logger.exception("redraft failed for item %d", item.id)
                raise ReviewError(f"the writer failed: {exc}") from exc
            return "redrafted"
        if item.kind != "episode":
            raise ReviewError("only an episode has audio")
        try:
            self._regenerate(item)
        except Exception:
            logger.exception("audio regeneration failed for item %d", item.id)
            return "regenerate_failed"
        return "regenerate_requested"

    def shown_after_error(self, action: str, item: DeskItem, form: Mapping[str, str]) -> DeskItem:
        """What a failed save shows: the editor's text, so nothing typed is lost. Only while the
        desk still holds the text it was typed over; else ``typed_text`` keeps it."""
        if action != "save" or form.get("hash") != item.content_hash:
            return item
        if item.kind == "article":
            return dataclasses.replace(item, article=article_from_form(item.article or {}, form))
        return dataclasses.replace(
            item,
            speakers={k: form.get(f"speaker:{k}", v) for k, v in item.speakers.items()},
            recap=form.get("recap", item.recap),
            script=form.get("script", item.script),
        )

    # ----- settings -------------------------------------------------------------------------

    def known_bodies(self) -> list[str]:
        names: set[str] = {i.body for i in self.store.list_items() if i.body}
        if self.city_dir is not None:
            try:
                for source in city_sources.load_sources(self.city_dir):
                    names |= set(source.bodies)
            except city_sources.SourceError:
                pass
            try:
                for picks in model_settings.load_settings(self.city_dir).tasks.values():
                    names |= set(picks.bodies)
            except model_settings.ModelSettingsError:
                pass
        # "City Council" stands in only until the city names its own bodies.
        return sorted(names or {"City Council"}, key=lambda n: (n != "City Council", n.casefold()))

    def settings_page(
        self, *, notice: str = "", error: str = "", status: int = 200
    ) -> HTMLResponse:
        settings = None
        load_error = ""
        if self.city_dir is not None:
            try:
                settings = model_settings.load_settings(self.city_dir)
            except model_settings.ModelSettingsError as exc:
                load_error = str(exc)
        bodies = self.known_bodies()
        picks: dict[str, dict[str, str]] = {}
        choices = list(model_settings.CHOICES)
        if settings is not None:
            for task in model_settings.TASKS:
                task_picks = settings.tasks.get(task) or model_settings.default_picks()
                picks[task] = {"": task_picks.default, **task_picks.bodies}
                choices += [p for p in picks[task].values() if p not in choices]
        return self.page(
            "settings.html",
            status=status,
            title="Settings",
            tasks=model_settings.TASKS,
            bodies=bodies,
            picks=picks,
            choices=choices,
            notice=notice,
            error=error or load_error,
        )

    def save_models(self, form: Mapping[str, str]) -> str:
        assert self.city_dir is not None
        current = model_settings.load_settings(self.city_dir)
        bodies = self.known_bodies()
        for task in model_settings.TASKS:
            default = str(form.get(f"{task}::", "")).strip()
            if not default:
                raise model_settings.ModelSettingsError(f"pick a default model for {task}")
            model_settings.split_pick(default)
            overrides: dict[str, str] = {}
            for number, body in enumerate(bodies):
                pick = str(form.get(f"{task}::{number}", "")).strip()
                if pick:
                    model_settings.split_pick(pick)
                    overrides[body] = pick
            current.tasks[task] = model_settings.TaskPicks(default=default, bodies=overrides)
        path = model_settings.save_settings(self.city_dir, current)
        return f"Saved the model picks to {path}."

    # ----- voices ---------------------------------------------------------------------------

    def voices_page(
        self,
        *,
        form: Mapping[str, str] | None = None,
        notice: str = "",
        error: str = "",
        error_field: str = "",
        status: int = 200,
    ) -> HTMLResponse:
        current = voices.Voices()
        load_error = ""
        if self.city_dir is not None:
            try:
                current = voices.load(self.city_dir)
            except voices.VoicesError as exc:
                load_error = f"{self.city_dir / voices.SETTINGS_NAME} cannot be read: {exc}"
        engine = str(form.get("engine") or "") if form is not None else current.engine
        if not engine and form is None:
            engine = voices.DEFAULT_ENGINE
        has_file = self.city_dir is not None and (self.city_dir / voices.SETTINGS_NAME).is_file()
        if form is not None:
            fallback = str(form.get("fallback_engine") or "")
        elif has_file:
            # The saved file is the truth, including an empty fallback (None).
            fallback = current.fallback_engine
        else:
            fallback = voices.DEFAULT_FALLBACK
        blocks = []
        for name in voices.OFFERED:
            inputs = []
            for key in voices.VOICE_FIELDS[name]:
                typed = form.get(voices.field_id(name, key)) if form is not None else None
                inputs.append(
                    {
                        "id": voices.field_id(name, key),
                        "label": "Host 1 voice" if key.endswith("1") else "Host 2 voice",
                        "value": typed
                        if typed is not None
                        else voices.voice_value(current, name, key),
                        "default": voices.default_voice(name, key),
                    }
                )
            blocks.append({"engine": name, "label": voices.LABELS[name], "inputs": inputs})
        return self.page(
            "voices.html",
            status=status,
            title="Voices",
            engines=[
                {"name": name, "label": voices.LABELS[name], "summary": voices.SUMMARIES[name]}
                for name in voices.OFFERED
            ],
            engine=engine,
            fallback_engine=fallback,
            blocks=blocks,
            notice=notice,
            error=error or load_error,
            error_field=error_field,
            path=(self.city_dir / voices.SETTINGS_NAME) if self.city_dir else None,
        )

    # ----- sources --------------------------------------------------------------------------

    def sources_page(
        self,
        *,
        notice: str = "",
        error: str = "",
        error_field: str = "",
        form: Mapping[str, str] | None = None,
        editing: str = "",
        status: int = 200,
        cablecast_titles: Sequence[tuple[str, int]] = (),
    ) -> HTMLResponse:
        rows: list[city_sources.Source] = []
        load_error = ""
        if self.city_dir is not None:
            try:
                rows = city_sources.load_sources(self.city_dir)
            except city_sources.SourceError as exc:
                load_error = str(exc)
        return self.page(
            "sources.html",
            status=status,
            title="Sources",
            sources=rows,
            kinds=city_sources.KINDS,
            kind_labels=city_sources.KIND_LABELS,
            notice=notice,
            error=error or load_error,
            error_field=error_field,
            form=dict(form or {}),
            editing=editing,
            cablecast_titles=list(cablecast_titles),
            path=(self.city_dir / city_sources.SETTINGS_NAME) if self.city_dir else None,
        )


def _default_fetcher() -> Any:
    from civiccast_brief.citybuild.fetch import Fetcher

    return Fetcher()


#: How many finished searches the desk keeps for their Add button.
MAX_SEARCHES = 5


def _city_names(city_dir: Path | None, setup_folder: Path | None = None) -> dict[str, str]:
    """The city's name, state and website, to start the find form.

    ``city.json`` and ``roster.json`` hold them once the city is built; a new city has neither
    yet, so its ``setup.json`` (in the desk folder) fills whatever is still missing.
    """
    out: dict[str, str] = {}
    if city_dir is None:
        return out
    for name, keys in (("city.json", ("name",)), ("roster.json", ("name", "state"))):
        try:
            data = json.loads((city_dir / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for key in keys:
            value = data.get(key) if isinstance(data, dict) else None
            if isinstance(value, str) and value.strip() and key not in out:
                out[key] = value.strip()
    for key in ("name", "state", "website"):
        if out.get(key):
            continue
        folder = setup_folder if setup_folder is not None else city_dir.parent
        value = getattr(setup_wizard.read_setup(folder, city_dir=city_dir), key, "")
        if value:
            out[key] = value
    return out


def _body_choices(found: Any, city_dir: Path | None) -> dict[str, list[dict[str, Any]]]:
    """Each candidate's bodies as checkboxes: what the saved source covers is checked and
    disabled, and a body a saved source lacks starts unticked, so Add cannot put it back."""
    saved: dict[str, city_sources.Source] = {}
    if city_dir is not None:
        try:
            saved = {source.id: source for source in city_sources.load_sources(city_dir)}
        except city_sources.SourceError:
            saved = {}
    out: dict[str, list[dict[str, Any]]] = {}
    for candidate in found.candidates:
        old = saved.get(candidate.source.id)
        rows: list[dict[str, Any]] = []
        for body in candidate.source.bodies:
            if old is None:
                rows.append({"body": body, "checked": True, "disabled": False, "note": ""})
                continue
            covered = any(body.casefold() == kept.casefold() for kept in old.bodies)
            if covered:
                rows.append(
                    {"body": body, "checked": True, "disabled": True, "note": "already saved"}
                )
            else:
                rows.append(
                    {
                        "body": body,
                        "checked": False,
                        "disabled": False,
                        "note": "not on the saved source; tick to add",
                    }
                )
        out[candidate.source.id] = rows
    return out


def _then_close_chrome(work: Any, *args: Any, **kw: Any) -> Any:
    """Run ``work``, then close the shared Chrome in this same worker thread.

    Playwright objects belong to the thread that made them. Closing Chrome from the server's
    loop thread broke that loop and stopped the desk after a Find search.
    """
    from civiccast_brief.citybuild import browser

    try:
        return work(*args, **kw)
    finally:
        browser.close_shared()


def _route_path(request: Request) -> str:
    """The path inside the desk: a mounted desk sees "/desk/sign-in" as "/sign-in"."""
    path = str(request.scope.get("path", ""))
    root = str(request.scope.get("root_path", ""))
    return path[len(root) :] if root and path.startswith(root) else path


@dataclasses.dataclass(frozen=True)
class Problem:
    """One line of the control room's Problems list."""

    what: str
    why: str
    href: str


def _problems(
    items: Sequence[DeskItem],
    job: Any,
    site_lines: Mapping[int, plain.SiteLine],
    *,
    roundups: bool = True,
    audio: bool = True,
) -> list[Problem]:
    """What needs the editor: a failed last run, a site that does not show what was decided,
    failed checks, unpublished work. With ``roundups`` off, an unpublished roundup is none; with
    ``audio`` off, nor is an unpublished episode."""
    found: list[Problem] = []
    if job is not None and job.last is not None and job.last.status in ("failed", "interrupted"):
        why = f"The last run {job.last.status}"
        if job.last.exit_code:
            why += f" (code {job.last.exit_code})"
        found.append(
            Problem("Weekly job", why + ". Its output says where.", f"/runs/{job.last.id}")
        )
    for item in items:
        name = item.headline or item.title
        line = site_lines.get(item.id)
        if line is not None and line.state == "failed":
            found.append(Problem(name, line.text, f"/items/{item.id}"))
        if item.meeting_id.startswith("roundup ") and not roundups:
            continue
        if item.kind == "episode" and not audio:
            continue
        if item.status in ("review", "held") and item.checks_passed is False:
            note = f": {plain.check_issue(item.checks_note)}" if item.checks_note else ""
            found.append(
                Problem(
                    name,
                    f"Failed its checks{note}. It stays off the site.",
                    f"/items/{item.id}",
                )
            )
        elif item.status == "review":
            found.append(
                Problem(
                    name, "In review, not on the site. Publish it or kill it.", f"/items/{item.id}"
                )
            )
    return found


#: How a run started, as the Weekly job page says it.
TRIGGER_LABELS: Final = {
    "manual": "Run now",
    "schedule": "Schedule",
    "publish": "Publish",
    "test": "Test",
}


def _redirect(location: str) -> RedirectResponse:
    return RedirectResponse(location, status_code=303)


def _hub_redirect(location: str, request: Request) -> RedirectResponse:
    """A hub-level redirect from a mounted city desk (already carries its full path).

    The root-prefix guard runs as middleware, so a flag on the returned response would be
    lost when Starlette wraps it. Mark the request scope (shared by the whole request) so the
    guard leaves the hub path alone instead of prefixing the current city a second time.
    """
    request.scope["_civiccast_no_root_prefix"] = True
    return _redirect(location)


RUN_NOTICES: Final = {
    "started": ("The weekly job started. This page shows it until it ends.", False),
    "busy": ("A run is already going. Run now waits until it ends.", True),
}
ROSTER_NOTICES: Final = {
    "added": "Added the member, with its source link.",
    "removed": "Removed the member you entered here.",
}


def _add_run_routes(
    app: FastAPI,
    state: DeskApp,
    station: Station | None,
    read_form: Callable[[Request], Any],
    bad_token: Callable[[], Response],
    *,
    editable: bool,
    allow_schedule: bool = True,
    external_runs: bool = False,
) -> None:
    """The Weekly job page: last run, next run, Run now, each run's output.

    ``editable`` is True in the plain desk, where the Schedule form writes the city's
    weekly.json and updates the running station. In the station the schedule comes from
    station.json, so the page shows it read-only. ``allow_schedule`` keeps a weekly run
    folder's Windows-scheduled job from being turned on inside the hub.
    """

    def weekly_settings() -> tuple[weekly_job.WeeklyJob, str]:
        """The city's weekly job and, when weekly.json is broken, what to say about it."""
        if state.city_dir is None:
            return weekly_job.DEFAULT, ""
        try:
            return weekly_job.load(state.city_dir), ""
        except weekly_job.WeeklyJobError as exc:
            return (
                weekly_job.DEFAULT,
                f"weekly.json could not be read: {exc}. Saving the form replaces it.",
            )

    def weekly_form(state_form: Mapping[str, str] | None = None) -> dict[str, str]:
        if state_form is not None:
            return dict(state_form)
        return weekly_job.form_values(weekly_settings()[0])

    def runs_page(
        notice: str = "",
        bad: bool = False,
        code: int = 200,
        form: Mapping[str, str] | None = None,
        error: str = "",
        error_field: str = "",
    ) -> HTMLResponse:
        settings, load_error = weekly_settings()
        command = ""
        if state.city_dir is not None and state.weekly_work is not None:
            steps = weekly_job.job_steps(
                settings, state.city_dir, state.store.path, state.weekly_work
            )
            command = shlex.join(steps[0])
        job = station.status() if station is not None else None
        return state.page(
            "runs.html",
            status=code,
            title="Weekly job",
            job=job,
            weekly_summary=weekly_summary.latest(state.store, station, **state.weekly_makes()),
            notice=notice,
            notice_bad=bad,
            no_city=state.city_dir is None,
            editable=editable and station is not None,
            publishes=bool(station is not None and station.publish_steps),
            schedule_form=weekly_form(form),
            external_runs=external_runs,
            work=str(state.weekly_work or ""),
            command=command,
            days=settings.days,
            weekdays=WEEKDAYS,
            error=error or load_error,
            error_field=error_field,
        )

    @app.get("/runs", response_class=HTMLResponse)
    def runs(notice: str = "") -> HTMLResponse:
        text, bad = RUN_NOTICES.get(notice, ("", False))
        if notice == "saved" and station is not None:
            status = station.status()
            text = (
                f"Saved. Next run: {status.next_at:%a %Y-%m-%d %H:%M %Z}."
                if status.scheduled
                else "Saved. The schedule is off; use Run now."
            )
        return runs_page(text, bad)

    @app.get("/runs/{run_id}", response_class=HTMLResponse)
    def one_run(run_id: int) -> HTMLResponse:
        run = station.run(run_id) if station is not None else None
        if run is None:
            return runs_page(f"There is no run {run_id}.", True, 404)
        return state.page("run.html", title=f"Run {run_id}", run=run)

    if station is None:
        return

    @app.post("/runs/now")
    async def run_now(request: Request) -> Response:
        if await read_form(request) is None:
            return bad_token()
        if external_runs:
            return runs_page(
                error="This city's weekly job runs from its own Windows task, so the desk does not start it.",
                code=409,
            )
        started = await run_in_threadpool(station.run_now)
        return _redirect("/runs?notice=" + ("started" if started is not None else "busy"))

    if not editable:
        return

    @app.post("/runs/schedule")
    async def save_schedule(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        if state.city_dir is None:
            return runs_page(
                form=form,
                error="The weekly job needs the desk started with a city folder.",
                code=400,
            )
        try:
            job = weekly_job.from_form(form)
            weekly_job.save(state.city_dir, job)
        except weekly_job.WeeklyJobError as exc:
            return runs_page(form=form, error=f"Not saved: {exc}", error_field=exc.field, code=400)
        except OSError as exc:
            return runs_page(form=form, error=f"Not saved: {exc}", code=400)
        assert state.weekly_work is not None
        station.reconfigure(
            steps=weekly_job.job_steps(job, state.city_dir, state.store.path, state.weekly_work),
            schedule=job.schedule,
            scheduled=job.enabled and allow_schedule,
        )
        return _redirect("/runs?notice=saved")

    @app.post("/runs/test")
    async def test_one(request: Request) -> Response:
        """Run the weekly job's command for just the newest meeting, for the desk to watch."""
        if await read_form(request) is None:
            return bad_token()
        if external_runs:
            return runs_page(
                error="This city's weekly job runs from its own Windows task, so the desk does not start it.",
                code=409,
            )
        if state.city_dir is None or state.weekly_work is None:
            return runs_page(
                error="The weekly job needs the desk started with a city folder.", code=400
            )
        settings, _ = weekly_settings()
        steps = weekly_job.test_steps(settings, state.city_dir, state.store.path, state.weekly_work)
        started = await run_in_threadpool(station.run_now_with, steps, "test")
        if started is None:
            return _redirect("/runs?notice=busy")
        return _redirect(f"/runs/{started}")


def make_desk_app(
    store: ReviewStore,
    *,
    city_dir: str | Path | None = None,
    writer: desk.Writer | None = None,
    regenerate: RegenerateCallback | None = None,
    auth: DeskAuth | None = None,
    root: str = "",
    station: Station | None = None,
    plain_weekly: bool = False,
    weekly_work: str | Path | None = None,
    cities: Callable[[], list[tuple[str, str]]] | None = None,
    current: str = "",
    allow_schedule: bool = True,
    external_runs: bool = False,
    newsletter_source_dir: str | Path | None = None,
    newsletter_test_transport: Callable | None = None,
    hub: Any | None = None,
    token: str | None = None,
) -> FastAPI:
    """The desk. ``writer`` powers Redraft; ``regenerate`` handles Regenerate audio.

    ``auth`` holds the accounts and sessions; by default they live in the desk's own file.
    ``root`` is the path the desk is mounted at ("/desk" in the station). ``station`` adds the
    Runs page: the weekly job's last run, next run and Run now.

    ``plain_weekly`` gives the plain desk that page too (the nav link and ``/runs``), with a
    Schedule form that writes the city's weekly.json. ``weekly_work`` is the work folder the job
    passes as ``--work``. The station app leaves ``plain_weekly`` off: its schedule comes from
    station.json and its page is read-only.

    ``cities`` and ``current`` put a city switcher in the header; the hub passes them, the plain
    single-city desk leaves them out.
    """
    root = root.rstrip("/")
    state = DeskApp(
        store,
        city_dir=city_dir,
        writer=writer,
        regenerate=regenerate,
        root=root,
        cities=cities,
        current=current,
        hub=hub,
        token=token,
    )
    state.weekly_work = Path(weekly_work) if weekly_work is not None else None
    accounts = auth if auth is not None else DeskAuth(store.path)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # The plain desk runs the weekly job's scheduler itself; the station app starts its own.
        if station is not None and plain_weekly:
            station.start()
        try:
            yield
        finally:
            if station is not None and plain_weekly:
                station.stop()

    app = FastAPI(
        title="CivicCast Brief editor desk",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.desk = state

    mount_public_discovery(
        app,
        component="desk",
        title="CivicCast Brief Editor Desk",
        version=__version__,
        summary=(
            "Human-only editorial desk for CivicCast Brief. Exposes minimal read-only "
            "discovery metadata while keeping all publishing, draft, and configuration routes private."
        ),
        allow_paths=("/health", "/llms.txt", "/api/public/"),
        disallow_paths=(
            "/items/",
            "/settings",
            "/sources",
            "/runs",
            "/roster",
            "/city",
            "/voices",
            "/setup/",
            "/sign-in",
            "/newsletter",
        ),
        public_routes=(
            ("/health", "Liveness check returning JSON status, component, and version."),
            ("/robots.txt", "Crawler rules and Content-Signal directive."),
            ("/llms.txt", "Plain-Markdown overview of public endpoints and human-only gates."),
            ("/api/public/info", "Structured runtime policy and discovery metadata."),
            ("/api/public/openapi.json", "Filtered OpenAPI schema for public GET routes only."),
        ),
        allowed_openapi_get_paths=("/health", "/api/public/info"),
    )

    # Inside the guard, which is added after it: a refusal here gets the security headers too.
    app.add_middleware(FormLimit)

    @app.middleware("http")
    async def guard(request: Request, call_next):  # type: ignore[no-untyped-def]
        if not host_allowed(request.headers.get("host", "")):
            response: Response = PlainTextResponse(HOST_REFUSAL, status_code=400)
        elif request.method not in ("GET", "POST", "HEAD"):
            response = PlainTextResponse(
                "Use GET or POST.\n", status_code=405, headers={"Allow": "GET, POST"}
            )
        elif _cross_site(request):
            response = PlainTextResponse(
                "Forbidden: cross-site request blocked.\n", status_code=403
            )
        elif is_open_path(_route_path(request)) or (
            request.method in ("GET", "HEAD") and _route_path(request) in PUBLIC_DISCOVERY_PATHS
        ):
            response = await call_next(request)
        else:
            user = await run_in_threadpool(accounts.user_for, request.cookies.get(SESSION_COOKIE))
            if user is not None:
                request.state.user = user
                response = await call_next(request)
            elif request.method == "POST":
                response = PlainTextResponse(f"Sign in first: {root}/sign-in\n", status_code=401)
            else:
                response = _redirect("/sign-in")
        response.headers.update(SECURITY_HEADERS)
        location = response.headers.get("location", "")
        if (
            root
            and location.startswith("/")
            and not location.startswith("//")
            and not request.scope.get("_civiccast_no_root_prefix", False)
        ):
            response.headers["location"] = root + location
        return response

    async def read_form(request: Request) -> dict[str, str] | None:
        form = {k: str(v) for k, v in (await request.form()).items()}
        return form if state.token_ok(form) else None

    def bad_token() -> PlainTextResponse:
        return PlainTextResponse(
            "The form token is missing or wrong. Reload the desk and try again.\n",
            status_code=403,
        )

    def sign_in_page(error: str = "", email: str = "", status: int = 200) -> HTMLResponse:
        return state.page(
            "signin.html",
            status=status,
            title="Sign in",
            signed_in=False,
            first=not accounts.has_owner(),
            error=error,
            email=email,
        )

    def with_session(token: str) -> Response:
        response = _redirect("/")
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

    @app.get("/sign-in", response_class=HTMLResponse)
    def sign_in_get(request: Request) -> Response:
        if accounts.user_for(request.cookies.get(SESSION_COOKIE)) is not None:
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
                accounts.sign_in, email, form.get("password", ""), _address(request)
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
                accounts.create_owner, email, form.get("password", ""), _address(request)
            )
        except AuthError as exc:
            return refused(exc, email)
        return with_session(token)

    @app.post("/sign-out")
    async def sign_out_post(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        accounts.sign_out(request.cookies.get(SESSION_COOKIE))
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

    if station is not None or plain_weekly:
        state.has_station = True
        state.station = station
        state.tracks_site = plain_weekly
        if station is not None:
            state.on_public_change = lambda: station.request_publish()
            if plain_weekly and store.open_site_changes():
                # A press that an earlier desk could not finish is tried again now.
                station.request_publish()
        _add_run_routes(
            app,
            state,
            station,
            read_form,
            bad_token,
            editable=plain_weekly,
            allow_schedule=allow_schedule,
            external_runs=external_runs,
        )

    from civiccast_brief.review.newsletter_routes import add_routes as add_newsletter_routes

    add_newsletter_routes(
        app,
        state,
        read_form,
        bad_token,
        source_dir=newsletter_source_dir,
        test_transport=newsletter_test_transport,
    )

    @app.get("/", response_class=HTMLResponse)
    def items(status: str = "", read: str = "", done: str = "") -> HTMLResponse:
        if status and status not in STATUSES:
            return state.page(
                "list.html",
                status=400,
                title="Items",
                items=[],
                counts={},
                statuses=STATUSES,
                current="",
                external_runs=external_runs,
                latest_history={},
                error=f"No state {status!r}. States: {', '.join(STATUSES)}.",
            )
        everything = store.list_items()
        counts = {s: sum(1 for i in everything if i.status == s) for s in STATUSES}
        shown = [i for i in everything if not status or i.status == status]
        job = station.status() if station is not None else None
        setup = setup_steps.checklist(state.city_dir, station)
        latest_history = {
            item.id: (store.history(item.id) or [None])[0]
            for item in shown
            if item.status in ("review", "held")
        }
        lists = None
        if state.hub is not None and not status:
            names = dict(state.cities() if state.cities is not None else [])
            lists = listing.city_rows(state.current, names.get(state.current, state.current), state)
            listing.link_rows(
                [row for rows in lists.values() for row in rows], f"{root}/", {}, read
            )
        return state.page(
            "list.html",
            title="Items",
            lists=lists,
            flash=state.hub.flashes.get(done) if state.hub is not None else None,
            items=shown,
            counts=counts,
            statuses=STATUSES,
            current=status,
            external_runs=external_runs,
            latest_history=latest_history,
            error="",
            setup=setup if setup.show else None,
            job=job,
            weekly_summary=weekly_summary.latest(store, station, **state.weekly_makes())
            if not status
            else None,
            problems=_problems(everything, job, state.site_lines(), **state.weekly_makes()),
            went_out=[i for i in everything if i.status == "published"],
        )

    @app.get("/items/{item_id}", response_class=HTMLResponse)
    def item_page(
        item_id: int,
        notice: str = "",
        edit: str = "",
        from_city: str = "",
        from_item: str = "",
    ) -> Response:
        item = store.get_item(item_id)
        if item is None:
            return PlainTextResponse(f"No item with id {item_id}.\n", status_code=404)
        hub_notice = (
            state.hub.action_notice(notice, from_city, from_item) if state.hub is not None else None
        )
        standard = (
            None
            if hub_notice is not None
            else item_notice(notice, item, site=state.site_sentence(item))
        )
        return state.item_page(
            item,
            notice=standard,
            hub_notice=hub_notice,
            edit_open=edit == "1",
        )

    @app.post("/items/{item_id}/{action}")
    async def item_action(item_id: int, action: str, request: Request) -> Response:
        if action not in _ITEM_ACTIONS:
            return PlainTextResponse("Not found.\n", status_code=404)
        form = await read_form(request)
        if form is None:
            return bad_token()
        next_value = str(form.get("next", "")).strip()
        if next_value not in ("", "next", "today"):
            return PlainTextResponse(
                "That next value is not allowed. Choose next or today.\n", status_code=400
            )
        item = store.get_item(item_id)
        if item is None:
            return PlainTextResponse(f"No item with id {item_id}.\n", status_code=404)
        if next_value == "today" and item.status != "review":
            # An old Today page: do not change a story that was already decided elsewhere.
            return _redirect(f"/items/{item_id}?notice=already_decided")
        before_waiting: Sequence[Any] = ()
        if (
            state.hub is not None
            and item.status == "review"
            and action in ("publish", "hold", "kill")
        ):
            before_waiting = state.hub.waiting()
        try:
            code = state.run_action(action, item, form)
        except ReviewError as exc:
            fresh = store.get_item(item_id) or item
            said, code = f"Not done: {exc}", 400
            if isinstance(exc, TextChanged):
                what = "saved" if action == "save" else "published"
                said, code = TEXT_CHANGED.format(what=what), 409
            elif isinstance(exc, StatusChanged):
                before, now = form["status"], fresh.status
                said, code = (
                    STATUS_CHANGED.format(
                        before=_STATUS_WORDS.get(before, before), now=_STATUS_WORDS.get(now, now)
                    ),
                    409,
                )
            other_text = form.get("hash") != fresh.content_hash
            return state.item_page(
                fresh,
                notice=(said, True),
                status=code,
                shown=state.shown_after_error(action, fresh, form),
                edit_open=action == "save",
                typed=typed_text(form) if action == "save" and other_text else "",
            )
        after = store.get_item(item_id)
        if state.on_public_change is not None and state.changes_site(item):
            state.on_public_change()
        if (
            state.hub is not None
            and item.status == "review"
            and action in ("publish", "hold", "kill")
            and after is not None
            and after.status != "review"
            and code in ("published", "held", "killed")
        ):
            return state.after_hub_action(code, item, next_value, before_waiting, request)
        return _redirect(f"/items/{item_id}?notice={code}")

    @app.get("/settings", response_class=HTMLResponse)
    def settings(notice: str = "") -> HTMLResponse:
        message = ""
        if state.city_dir is not None and notice == "models":
            where = state.city_dir / model_settings.SETTINGS_NAME
            message = f"Saved the model picks to {where}."
        return state.settings_page(notice=message)

    @app.post("/settings/{which}")
    async def save_settings(which: str, request: Request) -> Response:
        if which != "models":
            return PlainTextResponse("Not found.\n", status_code=404)
        form = await read_form(request)
        if form is None:
            return bad_token()
        if state.city_dir is None:
            return state.settings_page(
                error="Start the desk with --city to save settings.", status=400
            )
        try:
            state.save_models(form)
        except (model_settings.ModelSettingsError, OSError) as exc:
            return state.settings_page(error=f"Not saved: {exc}", status=400)
        return _redirect("/settings?notice=models")

    @app.get("/roster", response_class=HTMLResponse)
    def roster(notice: str = "") -> HTMLResponse:
        return roster_page(notice=ROSTER_NOTICES.get(notice, ""))

    def roster_page(
        form: Mapping[str, str] | None = None,
        *,
        error: str = "",
        error_field: str = "",
        notice: str = "",
        status: int = 200,
    ) -> HTMLResponse:
        city = state.city_dir
        rosters = rosterfill.loaded_rosters(city) if city is not None else []
        rows = setup_wizard.roster_body_rows(city) if city is not None else []
        return state.page(
            "roster.html",
            status=status,
            title="Roster",
            rosters=rosters,
            rows=rows,
            form=dict(form or {}),
            error=error,
            error_field=error_field,
            notice=notice,
        )

    def roster_body_error(form: Mapping[str, str]) -> tuple[str, str]:
        """The body from the form and, when it is not one of the city's, what to say."""
        body = str(form.get("body", "")).strip()
        if state.city_dir is None:
            return body, "Start the desk with a city folder to add members."
        bodies = [str(row["body"]) for row in setup_wizard.roster_body_rows(state.city_dir)]
        if body not in bodies:
            return body, "That body is not one of this city's bodies."
        return body, ""

    def roster_add_errors(form: Mapping[str, str]) -> tuple[str, str]:
        """(the field in error, the sentence) for the Add form, or ("", "") when it may be added."""
        _body, error = roster_body_error(form)
        if error:
            return "body", error
        name = " ".join(str(form.get("name", "")).split())
        if not 2 <= len(name) <= 80:
            return "name", "The name must be 2 to 80 characters."
        if name.casefold() == "vacant":
            return "name", "Vacant is not a person; leave the seat out instead."
        source = str(form.get("source", "")).strip()
        if not source.startswith(("http://", "https://")):
            return (
                "source",
                "The source must be the link where you read the name (http:// or https://).",
            )
        return "", ""

    def roster_path(body: str) -> Path:
        """The file the roster_add route writes: ``roster_for``'s, else ``rosters/<body>.json``."""
        from civiccast_brief.weekly.run import roster_for, slug

        assert state.city_dir is not None
        found = roster_for(state.city_dir, body)
        return found if found is not None else state.city_dir / "rosters" / f"{slug(body)}.json"

    def roster_identity() -> tuple[str, str]:
        """The city's name and state, for a new roster file."""
        assert state.city_dir is not None
        for name in ("city.json", "roster.json"):
            path = state.city_dir / name
            if not path.is_file():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                city = str(data.get("name") or data.get("city") or "")
                if city:
                    return city, str(data.get("state", ""))
        return "", ""

    @app.post("/roster/add")
    async def roster_add(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        field_error, error = roster_add_errors(form)
        if error:
            return roster_page(form, error=error, error_field=field_error, status=400)
        assert state.city_dir is not None
        body = str(form.get("body", "")).strip()
        name = " ".join(str(form.get("name", "")).split())
        role = " ".join(str(form.get("role", "")).split()) or "Member"
        source = str(form.get("source", "")).strip()
        path = roster_path(body)
        data: dict[str, Any] = {}
        if path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return roster_page(
                    form,
                    error=f"{path.name} could not be read; nothing was added.",
                    status=400,
                )
            if not isinstance(loaded, dict):
                return roster_page(
                    form, error=f"{path.name} is not a roster file; nothing was added.", status=400
                )
            data = loaded
        else:
            city, state_name = roster_identity()
            data = {
                "city": city,
                "state": state_name,
                "body": body,
                "retrieved": date.today().isoformat(),
                "sources": [],
                "members": [],
            }
        members = data.get("members")
        if not isinstance(members, list):
            members = []
            data["members"] = members
        wanted = " ".join(name.split()).casefold()
        if any(
            isinstance(m, dict) and " ".join(str(m.get("name", "")).split()).casefold() == wanted
            for m in members
        ):
            return roster_page(form, error="That name is already on this roster.", status=400)
        words = name.split()
        members.append(
            {
                "name": name,
                "first": words[0],
                "last": " ".join(words[1:]),
                "role": role,
                "source": source,
                "entered": date.today().isoformat(),
            }
        )
        sources = data.get("sources")
        if not isinstance(sources, list):
            sources = []
            data["sources"] = sources
        if source not in sources:
            sources.append(source)
        data["hand"] = True
        data["note"] = "Entered on the Roster page; each name's source is in its member entry."
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        path.write_text(text, encoding="utf-8", newline="\n")
        return _redirect("/roster?notice=added")

    @app.post("/roster/remove")
    async def roster_remove(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        field_error, error = roster_body_error(form)
        if error:
            return roster_page(form, error=error, error_field=field_error, status=400)
        assert state.city_dir is not None
        body = str(form.get("body", "")).strip()
        name = " ".join(str(form.get("name", "")).split())
        path = roster_path(body)
        if not path.is_file():
            return roster_page(form, error="That body has no roster file yet.", status=400)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return roster_page(
                form, error=f"{path.name} could not be read; nothing was removed.", status=400
            )
        members = data.get("members") if isinstance(data, dict) else None
        wanted = name.casefold()
        member = next(
            (
                m
                for m in (members if isinstance(members, list) else [])
                if isinstance(m, dict)
                and " ".join(str(m.get("name", "")).split()).casefold() == wanted
            ),
            None,
        )
        if member is None:
            return roster_page(form, error="That name is not on this roster.", status=400)
        if not str(member.get("source", "")).strip():
            return roster_page(
                form,
                error="Only names entered on this page can be removed here.",
                status=400,
            )
        assert isinstance(members, list)
        members.remove(member)
        if not members and data.get("hand") is True:
            path.unlink()
            return _redirect("/roster?notice=removed")
        text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        path.write_text(text, encoding="utf-8", newline="\n")
        return _redirect("/roster?notice=removed")

    def city_page(
        form: Mapping[str, str] | None = None,
        *,
        notice: str = "",
        error: str = "",
        error_field: str = "",
        status: int = 200,
    ) -> HTMLResponse:
        if form is None and state.city_dir is not None:
            try:
                form = city_file.read_identity(state.city_dir)
            except city_file.CityError as exc:
                error = f"{state.city_dir / city_file.CITY_FILE} cannot be read: {exc}"
        found_platforms: list[str] = []
        if state.city_dir is not None:
            try:
                from civiccast_brief.citybuild.build import video_platforms

                found_platforms = list(video_platforms(city_sources.load_sources(state.city_dir)))
            except city_sources.SourceError:
                pass
        return state.page(
            "city.html",
            status=status,
            title="City",
            platforms=city_file.PLATFORMS,
            found_platforms=found_platforms,
            form=dict(form or {}),
            notice=notice,
            error=error,
            error_field=error_field,
            path=(state.city_dir / city_file.CITY_FILE) if state.city_dir else None,
        )

    @app.get("/city", response_class=HTMLResponse)
    def city(saved: str = "") -> HTMLResponse:
        notice = ""
        if saved and state.city_dir is not None:
            notice = f"Saved to {state.city_dir / city_file.CITY_FILE}."
        return city_page(notice=notice)

    @app.post("/city")
    async def save_city(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        if state.city_dir is None:
            return city_page(form, error="Start the desk with --city to save the city.", status=400)
        try:
            city_file.save_identity(state.city_dir, form)
        except city_file.CityFieldError as exc:
            return city_page(form, error=f"Not saved: {exc}", error_field=exc.field, status=400)
        except (city_file.CityError, OSError) as exc:
            return city_page(form, error=f"Not saved: {exc}", status=400)
        return _redirect("/city?saved=1")

    @app.get("/voices", response_class=HTMLResponse)
    def voices_page(saved: str = "") -> HTMLResponse:
        notice = ""
        if saved and state.city_dir is not None:
            try:
                notice = voices.saved_notice(voices.load(state.city_dir))
            except voices.VoicesError:
                notice = "Saved."
        return state.voices_page(notice=notice)

    @app.post("/voices")
    async def save_voices(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        if state.city_dir is None:
            return state.voices_page(
                form=form, error="Start the desk with --city to save the voices.", status=400
            )
        try:
            current = voices.load(state.city_dir)
            voices.save(state.city_dir, voices.from_form(form, current))
        except voices.VoicesError as exc:
            return state.voices_page(
                form=form, error=f"Not saved: {exc}", error_field=exc.field, status=400
            )
        except OSError as exc:
            return state.voices_page(form=form, error=f"Not saved: {exc}", status=400)
        return _redirect("/voices?saved=1")

    @app.get("/setup/computer", response_class=HTMLResponse)
    async def computer_page() -> HTMLResponse:
        checks = await run_in_threadpool(setup_check.run_checks)
        return state.page("computer.html", title="This computer", checks=checks, notice="")

    @app.post("/setup/computer")
    async def check_computer(request: Request) -> Response:
        form = await read_form(request)
        if form is None:
            return bad_token()
        signed_in = form.get("claude") == "1"
        checks = await run_in_threadpool(setup_check.run_checks, claude_signin=signed_in)
        notice = "Claude sign-in checked." if signed_in else "Checked again."
        return state.page("computer.html", title="This computer", checks=checks, notice=notice)

    @app.get("/sources", response_class=HTMLResponse)
    def sources(edit: str = "", done: str = "", id: str = "") -> HTMLResponse:
        form: dict[str, str] = {}
        rows: list[city_sources.Source] = []
        if state.city_dir is not None:
            try:
                rows = city_sources.load_sources(state.city_dir)
            except city_sources.SourceError:
                rows = []
        if edit:
            found = [s for s in rows if s.id == edit]
            if not found:
                return state.sources_page(
                    error=f"No source {edit}; it may have been removed.", status=404
                )
            form = {
                k: ("\n".join(v) if k == "bodies" else str(v))
                for k, v in found[0].to_json().items()
                if k != "id"
            }
            if found[0].kind == "webpage":
                form["page_url"] = form.pop("url", "")
            if found[0].kind == "civicclerk":
                form["clerk_tenant"] = form.pop("tenant", "")
            if found[0].kind == "escribe":
                form["escribe_tenant"] = form.pop("tenant", "")
            if found[0].kind == "civicweb":
                form["civicweb_tenant"] = form.pop("tenant", "")
            if found[0].kind == "laserfiche":
                form["laserfiche_url"] = form.pop("url", "")
            if found[0].kind == "cablecast":
                form["cablecast_host"] = form.pop("host", "")
        return state.sources_page(form=form, editing=edit, notice=source_notice(done, id, rows))

    def source_notice(done: str, source_id: str, rows: list[city_sources.Source]) -> str:
        where = state.city_dir / city_sources.SETTINGS_NAME if state.city_dir else ""
        match = next((s for s in rows if s.id == source_id), None)
        if done in ("added", "saved") and match is not None:
            verb = "Added" if done == "added" else "Saved"
            return f"{verb} {match.address} for {', '.join(match.bodies)}. Saved to {where}."
        if done == "found" and state.found_lines:
            lines, state.found_lines = state.found_lines, []
            return " ".join(line.rstrip(".") + "." for line in lines)
        if done == "removed" and match is None and _SOURCE_ID.match(source_id):
            what = state.removed.pop(source_id, "") or source_id
            return f"Removed {what}. Saved to {where}."
        return ""

    @app.get("/sources/find", response_class=HTMLResponse)
    def find_page(request: Request) -> HTMLResponse:
        form = _city_names(state.city_dir)
        # The hub links here after "Add a city", with the name and state it was given.
        name = request.query_params.get("name", "").strip()
        region = request.query_params.get("state", "").strip()
        if name:
            form["name"] = name
        if region:
            form["state"] = region
        return state.page(
            "find.html",
            title="Find sources",
            form=form,
            found=None,
            error="",
            error_field="",
        )

    @app.post("/sources/find", response_class=HTMLResponse)
    async def find_search(request: Request) -> Response:
        from civiccast_brief.citybuild import browser
        from civiccast_brief.citybuild.cli import parse_also
        from civiccast_brief.citybuild.search import search_city

        form = await read_form(request)
        if form is None:
            return bad_token()

        def again(error: str, error_field: str = "", status: int = 400) -> HTMLResponse:
            return state.page(
                "find.html",
                status=status,
                title="Find sources",
                form=form,
                found=None,
                error=error,
                error_field=error_field,
            )

        if state.city_dir is None:
            return again("Start the desk with --city to find and save sources.")
        name, region = form.get("name", "").strip(), form.get("state", "").strip()
        if not name:
            return again("Enter the city's name.", "name")
        if not region:
            return again("Enter the state, like CO or Colorado.", "state")
        lines = [line for line in form.get("also", "").splitlines() if line.strip()]
        try:
            extra = parse_also(lines)
        except ValueError as exc:
            return again(str(exc).replace("--also ", "The line "), "also")
        fetcher = state.make_fetcher()
        found = await run_in_threadpool(
            _then_close_chrome,
            search_city,
            name,
            region,
            website=form.get("website", "").strip() or None,
            extra=extra,
            fetcher=fetcher,
            open_in_browser=browser.open_page,
        )
        search_id = secrets.token_urlsafe(9)
        state.searches[search_id] = found
        while len(state.searches) > MAX_SEARCHES:
            state.searches.pop(next(iter(state.searches)))
        return state.page(
            "find.html",
            title="Find sources",
            # The "other bodies" lines have been searched; show the city fields, not them, so
            # a second Search does not send the same lines again.
            form={key: value for key, value in form.items() if key != "also"},
            found=found,
            search_id=search_id,
            bodies=_body_choices(found, state.city_dir),
            kind_labels=city_sources.KIND_LABELS,
            error="",
            error_field="",
        )

    @app.post("/sources/find/save")
    async def find_save(request: Request) -> Response:
        from civiccast_brief.citybuild import browser
        from civiccast_brief.citybuild.build import build_city
        from civiccast_brief.citybuild.search import Candidate

        raw = await request.form()
        form = {k: str(v) for k, v in raw.items()}
        if not state.token_ok(form):
            return bad_token()
        if state.city_dir is None:
            return state.sources_page(
                error="Start the desk with --city to save sources.", status=400
            )
        found = state.searches.get(form.get("search", ""))
        if found is None:
            return state.page(
                "find.html",
                status=400,
                title="Find sources",
                form=_city_names(state.city_dir),
                found=None,
                error_field="",
                error="That search is no longer kept. Search again, then add.",
            )
        chosen = [str(v) for v in raw.getlist("chosen")]
        search_id = form.get("search", "")

        def show(error: str) -> HTMLResponse:
            return state.page(
                "find.html",
                status=400,
                title="Find sources",
                form=_city_names(state.city_dir),
                found=found,
                search_id=search_id,
                bodies=_body_choices(found, state.city_dir),
                error_field="",
                kind_labels=city_sources.KIND_LABELS,
                error=error,
            )

        if not chosen:
            return show("Nothing was added: check at least one source.")
        try:
            saved = {source.id: source for source in city_sources.load_sources(state.city_dir)}
        except city_sources.SourceError as exc:
            return state.sources_page(error=f"Not saved: {exc}", status=400)
        picked_ids = set(chosen)
        narrowed: list[Any] = []
        for candidate in found.candidates:
            source_id = candidate.source.id
            if source_id not in picked_ids:
                continue
            ticked = {str(value) for value in raw.getlist(f"body:{source_id}")}
            picked = tuple(body for body in candidate.source.bodies if body in ticked)
            old = saved.get(source_id)
            if old is None:
                if not picked:
                    return show(f"Tick at least one body for {candidate.source.address}.")
                bodies = picked
            else:
                known = {body.casefold() for body in old.bodies}
                bodies = old.bodies + tuple(b for b in picked if b.casefold() not in known)
            narrowed.append(
                Candidate(dataclasses.replace(candidate.source, bodies=bodies), candidate.how)
            )
        # Only the ticked bodies go forward: a body removed on the Sources page must not come
        # back through merge_sources, which fills in every body a saved source lacks.
        to_save = dataclasses.replace(found, candidates=narrowed)
        try:
            built = await run_in_threadpool(
                _then_close_chrome,
                build_city,
                state.city_dir,
                to_save,
                chosen=[candidate.source.id for candidate in narrowed],
                fetcher=state.make_fetcher(),
                open_in_browser=browser.open_page,
            )
        except (OSError, city_sources.SourceError) as exc:
            return state.sources_page(error=f"Not saved: {exc}", status=400)
        state.found_lines = built.notice + [
            f"Filled in during the weekly run: {line}" for line in built.to_fill
        ]
        return _redirect("/sources?" + urlencode({"done": "found"}))

    @app.post("/sources/find/add-anyway")
    async def find_add_anyway(request: Request) -> Response:
        """Add a YouTube channel the search spotted but did not offer, the way an offered
        source is added (same writer, same notice)."""
        from civiccast_brief.citybuild import browser
        from civiccast_brief.citybuild.build import build_city

        form = await read_form(request)
        if form is None:
            return bad_token()
        if state.city_dir is None:
            return state.sources_page(
                error="Start the desk with --city to save sources.", status=400
            )
        search_id = form.get("search", "")
        found = state.searches.get(search_id)
        if found is None:
            return state.page(
                "find.html",
                status=400,
                title="Find sources",
                form=_city_names(state.city_dir),
                found=None,
                error_field="",
                error="That search is no longer kept. Search again, then add.",
            )

        def again(error: str) -> HTMLResponse:
            return state.page(
                "find.html",
                status=400,
                title="Find sources",
                form=_city_names(state.city_dir),
                found=found,
                search_id=search_id,
                bodies=_body_choices(found, state.city_dir),
                error_field="",
                kind_labels=city_sources.KIND_LABELS,
                error=error,
            )

        try:
            unread = found.unread[int(form.get("index", ""))]
        except (ValueError, IndexError):
            return again("That channel is not on the list any more. Search again.")
        if not unread.channel:
            return again("Only a YouTube channel can be added this way.")
        try:
            source = city_sources.make_source(
                "youtube", {"channel_id": unread.channel, "bodies": form.get("bodies", "")}
            )
        except city_sources.SourceError as exc:
            return again(f"Not added: {exc}")
        found.unread.remove(unread)
        found.add(source, f"added anyway ({unread.note})")
        try:
            built = await run_in_threadpool(
                _then_close_chrome,
                build_city,
                state.city_dir,
                found,
                chosen=[source.id],
                fetcher=state.make_fetcher(),
                open_in_browser=browser.open_page,
            )
        except (OSError, city_sources.SourceError) as exc:
            return state.sources_page(error=f"Not saved: {exc}", status=400)
        state.found_lines = built.notice + [f"Still to fill in: {line}" for line in built.to_fill]
        return _redirect("/sources?" + urlencode({"done": "found"}))

    @app.post("/sources/check")
    async def sources_check(request: Request) -> Response:
        """Read each source once, as ``city check`` does, and show READ or NOT READ per body."""
        from civiccast_brief.citybuild.cli import check_city, save_proofs

        form = await read_form(request)
        if form is None:
            return bad_token()
        if state.city_dir is None:
            return state.sources_page(
                error="Start the desk with --city to check sources.", status=400
            )
        source_id = form.get("source_id", "").strip() or None
        try:
            rows = city_sources.load_sources(state.city_dir)
            if source_id is not None and not any(s.id == source_id for s in rows):
                return state.sources_page(
                    error=f"No source {source_id}; it may have been removed.", status=404
                )
            if not rows:
                return state.sources_page(error="There are no sources to check yet.", status=400)
            # Captions stay off, as in the CLI: YouTube's captions are slow and paced.
            proofs = await run_in_threadpool(
                _then_close_chrome,
                check_city,
                state.city_dir,
                fetcher=state.make_fetcher(),
                source_id=source_id,
            )
        except city_sources.SourceError as exc:
            return state.sources_page(error=f"Not checked: {exc}", status=400)
        saved = ""
        if source_id is None:  # one source's result would overwrite the whole city's file
            try:
                saved = str(save_proofs(state.city_dir, proofs))
            except OSError as exc:
                saved = f"not saved: {exc}"
        return state.page(
            "check.html",
            title="Check",
            proofs=proofs,
            kind_labels=city_sources.KIND_LABELS,
            read=sum(p.ok for p in proofs),
            saved=saved,
            one_source=source_id is not None,
        )

    @app.post("/sources/cablecast-titles")
    async def cablecast_titles(request: Request) -> Response:
        """One public read of a Cablecast host's show list, when the user asks for it."""
        from civiccast_brief.citybuild.read import title_body_names
        from civiccast_brief.meeting import cablecast

        form = await read_form(request)
        if form is None:
            return bad_token()
        try:
            host = city_sources.make_source("cablecast", {**form, "bodies": "x"}).host
            shows = await run_in_threadpool(cablecast.list_shows, host)
        except city_sources.SourceError as exc:
            return state.sources_page(
                error=exc.args[0], error_field="cablecast_host", form=form, status=400
            )
        except cablecast.CablecastError as exc:
            return state.sources_page(
                error=f"Could not read the show list: {exc}", form=form, status=400
            )
        names = title_body_names([show.name for show in shows])
        return state.sources_page(
            form=form,
            editing=form.get("source_id", ""),
            cablecast_titles=names,
            notice="" if names else f"{host} lists no shows with video.",
        )

    @app.post("/sources/{action}")
    async def source_action(action: str, request: Request) -> Response:
        if action not in ("add", "edit", "remove"):
            return PlainTextResponse("Not found.\n", status_code=404)
        form = await read_form(request)
        if form is None:
            return bad_token()
        if state.city_dir is None:
            return state.sources_page(
                error="Start the desk with --city to save sources.", status=400
            )
        source_id = form.get("source_id", "")
        try:
            if action == "remove":
                old = next(
                    (s for s in city_sources.load_sources(state.city_dir) if s.id == source_id),
                    None,
                )
                city_sources.remove_source(state.city_dir, source_id)
                if old is not None:
                    state.removed[source_id] = f"{old.address} for {', '.join(old.bodies)}"
                done, new_id = "removed", source_id
            else:
                fields = dict(form)
                typed = form.get("channel_id", "").strip()
                if form.get("kind") == "youtube" and typed:
                    try:
                        fields["channel_id"] = await run_in_threadpool(
                            resolve_channel, typed, state.make_fetcher()
                        )
                    except ChannelError as exc:
                        raise city_sources.SourceError(str(exc), "channel_id") from exc
                source = city_sources.make_source(form.get("kind", ""), fields)
                if action == "add":
                    city_sources.add_source(state.city_dir, source)
                    done = "added"
                else:
                    city_sources.replace_source(state.city_dir, source_id, source)
                    done = "saved"
                new_id = source.id
        except city_sources.SourceError as exc:
            return state.sources_page(
                error=f"Not saved: {exc}",
                error_field=exc.field,
                form=form,
                editing=source_id if action == "edit" else "",
                status=400,
            )
        except OSError as exc:
            return state.sources_page(error=f"Not saved: {exc}", form=form, status=400)
        return _redirect("/sources?" + urlencode({"done": done, "id": new_id}))

    return app


def city_station(
    db: str | Path,
    city_dir: str | Path,
    *,
    weekly_work: str | Path,
    allow_schedule: bool = True,
) -> Station:
    """One city's Station, built the same way everywhere.

    The hub's per-city desks, ``review serve --city`` and ``review run-due`` all come through
    here, so all three read weekly.json and site.json the same way and get the same steps. A
    broken weekly.json starts the station with the schedule off, as ``_serve`` always has.
    ``allow_schedule=False`` keeps the in-process schedule off while leaving Run now and the
    publish queue working."""
    weekly_work = Path(weekly_work)
    weekly_work.mkdir(parents=True, exist_ok=True)
    settings = weekly_job.DEFAULT
    try:
        settings = weekly_job.load(city_dir)
    except weekly_job.WeeklyJobError as exc:
        print(f"warning: {exc}; starting with the schedule off", file=sys.stderr)
    site, site_warning = site_settings.for_city(db, city_dir)
    if site_warning:
        print(f"warning: {site_warning}", file=sys.stderr)
    return Station(
        db,
        weekly_job.job_steps(settings, city_dir, db, weekly_work),
        settings.schedule,
        cwd=Path(db).parent,
        scheduled=settings.enabled and allow_schedule,
        publish=site_settings.publish_steps(site, city_dir, db, weekly_work),
        publish_problem=site_problem(site, site_warning),
    )


def site_problem(settings: site_settings.SiteSettings, warning: str = "") -> Callable[[], str]:
    """The Station's ``publish_problem`` for a city's website settings."""
    if settings.live_script:
        script = Path(settings.live_script)
        return lambda: LIVE_TASKS.problem(script)
    return lambda: warning


def city_desk(
    store: ReviewStore,
    city_dir: str | Path,
    *,
    weekly_work: str | Path,
    auth: DeskAuth | None = None,
    root: str = "",
    writer: desk.Writer | None = None,
    cities: Callable[[], list[tuple[str, str]]] | None = None,
    current: str = "",
    allow_schedule: bool = True,
    external_runs: bool = False,
    hub: Any | None = None,
    token: str | None = None,
) -> tuple[FastAPI, Station]:
    """One city's plain desk and its weekly-job Station, built the same way everywhere.

    ``review serve --city`` and the hub's per-city desks both come through here, so the two
    read weekly.json, make the Station and mount the desk with the same code. The Station
    itself comes from :func:`city_station`, which ``review run-due`` also uses."""
    station = city_station(
        store.path, city_dir, weekly_work=weekly_work, allow_schedule=allow_schedule
    )
    app = make_desk_app(
        store,
        city_dir=city_dir,
        writer=writer,
        auth=auth,
        root=root,
        station=station,
        plain_weekly=True,
        weekly_work=weekly_work,
        cities=cities,
        current=current,
        allow_schedule=allow_schedule,
        external_runs=external_runs,
        hub=hub,
        token=token,
    )
    return app, station


def serve(app: FastAPI, port: int = DEFAULT_PORT) -> None:
    """Run the desk on 127.0.0.1 until Ctrl+C.

    Only a web server on this computer is believed about the visitor's address. uvicorn takes the
    last address in its X-Forwarded-For, the one that server added, not what the caller wrote.
    """
    import uvicorn

    uvicorn.run(
        app,
        host=BIND_HOST,
        port=port,
        log_level="warning",
        log_config=None,
        proxy_headers=True,
        forwarded_allow_ips=BIND_HOST,
    )
