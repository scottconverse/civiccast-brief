"""The CivicCast Brief home page (civiccastbrief.org): logo A and a card for each live city.

Input is a JSON file with a list of cities. Only cities with "live": true are listed, so a city
that is still being set up (or one that was dropped) never shows on the page.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from xml.etree import ElementTree

from civiccast_brief.site import build, images, live_check, seo
from civiccast_brief.site.model import InputError
from civiccast_brief.site.pages import (
    ANALYTICS_CONNECT_ORIGIN,
    ANALYTICS_SCRIPT,
    ANALYTICS_SCRIPT_ORIGIN,
    ANALYTICS_TOKEN,
    FAVICON_PNG,
    FAVICON_SVG,
)
from civiccast_brief.site.render import make_environment, render
from civiccast_brief.site.urls import Urls

DEFAULT_CITIES = Path(__file__).parent / "home_cities.json"
SHARE_PATH = "/assets/share.png"

#: The sign-up pages on signup.civiccastbrief.org (another origin) use the same font files,
#: so the fonts carry a CORS header.
HOME_HEADERS_FILE = build.HEADERS_FILE + "/assets/fonts/*\n  Access-Control-Allow-Origin: *\n"


@dataclass(frozen=True)
class HomeCity:
    name: str
    state: str
    url: str
    bodies: str
    note: str
    live: bool


@dataclass(frozen=True)
class HomeReport:
    out_dir: Path
    cities: tuple[str, ...]
    files_written: int


def load_cities(path: Path) -> tuple[HomeCity, ...]:
    """Read and check the cities file. Raises InputError with every problem found."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise InputError([f"{path}: cannot read: {exc}"]) from exc
    if not isinstance(data, list):
        raise InputError([f"{path}: must be a JSON list of cities"])
    problems: list[str] = []
    cities: list[HomeCity] = []
    for number, item in enumerate(data, start=1):
        where = f"{path.name} city {number}"
        if not isinstance(item, dict):
            problems.append(f"{where}: must be an object")
            continue
        texts: dict[str, str] = {}
        for key in ("name", "state", "url", "bodies", "note"):
            value = item.get(key, "")
            required = key in ("name", "state", "url")
            if not isinstance(value, str) or (required and not value.strip()):
                problems.append(f"{where}: {key} must be a non-empty string")
                value = ""
            texts[key] = value.strip()
        live = item.get("live", False)
        if not isinstance(live, bool):
            problems.append(f"{where}: live must be true or false")
            live = False
        parsed = urlparse(texts["url"])
        if texts["url"] and (parsed.scheme != "https" or not parsed.netloc):
            problems.append(f"{where}: url must be an https:// address")
        cities.append(HomeCity(live=live, **texts))
    if problems:
        raise InputError(problems)
    return tuple(cities)


def home_context(cities: tuple[HomeCity, ...], urls: Urls) -> dict[str, Any]:
    return {
        "cities": [city for city in cities if city.live],
        "not_found": False,
        "canonical": urls.absolute("/"),
        "og_image": urls.absolute(SHARE_PATH),
        "favicon_svg": urls.href(FAVICON_SVG),
        "favicon_png": urls.href(FAVICON_PNG),
        "analytics": {
            "token": ANALYTICS_TOKEN,
            "script": ANALYTICS_SCRIPT,
            "script_origin": ANALYTICS_SCRIPT_ORIGIN,
            "connect_origin": ANALYTICS_CONNECT_ORIGIN,
        },
    }


def sitemap_url(city: HomeCity) -> str:
    """The city's public list of pages: https://<city>.civiccastbrief.org/sitemap.xml."""
    parsed = urlparse(city.url)
    return f"{parsed.scheme}://{parsed.netloc}/sitemap.xml"


def live_note(city: HomeCity, fetch: Callable[[str], str]) -> str | None:
    """The note counted from the live sitemap, or None when it cannot be trusted (the caller keeps
    the typed note and says why on stderr)."""
    url = sitemap_url(city)
    try:
        note = live_check.count_note(fetch(url))
    except (OSError, ValueError, ElementTree.ParseError) as exc:
        print(f"{city.name}: kept the typed note; cannot read {url}: {exc}", file=sys.stderr)
        return None
    if note is None:
        print(
            f"{city.name}: kept the typed note; {url} lists no readable meetings", file=sys.stderr
        )
    return note


def llms_text(cities: tuple[HomeCity, ...], urls: Urls) -> str:
    """Plain summary of the home page for AI tools: what this is and where each live city is."""
    listed = "".join(f"- [{city.name}, {city.state}]({city.url})\n" for city in cities if city.live)
    return (
        "# CivicCast Brief\n\n"
        "> Short, cited news stories about local public meetings, some with a podcast episode. "
        "Citations link to the moment in the meeting video or to the document page. "
        "The software is open source "
        "(Apache-2.0), self-hosted and Windows-first.\n\n"
        "## Cities\n\n"
        f"{listed or 'No cities are live yet.' + chr(10)}\n"
        "## Software\n\n"
        f"- [Home]({urls.absolute('/')})\n"
        "- [Source code](https://github.com/scottconverse/civiccast-brief)\n"
    )


def build_home(
    cities_file: Path,
    out_dir: Path,
    base_url: str,
    *,
    count_live: bool = False,
    fetch: Callable[[str], str] | None = None,
) -> HomeReport:
    """Write the home page into out_dir (empty, or from an earlier build).

    With ``count_live``, each live city's note is counted from its public sitemap; one that
    cannot be read or lists no meetings keeps that city's typed note. ``fetch`` is injectable
    for tests and defaults to a 20-second HTTPS read.
    """
    urls = Urls.from_base(base_url)
    cities = load_cities(cities_file)
    if count_live:
        read_sitemap = fetch if fetch is not None else live_check.default_fetch
        counted: list[HomeCity] = []
        for city in cities:
            note = live_note(city, read_sitemap) if city.live else None
            counted.append(replace(city, note=note) if note else city)
        cities = tuple(counted)
    context = home_context(cities, urls)
    build.prepare_output(out_dir)
    files = build.write_static(out_dir)
    build.write_file(out_dir, SHARE_PATH, images.share_png())
    env = make_environment(urls)
    # Cloudflare Pages answers an unknown address with 404.html and a 404 status; without it,
    # Pages serves the home page with a 200.
    missing = {**context, "not_found": True}
    build.write_file(out_dir, "404.html", render(env, "landing.html", missing))
    build.write_file(out_dir, build.HEADERS_PATH, HOME_HEADERS_FILE)
    build.write_file(out_dir, build.HOME_PAGE, render(env, "landing.html", context))
    build.write_file(out_dir, build.SITEMAP_PATH, seo.sitemap_xml(urls, ["/"]))
    build.write_file(out_dir, build.ROBOTS_PATH, seo.robots_txt(urls))
    build.write_file(out_dir, "llms.txt", llms_text(cities, urls))
    return HomeReport(
        out_dir=out_dir,
        cities=tuple(city.name for city in context["cities"]),
        files_written=files + 7,
    )
