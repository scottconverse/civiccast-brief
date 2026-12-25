"""The always-on app: the desk at ``/desk`` and the weekly job on its schedule.

    python -m civiccast_brief.station serve --config station.json [--port 8765]
    python -m civiccast_brief.station deploy cloudflare|folder ...   (see station/deploy.py)
    python -m civiccast_brief.station publish cloudflare|folder ...  (see station/live.py)
    python -m civiccast_brief.station worker --station URL           (see station/worker.py)

``station.json`` (paths are relative to its own folder; ``{python}`` is this Python)::

    {
      "db": "desk.db",
      "city": "cities/longmont",
      "schedule": {"day": "monday", "time": "06:00", "timezone": "America/Denver"},
      "job": [
        ["{python}", "-m", "civiccast_brief.weekly", "run", "--city", "cities/longmont", ...]
      ],
      "publish": [
        ["{python}", "-m", "civiccast_brief.weekly", "publish", "--city", "cities/longmont", ...],
        ["{python}", "-m", "civiccast_brief.station", "deploy", "cloudflare", ...]
      ]
    }

``publish`` is optional. Its commands run after the job, and alone (a publish run) about half
a minute after an editor publishes, edits or kills a public item on the desk.

``worker`` is optional: the folder a Windows PC fills with YouTube captions and audio for a
cloud station. Give the job and publish commands the same folder as ``--worker``. The station
then serves it at ``/worker`` and needs the worker token (station/worker.py).
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import RedirectResponse

from civiccast_brief.city import CityError
from civiccast_brief.review.store import ReviewError, ReviewStore
from civiccast_brief.review.web import BIND_HOST, DEFAULT_PORT, make_desk_app, serve
from civiccast_brief.station import deploy, live
from civiccast_brief.station import worker as pc
from civiccast_brief.station.runner import Schedule, Station, StationError
from civiccast_brief.weekly.__main__ import publish_options, publish_settings
from civiccast_brief.weekly.worker import WorkerFolder

DESK_ROOT = "/desk"


@dataclass(frozen=True)
class StationConfig:
    db: Path
    city: Path | None
    schedule: Schedule
    job: list[list[str]]
    folder: Path
    publish: list[list[str]]
    worker: Path | None = None


def load_config(path: Path) -> StationConfig:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise StationError(f"cannot read {path}: {exc.strerror or exc}") from None
    except ValueError as exc:
        raise StationError(f"{path} is not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise StationError(f"{path} must hold a JSON object")
    folder = path.resolve().parent

    def place(value: Any, name: str) -> Path:
        if not isinstance(value, str) or not value.strip():
            raise StationError(f'"{name}" must be a path')
        return (folder / value).resolve()

    when = data.get("schedule")
    if not isinstance(when, dict):
        raise StationError('"schedule" must say the day, time and timezone')
    schedule = Schedule.parse(
        str(when.get("day", "")), str(when.get("time", "")), str(when.get("timezone", ""))
    )
    job = data.get("job")
    if not isinstance(job, list) or not job or not _commands(job):
        raise StationError('"job" must be a list of commands, each a list of words')
    publish = data.get("publish", [])
    if not isinstance(publish, list) or (publish and not _commands(publish)):
        raise StationError('"publish" must be a list of commands, each a list of words')
    city = place(data["city"], "city") if data.get("city") else None
    inbox = place(data["worker"], "worker") if data.get("worker") is not None else None
    return StationConfig(
        place(data.get("db"), "db"), city, schedule, job, folder, publish, worker=inbox
    )


def _commands(steps: list[Any]) -> bool:
    return all(isinstance(s, list) and s and all(isinstance(p, str) for p in s) for s in steps)


def make_station_app(
    store: ReviewStore,
    station: Station,
    city_dir: Path | None = None,
    *,
    worker: WorkerFolder | None = None,
    worker_token: str = "",
) -> FastAPI:
    """The desk mounted at /desk with the Runs page, and the scheduler running while it is up.

    With ``worker`` the PC worker's API is at /worker (station/worker.py). The desk checks the
    Host header itself. /worker does not: it needs the worker token, which no browser holds, and
    a PC reaches it by the station's public name."""
    desk = make_desk_app(store, city_dir=city_dir, root=DESK_ROOT, station=station)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        station.start()
        try:
            yield
        finally:
            station.stop()

    app = FastAPI(
        title="CivicCast Brief", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan
    )
    app.state.desk = desk.state.desk
    app.state.station = station

    @app.get("/", include_in_schema=False)
    def home() -> RedirectResponse:
        return RedirectResponse(DESK_ROOT + "/", status_code=303)

    if worker is not None:
        app.mount("/worker", pc.make_worker_app(worker, station, worker_token))
    app.mount(DESK_ROOT, desk)
    return app


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m civiccast_brief.station")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("serve", help="run the desk and the weekly job's schedule")
    run.add_argument("--config", type=Path, required=True, help="station.json")
    run.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"(default {DEFAULT_PORT})")
    put = commands.add_parser("deploy", help="put the built site and its media online")
    where = put.add_subparsers(dest="target", required=True)
    cloud = where.add_parser("cloudflare", help="media to R2, the site to Pages")
    folder = where.add_parser("folder", help="copy into folders a web server serves")
    for sub in (cloud, folder):
        sub.add_argument("--site", type=Path, required=True, help="the built site folder")
        sub.add_argument("--media", type=Path, required=True, help="the media folder")
    _cloudflare_options(cloud)
    cloud.add_argument("--media-url", required=True, help="the public address of that prefix")
    _folder_options(folder)
    out = commands.add_parser("publish", help="build the site from the desk and put it online")
    where = out.add_subparsers(dest="target", required=True)
    cloud = where.add_parser("cloudflare", help="media to R2, the site to Pages")
    folder = where.add_parser("folder", help="copy into folders a web server serves")
    publish_options(cloud)
    _cloudflare_options(cloud)
    cloud.add_argument(
        "--live-script",
        type=Path,
        help="the live city's weekly script; without an enabled scheduled task here that runs it,"
        " nothing is published",
    )
    publish_options(folder)
    _folder_options(folder)
    work = commands.add_parser(
        "worker", help="on a Windows PC: fetch captions and make audio for a cloud station"
    )
    work.add_argument("--station", required=True, help="the station's address (https://...)")
    work.add_argument(
        "--work",
        type=Path,
        default=Path.home() / ".civiccast-brief" / "worker",
        help="where the PC keeps its files (default ~/.civiccast-brief/worker)",
    )
    work.add_argument(
        "--every", type=int, default=pc.DEFAULT_EVERY, help="seconds between checks (default 300)"
    )
    work.add_argument("--once", action="store_true", help="check once, do the jobs, then stop")
    return parser


