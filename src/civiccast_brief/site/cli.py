"""Command line for the site builder.

``python -m civiccast_brief.site build`` writes one city's site. ``python -m civiccast_brief.site home``
writes the civiccastbrief.org home page that lists the live cities.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from civiccast_brief.site import live_check, stills
from civiccast_brief.site.build import build_site
from civiccast_brief.site.home import DEFAULT_CITIES, build_home
from civiccast_brief.site.model import InputError, NoPageLeft


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m civiccast_brief.site",
        description="Build the CivicCast Brief static site and podcast feed from episode JSON files.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="write the site into an output folder")
    build.add_argument(
        "--episodes", required=True, type=Path, help="folder with city.json and episode JSON files"
    )
    build.add_argument(
        "--out", required=True, type=Path, help="output folder (empty, or from an earlier build)"
    )
    build.add_argument(
        "--base-url",
        required=True,
        help="public address of the site, such as https://longmont.civiccastbrief.org",
    )
    build.add_argument(
        "--publisher-db",
        type=Path,
        help="local desk database for explicitly curated newsletters and optional funding",
    )
    build.add_argument(
        "--stills",
        action="store_true",
        help="take each meeting video's still image once (kept in <episodes>/stills) "
        "and serve it from the site: a YouTube thumbnail, or an ffmpeg frame from the "
        "meeting's own media",
    )
    build.add_argument(
        "--left-out",
        type=Path,
        help="also write what is not on the site, and why, to this JSON file",
    )
    build.add_argument(
        "--allow-empty",
        action="store_true",
        help="build the site even when damaged files leave it no page "
        "(without this, the old site is kept)",
    )
    build.add_argument(
        "--past-pages",
        type=Path,
        help='JSON list of the paths of the pages the site ever had ("/episodes/<id>/"), the most '
        "wanted rule first; one that is not in this build redirects to the home page, or an "
        "episode's to its story",
    )
    build.add_argument(
        "--episode-stories",
        type=Path,
        help="JSON object: the story id for each episode id that is not the same",
    )
    home = commands.add_parser("home", help="write the civiccastbrief.org home page")
    home.add_argument(
        "--cities",
        type=Path,
        default=DEFAULT_CITIES,
        help='JSON list of cities; only those with "live": true are shown (default: the packaged list)',
    )
    home.add_argument(
        "--out", required=True, type=Path, help="output folder (empty, or from an earlier build)"
    )
    home.add_argument(
        "--base-url", default="https://civiccastbrief.org", help="public address of the home page"
    )
    home.add_argument(
        "--count-live",
        action="store_true",
        help="count each live city's meetings from its public sitemap, and write the note "
        "(a sitemap that cannot be read or lists no meetings keeps the typed note)",
    )
    live = commands.add_parser(
        "live-check",
        help="read only: report each live city whose newest run did not reach its site",
    )
    live.add_argument(
        "--cities",
        required=True,
        type=Path,
        help='JSON list of live cities: [{"slug", "name", "folder"}]',
    )
    return parser


def _home(args: argparse.Namespace) -> int:
    try:
        report = build_home(args.cities, args.out, args.base_url, count_live=args.count_live)
    except InputError as exc:
        for problem in exc.problems:
            print(f"input error: {problem}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    listed = ", ".join(report.cities) or "none"
    print(f"built the home page into {report.out_dir}; live cities: {listed}")
    return 0


def _write_left_out(path: Path | None, left_out: Sequence[tuple[str, str]]) -> None:
    if path is not None:
        path.write_text(json.dumps(dict(left_out), indent=2), encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "home":
        return _home(args)
    if args.command == "live-check":
        return live_check.main(args.cities)
    if args.command != "build":
        return 2
    try:
        report = build_site(
            args.episodes,
            args.out,
            args.base_url,
            fetch_still=stills.download if args.stills else None,
            fetch_media=stills.media_still if args.stills else None,
            publisher_db=args.publisher_db,
            allow_empty=args.allow_empty,
            past_pages=json.loads(args.past_pages.read_text("utf-8")) if args.past_pages else (),
            story_of=json.loads(args.episode_stories.read_text("utf-8"))
            if args.episode_stories
            else None,
        )
    except InputError as exc:
        if isinstance(exc, NoPageLeft):
            _write_left_out(args.left_out, exc.left_out)
        for problem in exc.problems:
            print(f"input error: {problem}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(
        f"built {report.episodes} approved episode(s) and {report.stories} story(ies) "
        f"without audio into {report.out_dir}"
    )
    for episode_id, reason in report.excluded:
        print(f"left out {episode_id}: {reason}")
    _write_left_out(args.left_out, report.excluded)
    print(
        f"pages: {len(report.pages)}, feed items: {report.feed_items}, files: {report.files_written}"
    )
    return 0
