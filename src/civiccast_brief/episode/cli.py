"""Command line: ``python -m civiccast_brief.episode stage|assemble|story|names``."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from civiccast_brief.audio.errors import AudioError
from civiccast_brief.episode.build import (
    EpisodeError,
    assemble,
    assemble_story,
    refresh_name_fixes,
    stage,
)
from civiccast_brief.review.store import ReviewError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m civiccast_brief.episode")
    commands = parser.add_subparsers(dest="command", required=True)
    s = commands.add_parser("stage", help="put a meeting run on the editor desk")
    s.add_argument("--db", type=Path, required=True, help="review database")
    s.add_argument("--meeting", type=Path, required=True, help="meeting run folder")
    s.add_argument("--script", type=Path, required=True, help="checked script.json")
    s.add_argument("--roster", type=Path, help="the body roster used to check the written script")
    s.add_argument(
        "--story", type=Path, help="the finished story (article.json) the script was written from"
    )
    s.add_argument("--recheck", action="store_true", help="retry an unchanged failed draft")
    s.add_argument(
        "--redo",
        action="store_true",
        help="replace the content of the meeting's existing item instead of skipping it",
    )
    s.add_argument(
        "--require-published", action="store_true", help="report a script check failure as an error"
    )
    s.add_argument(
        "--review-only",
        action="store_true",
        help="put the item in review even if its checks pass",
    )
    a = commands.add_parser("assemble", help="write one site episode JSON from an approved item")
    a.add_argument("--item", type=Path, required=True, help="exported item folder")
    a.add_argument("--meeting", type=Path, required=True, help="meeting run folder")
    a.add_argument("--script", type=Path, required=True, help="the script.json that was staged")
    a.add_argument("--audio", type=Path, required=True, help="audio folder (episode.mp3 ...)")
    a.add_argument("--media-base-url", required=True, help="where the MP3s will be served")
    a.add_argument("--city", required=True, help="city slug, e.g. longmont")
    a.add_argument("--published", required=True, help="publish time, ISO 8601 with offset")
    a.add_argument("--out", type=Path, required=True, help="episode JSON file to write")
    a.add_argument("--article", type=Path, help="exported, published article item folder")
    a.add_argument("--slug", help="id to use instead of the one computed from the recap")
    t = commands.add_parser(
        "story", help="write one stand-alone story file (no audio) from a published article"
    )
    t.add_argument("--article", type=Path, required=True, help="exported, published article item")
    t.add_argument("--meeting", type=Path, required=True, help="meeting run folder")
    t.add_argument("--city", required=True, help="city slug, e.g. longmont")
    t.add_argument("--published", required=True, help="publish time if the item has none")
    t.add_argument("--out", type=Path, required=True, help="story JSON file to write")
    t.add_argument("--slug", help="id to use instead of the one computed from the recap")
    n = commands.add_parser(
        "names", help="set a built site file's name fixes from the meeting's current records"
    )
    n.add_argument("--file", type=Path, required=True, help="built episode or story JSON")
    n.add_argument("--meeting", type=Path, required=True, help="meeting run folder")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "stage":
            item = stage(
                args.db,
                args.meeting,
                args.script,
                auto_publish=not args.review_only,
                roster_path=args.roster,
                recheck=args.recheck,
                require_published=args.require_published,
                redo=args.redo,
                story=args.story,
            )
            print(f"{'rechecked' if args.recheck else 'staged'} item {item}")
            return 0
        if args.command == "names":
            changed = refresh_name_fixes(args.file, args.meeting)
            print(f"{'updated' if changed else 'unchanged'} {args.file}")
            return 0
        if args.command == "story":
            story = assemble_story(
                article_dir=args.article,
                meeting_dir=args.meeting,
                city_slug=args.city,
                published=args.published,
                slug=args.slug,
            )
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(
                json.dumps(story, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            print(f"wrote {args.out} ({story['id']})")
            return 0
        episode = assemble(
            item_dir=args.item,
            meeting_dir=args.meeting,
            script_json=args.script,
            audio_dir=args.audio,
            media_base_url=args.media_base_url,
            city_slug=args.city,
            published=args.published,
            article_dir=args.article,
            slug=args.slug,
        )
    except (EpisodeError, ReviewError, AudioError, OSError, KeyError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    args.out.write_text(json.dumps(episode, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {args.out} ({episode['id']})")
    return 0