def _cloudflare_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--project", required=True, help="the Pages project")
    parser.add_argument("--bucket", required=True, help="the R2 bucket")
    parser.add_argument("--prefix", default="", help="the key prefix in the bucket (longmont/)")
    parser.add_argument("--account", help="the Cloudflare account id")


def _folder_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--out", type=Path, required=True, help="the web root")
    parser.add_argument("--media-out", type=Path, required=True, help="the media folder")


def _say(line: str) -> None:
    print(line, flush=True)


def _deploy(args: argparse.Namespace) -> int:
    try:
        if args.target == "cloudflare":
            target = deploy.Cloudflare(
                args.project, args.bucket, args.prefix, args.media_url, args.account
            )
            deploy.deploy_cloudflare(args.site, args.media, target, _say)
        else:
            deploy.deploy_folder(args.site, args.media, args.out, args.media_out, _say)
    except (deploy.DeployError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def _publish(args: argparse.Namespace) -> int:
    try:
        settings = publish_settings(args)
        if args.target == "cloudflare":
            target: deploy.Cloudflare | live.Folder = deploy.Cloudflare(
                args.project, args.bucket, args.prefix, args.media_base_url, args.account
            )
        else:
            target = live.Folder(args.out, args.media_out)
    except (CityError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    script = getattr(args, "live_script", None)
    return live.put_live(settings, target, _say, live_script=script)


def _worker(args: argparse.Namespace) -> int:
    if not args.station.startswith(("https://", "http://127.0.0.1", "http://localhost")):
        print("error: --station must be an https:// address", file=sys.stderr)
        return 1
    token = pc.worker_token()
    if not token:
        print(
            f"error: set {pc.TOKEN_ENV} or the Windows credential {pc.TOKEN_CREDENTIAL} "
            "to the station's worker token",
            file=sys.stderr,
        )
        return 1
    _say(f"CivicCast Brief worker for {args.station} (Ctrl+C to stop)")
    return pc.run_worker(args.station, token, args.work, _say, every=args.every, once=args.once)


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    if args.command == "deploy":
        return _deploy(args)
    if args.command == "publish":
        return _publish(args)
    if args.command == "worker":
        return _worker(args)
    try:
        config = load_config(args.config)
        if config.city is not None and not config.city.is_dir():
            raise StationError(f"the city folder {config.city} does not exist")
        with ReviewStore(config.db) as store:
            station = Station(
                config.db, config.job, config.schedule, cwd=config.folder, publish=config.publish
            )
            inbox = token = None
            if config.worker is not None:
                token = pc.worker_token()
                if not token:
                    raise StationError(
                        f'"worker" needs the worker token: set {pc.TOKEN_ENV} or the Windows '
                        f"credential {pc.TOKEN_CREDENTIAL}"
                    )
                inbox = WorkerFolder(config.worker)
            app = make_station_app(
                store, station, config.city, worker=inbox, worker_token=token or ""
            )
            print(
                f"CivicCast Brief: http://{BIND_HOST}:{args.port}{DESK_ROOT}/  "
                f"(weekly job: {config.schedule.describe()}; Ctrl+C to stop)",
                flush=True,
            )
            serve(app, args.port)
    except (StationError, ReviewError, OSError, sqlite3.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0
