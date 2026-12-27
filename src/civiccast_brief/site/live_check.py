"""Read-only checks that every live city's newest run reached its public site.

``python -m civiccast_brief.site live-check --cities cities.json`` takes a JSON list of
``{"slug", "name", "folder"}``. For each city it reads the newest weekly or publish log in
``<folder>\\live\\logs`` and compares the story and episode pages in
``<folder>\\live\\site\\sitemap.xml`` with the live ones in
``https://<slug>.civiccastbrief.org/sitemap.xml``. Nothing is written and nothing is deployed.

A log's start time comes from its name (``publish-?YYYY-MM-DD_HHMM``, local time), not its last
write, and the newest log is the one that started last. A run still going (started under 20 hours
ago with no end line) is not a problem, and neither is a missing page while it runs. A run is
over when the log has a "deploy exit code", "nothing deployed" or "upload failed" line; if it has
a "weekly run exit code" or "publish exit code" line (the wrapper writes it before it uploads and
deploys) then a log left unwritten for 60 minutes is over too. A stitching error line is not an
end line. A later hand deploy fixes a killed run: if the newest log has no deploy line but the
live site has every story and episode page of the local site, the city is OK.

The same sitemap reader gives the home page its meeting count (``site home --count-live``): one
count per distinct meeting, with audio or with a story alone, and never a weekly roundup. The
first meeting counted is the "since" date.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from civiccast_brief.site.model import InputError
from civiccast_brief.site.titles import MONTHS_SHORT

#: How long a run may go before it is late.
STALE = timedelta(hours=20)
#: A run with a wrapper exit line that has not written for this long is over.
SILENT = timedelta(minutes=60)
#: The seconds a live read may take before it counts as unreadable.
TIMEOUT_S = 20
#: A roundup's id ends in this (episode/build.py's meeting_slug), so its address says so.
ROUNDUP_SUFFIX = "-weekly-roundup"
#: The folders of a meeting's own page: with audio, and with a story alone.
MEETING_FOLDERS = ("episodes", "stories")
SITEMAP_LOC = "{http://www.sitemaps.org/schemas/sitemap/0.9}loc"
LOG_NAME_RE = re.compile(r"^(publish-)?\d{4}-\d{2}-\d{2}_\d{4}\.log$")
LOG_STAMP_RE = re.compile(r"^(?:publish-)?(?P<date>\d{4}-\d{2}-\d{2})_(?P<time>\d{4})\.log$")
DEPLOY_CODE_RE = re.compile(r"deploy exit code (-?\d+)")
#: Lines the wrapper writes last: once one is in the log, the run is over.
END_LINES = ("deploy exit code", "nothing deployed", "upload failed")
#: The wrapper writes one of these, then uploads media and deploys.
WRAPPER_EXIT_RE = re.compile(r"(?:weekly run|publish) exit code")
MEETING_DATE_RE = re.compile(r"^(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})(?:-|$)")

Fetcher = Callable[[str], str]


def default_fetch(url: str) -> str:
    """Read ``url`` as text, waiting no more than TIMEOUT_S seconds."""
    request = Request(url, headers={"User-Agent": "CivicCastBrief-live-check"})
    with urlopen(request, timeout=TIMEOUT_S) as response:
        return response.read().decode("utf-8", errors="replace")


@dataclass(frozen=True)
class Meeting:
    """One distinct meeting on a site, with the day it met."""

    key: str
    day: date


def parse_sitemap(text: str) -> tuple[str, ...]:
    """The page paths a sitemap lists. Raises ``ElementTree.ParseError`` on bad XML."""
    root = ElementTree.fromstring(text)
    return tuple(urlparse((node.text or "").strip()).path for node in root.iter(SITEMAP_LOC))


def page_key(path: str) -> str | None:
    """The id of the episode or story page at ``path``: ".../episodes/2026-11-03-longmont-city-council/".

    ``None`` for every other page: home, boards, topics, archive, an episode's transcript.
    """
    parts = path.strip("/").split("/")
    return parts[-1] if len(parts) >= 2 and parts[-2] in MEETING_FOLDERS else None


def _day(key: str) -> date | None:
    match = MEETING_DATE_RE.match(key)
    if match is None:
        return None
    try:
        return date(int(match["year"]), int(match["month"]), int(match["day"]))
    except ValueError:
        return None


def _same_meeting(story: str, episode: str) -> bool:
    """Whether a story-only page and an episode page are one meeting: the agenda and the video of
    a meeting can each get a page, with one id the start of the other. A special meeting, a
    hearing or a work session of the same day is a meeting of its own."""
    short, long = sorted((story, episode), key=len)
    rest = long.removeprefix(short)
    own = ("special", "hearing", "work-session")
    return rest.startswith("-") and not any(word in rest for word in own)


def meetings(paths: tuple[str, ...]) -> tuple[Meeting, ...] | None:
    """One entry per distinct meeting, oldest first; roundups left out.

    ``None`` when a counted page has no meeting date in its id: a "since" date could not be
    trusted then, so the caller keeps what it has instead of printing a wrong count.
    """
    found: dict[str, Meeting] = {}
    for path in paths:
        key = page_key(path)
        if key is None or key in found or ROUNDUP_SUFFIX in key.lower():
            continue
        day = _day(key)
        if day is None:
            return None
        found[key] = Meeting(key=key, day=day)
    episodes = {key for path in paths if "/episodes/" in path and (key := page_key(path))}
    for key in found.keys() - episodes:
        if any(_same_meeting(key, episode) for episode in episodes):
            del found[key]
    return tuple(sorted(found.values(), key=lambda meeting: (meeting.day, meeting.key)))


def count_note(text: str) -> str | None:
    """ "11 meetings since Sept. 22" from a sitemap, or ``None`` when no count can be trusted."""
    found = meetings(parse_sitemap(text))
    if not found:
        return None
    first = found[0].day
    count = len(found)
    plural = "" if count == 1 else "s"
    return f"{count} meeting{plural} since {MONTHS_SHORT[first.month - 1]} {first.day}"


# --- the live-check command ------------------------------------------------------------------


@dataclass(frozen=True)
class LiveCity:
    slug: str
    name: str
    folder: Path


def load_cities(path: Path) -> tuple[LiveCity, ...]:
    """Read and check the live-check cities file. Raises InputError with every problem."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise InputError([f"{path}: cannot read: {exc}"]) from exc
    if not isinstance(data, list):
        raise InputError([f"{path}: must be a JSON list of cities"])
    problems: list[str] = []
    cities: list[LiveCity] = []
    for number, item in enumerate(data, start=1):
        where = f"{path.name} city {number}"
        if not isinstance(item, dict):
            problems.append(f"{where}: must be an object")
            continue
        texts: dict[str, str] = {}
        bad = False
        for key in ("slug", "name", "folder"):
            value = item.get(key)
            if not isinstance(value, str) or not value.strip():
                problems.append(f"{where}: {key} must be a non-empty string")
                value = ""
                bad = True
            texts[key] = value.strip()
        if not bad:
            cities.append(
                LiveCity(slug=texts["slug"], name=texts["name"], folder=Path(texts["folder"]))
            )
    if problems:
        raise InputError(problems)
    return tuple(cities)


