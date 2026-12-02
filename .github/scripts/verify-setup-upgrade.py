"""Seed and read a city through the installed Windows desk during upgrade acceptance."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

from civiccast_brief.review.auth import SESSION_COOKIE, DeskAuth
from civiccast_brief.review.store import ReviewStore

CITY = "upgrade-fixture"
CITY_NAME = "CivicCast Upgrade Fixture"
TITLE = "Preserved planning commission item"
EMAIL = "upgrade-fixture@example.com"


def seed(root: Path, password: str) -> None:
    city_root = root / "cities" / CITY
    config = city_root / "city"
    config.mkdir(parents=True)
    records = {
        "city.json": {"name": CITY_NAME, "state": "Colorado"},
        "roster.json": {"city": CITY_NAME, "body": "City Council", "members": []},
        "sources.json": {"sources": []},
        "models.json": {},
    }
    for name, data in records.items():
        (config / name).write_text(json.dumps(data) + "\n", encoding="utf-8")
    accounts = DeskAuth(root / "desk.db")
    try:
        accounts.create_owner(EMAIL, password, "127.0.0.1")
    finally:
        accounts.close()
    with ReviewStore(city_root / "desk.db") as store:
        store.add_item(
            meeting_id="civiccast-upgrade-fixture",
            title=TITLE,
            meeting_date="2026-11-26",
            body="Planning Commission",
            recap="This captured review draft belongs to the old installation.",
            script="[S1] The commission met.\n",
        )


def request(base: str, path: str, token: str) -> str:
    req = Request(base + path, headers={"Cookie": f"{SESSION_COOKIE}={token}"})
    with urlopen(req, timeout=3) as response:
        if response.geturl() != base + path:
            raise ValueError(f"Unexpected redirect reading {path}")
        return response.read().decode()


def probe(root: Path, password: str) -> None:
    accounts = DeskAuth(root / "desk.db")
    try:
        token = accounts.sign_in(EMAIL, password, "127.0.0.1")
    finally:
        accounts.close()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-m",
            "civiccast_brief.review",
            "serve",
            "--db",
            str(root / "desk.db"),
            "--cities",
            str(root / "cities"),
            "--port",
            str(port),
        ],
        stdin=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        deadline = time.monotonic() + 40
        while True:
            if proc.poll() is not None:
                raise RuntimeError(f"Installed desk stopped with code {proc.returncode}")
            try:
                home = request(base, "/", token)
                break
            except URLError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.5)
        if CITY_NAME not in home:
            raise RuntimeError("Saved city is missing from the installed desk")
        if TITLE not in request(base, f"/c/{CITY}/", token):
            raise RuntimeError("Saved review item is missing from the installed city")
        print("The saved account, city configuration and review item work in the installed desk")
    finally:
        if proc.poll() is None:
            subprocess.run(
                ["taskkill.exe", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
            proc.wait(timeout=15)


if __name__ == "__main__":
    mode, path = sys.argv[1:]
    password = os.environ["CIVICCAST_UPGRADE_FIXTURE_PASSWORD"]
    {"seed": seed, "probe": probe}[mode](Path(path), password)
