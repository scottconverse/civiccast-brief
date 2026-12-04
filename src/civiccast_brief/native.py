"""Native operator launch, user data and OS services for packaged installations."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path


def data_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/CivicCast Brief"
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CivicCastBrief"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "civiccast-brief"


def open_when_ready(url: str) -> None:
    """Open only after this local desk responds; no arbitrary launch delay."""
    for _ in range(100):
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                if response.status == 200:
                    webbrowser.open(url)
                    return
        except (OSError, urllib.error.URLError):
            time.sleep(0.2)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data", type=Path, default=data_dir(), help="operator's private data folder"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    desk = commands.add_parser("desk", help="open the editor desk")
    desk.add_argument("--no-browser", action="store_true")
    desk.add_argument("--port", type=int, default=8765)
    schedule = commands.add_parser("schedule", help="manage the current user's weekly scheduler")
    schedule.add_argument("action", choices=("install", "status", "remove"))
    secret = commands.add_parser("credential", help="save/remove a key in the OS credential store")
    secret.add_argument("action", choices=("set", "delete"))
    secret.add_argument("target", help="credential target named by the setup instructions")
    commands.add_parser("doctor", help="show interpreter, data folder and discovered tools")
    args = parser.parse_args(argv)
    if args.command == "doctor":
        print(
            json.dumps(
                {
                    "python": sys.executable,
                    "platform": sys.platform,
                    "data": str(args.data),
                    "tools": {
                        name: shutil.which(name)
                        for name in ("uv", "ffmpeg", "ffprobe", "claude", "ollama")
                    },
                },
                indent=2,
            )
        )
        return 0
    if args.command == "credential":
        from civiccast_brief.record.credentials import delete_credential, write_credential

        if args.action == "set":
            value = getpass.getpass("Secret (stored only in the OS credential store): ")
            if not value:
                parser.error("the secret cannot be empty")
            write_credential(args.target, value)
        else:
            delete_credential(args.target)
        print("Credential updated.")
        return 0
    args.data.mkdir(parents=True, exist_ok=True, mode=0o700)
    cities = args.data / "cities"
    cities.mkdir(exist_ok=True, mode=0o700)
    if args.command == "schedule":
        from civiccast_brief.review import weekly_task

        if args.action == "install":
            weekly_task.install(sys.executable, cities)
        elif args.action == "remove":
            weekly_task.remove()
        else:
            print(weekly_task.status())
        return 0
    from civiccast_brief.review.cli import main as review_main

    if not args.no_browser:
        threading.Thread(
            target=open_when_ready, args=(f"http://127.0.0.1:{args.port}/",), daemon=True
        ).start()
    return review_main(
        [
            "serve",
            "--db",
            str(args.data / "desk.db"),
            "--cities",
            str(cities),
            "--port",
            str(args.port),
        ]
    )


if __name__ == "__main__":
    raise SystemExit(main())