def log_start(log: Path) -> datetime:
    """When the run that wrote ``log`` started: its name's local time, else its file time."""
    match = LOG_STAMP_RE.match(log.name)
    if match is not None:
        try:
            started = datetime.strptime(f"{match['date']} {match['time']}", "%Y-%m-%d %H%M")
        except ValueError:
            pass
        else:
            # The stamp is local time, as the wrapper wrote it.
            return started.astimezone(UTC)
    return datetime.fromtimestamp(log.stat().st_mtime, tz=UTC)


def newest_log(logs: Path) -> Path | None:
    """The weekly or publish log in ``logs`` that started last."""
    if not logs.is_dir():
        return None
    found = [
        path
        for path in logs.iterdir()
        if path.is_file() and LOG_NAME_RE.match(path.name) and LOG_STAMP_RE.match(path.name)
    ]
    return max(found, key=log_start, default=None)


def _meeting_pages(text: str) -> tuple[str, ...]:
    """The story and episode pages a sitemap lists, weekly roundups with them."""
    return tuple(path for path in parse_sitemap(text) if page_key(path) is not None)


def _local_pages(folder: Path) -> tuple[str, ...]:
    path = folder / "live" / "site" / "sitemap.xml"
    try:
        return _meeting_pages(path.read_text(encoding="utf-8"))
    except (OSError, ElementTree.ParseError):
        return ()


def _hours(age: timedelta) -> str:
    hours = int(age.total_seconds() // 3600)
    return f"{hours} hour{'s' if hours != 1 else ''}"


def check_city(
    city: LiveCity,
    *,
    fetch: Fetcher = default_fetch,
    now: datetime | None = None,
) -> list[str] | None:
    """The problems for one city, [] when it is OK, or ``None`` when it has no run log."""
    now = now or datetime.now(UTC)
    log = newest_log(city.folder / "live" / "logs")
    if log is None:
        return None
    text = log.read_text(encoding="utf-8", errors="replace")
    lowered = text.lower()
    age = now - log_start(log)
    silent = now - datetime.fromtimestamp(log.stat().st_mtime, tz=UTC)
    local = _local_pages(city.folder)

    problems: list[str] = []
    if "nothing deployed" in lowered:
        problems.append("the newest run says nothing was deployed")
    if "upload failed" in lowered:
        problems.append("the newest run's media upload failed")
    failed = [int(code) for code in DEPLOY_CODE_RE.findall(lowered) if int(code) != 0]
    if failed:
        problems.append(f"the newest run's deploy failed (exit code {failed[0]})")

    has_deploy_line = "deploy exit code" in lowered
    has_end_line = any(marker in lowered for marker in END_LINES)
    if has_end_line or age > STALE:
        still_running = False
    elif silent < SILENT:
        still_running = True
    else:
        # Past its last write: over once the wrapper said the run ended, else still going.
        still_running = WRAPPER_EXIT_RE.search(lowered) is None

    live: tuple[str, ...] | None = None
    live_problem: str | None = None
    sitemap_url = f"https://{city.slug}.civiccastbrief.org/sitemap.xml"
    try:
        live = _meeting_pages(fetch(sitemap_url))
    except (OSError, ValueError, ElementTree.ParseError) as exc:
        live_problem = f"the live site's page list could not be read ({sitemap_url}: {exc})"

    if age > STALE and not has_deploy_line:
        # A killed run whose pages a later hand deploy already put on the site is fine.
        hand_deployed = live is not None and bool(local) and set(local) <= set(live)
        if not hand_deployed:
            problems.append(
                f"the newest run ({log.name}) started {_hours(age)} ago and never reported a deploy"
            )

    if live_problem is not None:
        problems.append(live_problem)
    elif live is not None and not still_running:
        missing = [path for path in local if path not in live]
        if missing:
            shown = "; ".join(missing[:3])
            problems.append(
                f"the live site is missing {len(missing)} page(s) the local site has: {shown}"
            )

    return problems


def run(cities_file: Path, *, fetch: Fetcher = default_fetch, now: datetime | None = None) -> int:
    """Print one line per city and return 0 when every city is OK, else 1."""
    cities = load_cities(cities_file)
    failed = False
    for city in cities:
        problems = check_city(city, fetch=fetch, now=now)
        if problems is None:
            print(
                f"{city.name}: no weekly or publish log in {city.folder / 'live' / 'logs'}; skipped"
            )
            continue
        if not problems:
            print(f"{city.name}: OK")
            continue
        failed = True
        print(f"{city.name}: {'; '.join(problems)}")
    return 1 if failed else 0


def main(cities_file: Path) -> int:
    try:
        return run(cities_file)
    except InputError as exc:
        for problem in exc.problems:
            print(f"input error: {problem}", file=sys.stderr)
        return 1
