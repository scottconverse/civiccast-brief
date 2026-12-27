"""Command line for the weekly run.

    python -m civiccast_brief.weekly run --city cities/longmont --work runs/weekly --db desk.db

finds the last 7 days of meetings in the city's ``sources.json`` and runs each one (see
:mod:`civiccast_brief.weekly.run`). Add the site settings to export, voice and build the site::

    --episodes site-in --media media --site-out site
    --base-url https://longmont.civiccastbrief.org --media-base-url https://media.example.org

    python -m civiccast_brief.weekly publish --city ... --work ... --db ... <the site settings>

does only the site steps, for what is published on the desk now; no meeting is looked for.

Exit 0 when every runnable meeting and the site steps finished; 1 when any failed. A meeting
that cannot be run (no video, cancelled, no body) is listed with the reason and is not a failure.
A source that stops the reader with a challenge page is a warning until its third week in a row.
Rerun the same command to try the failed steps again.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from civiccast_brief.city import CityError, load_city
from civiccast_brief.citybuild.browser import BLOCKED
from civiccast_brief.claude_lock import TURNS_ENV
from civiccast_brief.sources import MeetingCorrection, SourceError, load_sources
from civiccast_brief.speech.windows_process import parent_alive, task_parent_pid
from civiccast_brief.weekly.documents import Fetcher, read_documents
from civiccast_brief.weekly.find import (
    Agenda,
    Found,
    Listers,
    find_again,
    find_meetings,
    match_body,
)
from civiccast_brief.weekly.run import (
    ROUNDUPS_NEED_AUDIO,
    STATE_NAME,
    Report,
    Settings,
    Site,
    State,
    StateError,
    Steps,
    finish_without_podcast,
    locked_publish,
    owed_meetings,
    run_week,
)

HTML_AGENDA = 3
#: A source blocked by a challenge page fails the run from this week in a row on.
BLOCKED_WEEKS = 3


def real_listers(client: Any) -> Listers:
    """The readers for live portals, channels and archives, over one ``httpx.Client``."""
    from civiccast_brief.meeting import cablecast, granicus
    from civiccast_brief.record.adapters.primegov import PrimeGovAdapter
    from civiccast_brief.record.video.civicclerk.listing import civicclerk_lister
    from civiccast_brief.record.video.escribe.listing import escribe_lister
    from civiccast_brief.record.video.vimeo.listing import vimeo_lister
    from civiccast_brief.record.video.youtube.channel import channel_lister

    adapters: dict[str, PrimeGovAdapter] = {}

    def adapter(url: str) -> PrimeGovAdapter:
        if url not in adapters:
            adapters[url] = PrimeGovAdapter(url, client)
        return adapters[url]

    def primegov(url: str, first: date, last: date) -> list[Any]:
        return adapter(url).list_meetings(first, last)

    def primegov_agenda(url: str, meeting: Any) -> Agenda | None:
        for document in meeting.documents:
            if document.compile_output_type == HTML_AGENDA:
                portal = adapter(url)
                content = portal.get_html_agenda(document)
                items = portal.parse_html_agenda(content.content)
                lines = tuple(f"{item.number} {item.title}" for item in items)
                return Agenda(content.citation_url, lines) if lines else None
        return None

    def granicus_agenda(host: str, view_id: int, clip_id: int) -> Agenda | None:
        url, items = granicus.fetch_agenda(host, view_id, clip_id)
        return Agenda(url, tuple(items)) if items else None

    fetchers: dict[str, Fetcher] = {}

    def primegov_documents(url: str, meeting: Any, body: str) -> tuple[dict[str, Any], list[str]]:
        if url not in fetchers:
            fetchers[url] = Fetcher(adapter(url))
        return read_documents(fetchers[url], meeting, body)

    from civiccast_brief.citybuild import platforms
    from civiccast_brief.citybuild.fetch import Fetcher as PageFetcher
    from civiccast_brief.weekly import listed

    pages = PageFetcher(client)

    def documents(source: Any, first: date, last: date) -> list[Any]:
        return listed.list_docs(source, first, last, pages, listers.city, problems=listers.partial)

    def read_listed(docs: Any) -> tuple[dict[str, Any], list[str]]:
        return listed.read_all(docs, pages)

    def correction_documents(
        correction: MeetingCorrection, body: str
    ) -> tuple[dict[str, Any], list[str]]:
        meeting = next(
            (
                row
                for row in platforms.civicweb_meetings(correction.tenant, pages, correction.day)
                if int(row["Id"]) == correction.meeting_id
                and row["day"] == correction.day
                and match_body(platforms.civicweb_body(row["Name"]), (body,), listers.city) == body
            ),
            None,
        )
        if meeting is None:
            raise ValueError(
                f"CivicWeb meeting {correction.meeting_id} does not match {body} on {correction.day}"
            )
        docs = platforms.civicweb_docs(correction.tenant, meeting, pages, public_only=True)
        return read_listed([listed.Doc(d.body, d.day, d.title, d.url, d.what) for d in docs])

    def civicclerk(tenant: str, first: date, last: date) -> list[Any]:
        return civicclerk_lister(client, tenant).list_videos(first, last)

    def escribe(tenant: str, first: date, last: date) -> list[Any]:
        return escribe_lister(client, tenant).list_videos(first, last)

    def vimeo(account: str, first: date, last: date) -> list[Any]:
        return vimeo_lister(client, account).list_videos(first, last)

    def granicus_clips(host: str, view_id: int) -> list[Any]:
        try:
            return granicus.list_clips(host, view_id)
        except granicus.NoMeetingList as exc:
            listers.partial.append(str(exc))
            return []

    channel = channel_lister(client)
    listers = Listers(
        primegov=primegov,
        primegov_agenda=primegov_agenda,
        primegov_documents=primegov_documents,
        youtube=channel.list_videos,
        granicus=granicus_clips,
        granicus_agenda=granicus_agenda,
        cablecast=cablecast.list_shows,
        civicclerk=civicclerk,
        escribe=escribe,
        vimeo=vimeo,
        documents=documents,
        read_documents=read_listed,
        correction_documents=correction_documents,
    )
    return listers


def _site(args: argparse.Namespace, slug: str) -> Site | None:
    values = [args.episodes, args.media, args.site_out, args.base_url, args.media_base_url]
    if not any(values):
        return None
    if not all(values):
        raise ValueError(
            "the site steps need all of --episodes, --media, --site-out, --base-url "
            "and --media-base-url"
        )
    return Site(
        episodes=args.episodes,
        media=args.media,
        out=args.site_out,
        base_url=args.base_url,
        media_base_url=args.media_base_url,
        slug=slug,
        audio_engine=args.audio_engine or "",
        audio_fallback_engine=args.audio_fallback_engine or "",
        voices=args.voices,
    )


def _run(args: argparse.Namespace, listers: Listers | None = None) -> int:
    if args.roundups and not args.audio:
        print(f"error: {ROUNDUPS_NEED_AUDIO}", file=sys.stderr)
        return 1
    # This is the batch weekly run: its Claude calls take turns. Child processes inherit it.
    os.environ[TURNS_ENV] = "1"
    try:
        city = load_city(args.city)
        sources = load_sources(args.city)
        site = _site(args, city.slug)
    except (CityError, SourceError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not sources:
        print(f"error: {args.city} has no sources.json; add the city's sources", file=sys.stderr)
        return 1
    last = args.last or date.today()
    first = args.first or last - timedelta(days=args.days - 1)
    if args.worker and args.diarize:
        print(
            "error: --diarize needs the meeting's audio, which only the PC can download; "
            "leave it off with --worker",
            file=sys.stderr,
        )
        return 1
    if args.worker and args.transcribe_youtube:
        print("error: --transcribe-youtube needs local audio without --worker", file=sys.stderr)
        return 1
    settings = Settings(
        city=args.city,
        work=args.work,
        db=args.db,
        diarize=args.diarize,
        site=site,
        worker=args.worker,
        review_only=args.review_only,
        transcribe_youtube=args.transcribe_youtube,
        redo=tuple(args.redo or ()),
        document_briefs=args.document_briefs,
        roundups=args.roundups,
        audio=args.audio,
    )
    if listers is not None:
        return _week(
            city.name,
            sources,
            first,
            last,
            listers,
            settings,
            args.limit,
            args.time_budget_hours * 3600 if args.time_budget_hours else None,
        )
    import httpx

    # One client for the whole run: the documents step fetches packets inside run_week.
    with httpx.Client(timeout=60, follow_redirects=True) as client:
        listers = real_listers(client)
        listers.city = city.name  # a title may leave the city's name off a body's name
        return _week(
            city.name,
            sources,
            first,
            last,
            listers,
            settings,
            args.limit,
            args.time_budget_hours * 3600 if args.time_budget_hours else None,
        )


def publish_settings(args: argparse.Namespace) -> Settings:
    """The settings for the site steps alone; the error says what is missing or wrong."""
    site = _site(args, load_city(args.city).slug)
    if site is None:
        raise ValueError("publish needs the site settings (--episodes ... --media-base-url)")
    return Settings(city=args.city, work=args.work, db=args.db, site=site, worker=args.worker)


def _publish(args: argparse.Namespace) -> int:
    try:
        settings = publish_settings(args)
    except (CityError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    report = Report()
    try:
        locked_publish(report, Steps(), settings)
    except StateError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for line in report.lines:
        print(line)
    return 1 if report.failed else 0


def _today() -> date:
    return date.today()


def _iso_week(day: date) -> str:
    year, number, _ = day.isocalendar()
    return f"{year}-W{number:02}"


def _blocked_count(saved: object) -> dict[str, Any] | None:
    """A source's saved count, or None for a damaged one."""
    if not isinstance(saved, dict):
        return None
    weeks, week = saved.get("weeks"), saved.get("week")
    return {"weeks": weeks, "week": week} if type(weeks) is int and isinstance(week, str) else None


def _blocked_warnings(work: Path, sources: Any, problems: list[str]) -> dict[str, str]:
    """The problems that are still a warning, each with its line: the source answered with a
    challenge page, in fewer than :data:`BLOCKED_WEEKS` weeks in a row.

    The count is kept in ``weekly-state.json``. More runs in one week count once. A source that
    answers loses its count, and a week it was not blocked in starts the count again."""
    state = State(work / STATE_NAME)
    saved = state.data.get("blocked_sources", {})
    before = saved if isinstance(saved, dict) else {}
    week, last_week = _iso_week(_today()), _iso_week(_today() - timedelta(days=7))
    counts: dict[str, Any] = {}
    warnings: dict[str, str] = {}
    for source in sources:
        failed = [problem for problem in problems if problem.startswith(f"{source.id}: ")]
        blocked = [problem for problem in failed if BLOCKED in problem]
        count = _blocked_count(before.get(source.id))
        if blocked and (count is None or count["week"] != week):
            earlier = count["weeks"] if count and count["week"] == last_week else 0
            count = {"weeks": earlier + 1, "week": week}
        if failed and count:
            counts[source.id] = count
        if blocked and count["weeks"] < BLOCKED_WEEKS:
            weeks = f"{count['weeks']} week" + ("" if count["weeks"] == 1 else "s")
            note = f"(blocked {weeks} in a row; the run fails from week {BLOCKED_WEEKS})"
            warnings |= {problem: f"{problem} {note}" for problem in blocked}
    if counts != saved:
        state.data["blocked_sources"] = counts
        work.mkdir(parents=True, exist_ok=True)
        state.save()
    return warnings


def _week(
    name: str,
    sources: Any,
    first: date,
    last: date,
    listers: Listers,
    settings: Settings,
    limit: int | None = None,
    time_budget_s: float | None = None,
) -> int:
    try:
        state = State(settings.work / STATE_NAME)
    except StateError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    meetings, problems = find_meetings(sources, first, last, listers)
    late: list[Found] = []
    owed: dict[str, dict[str, Any]] = {}
    if limit is None and not settings.redo and not settings.transcribe_youtube:
        finish_without_podcast(state, settings, meetings)
        listed = {meeting.key for meeting in meetings}
        owed = {k: entry for k, entry in owed_meetings(state, last).items() if k not in listed}
        again, more = find_again(sources, owed, last, listers, state.data["meetings"])
        late = [meeting for meeting in again if meeting.key not in listed]
        problems += [problem for problem in more if problem not in problems]
    print(f"{name}: {len(meetings)} meeting(s) from {first} to {last}")
    if unfinished := sum(meeting.key in owed for meeting in late):
        print(f"{name}: {unfinished} unfinished meeting(s) from before {first} to try again")
    try:
        warnings = _blocked_warnings(settings.work, sources, problems)
    except StateError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    problems = [problem for problem in problems if problem not in warnings]
    for problem in problems:
        print(f"source problem: {problem}", file=sys.stderr)
    for problem in dict.fromkeys([*warnings.values(), *listers.partial]):
        print(f"partial source problem: {problem}", file=sys.stderr)
    if settings.transcribe_youtube:
        video_key = f"youtube:{settings.transcribe_youtube}"
        meetings = [
            meeting for meeting in meetings if meeting.key == video_key and not meeting.reason
        ]
        if not meetings:
            print(f"error: no runnable {video_key} in this city and date range", file=sys.stderr)
            return 1
        # This is a repair of one meeting, so leave the week's roundup alone.
        limit = 1
    parent_pid = task_parent_pid()
    try:
        report = run_week(
            settings,
            meetings,
            last,
            limit=limit,
            time_budget_s=time_budget_s,
            parent_check=lambda: parent_alive(parent_pid),
            late=late,
        )
    except StateError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for line in report.lines:
        print(line)
    return 1 if report.failed or problems else 0


def _budget_hours(text: str) -> float:
    """A number of hours, 0 or more, for --time-budget-hours. 0 means no budget."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number") from None
    if value < 0:
        raise argparse.ArgumentTypeError("--time-budget-hours cannot be negative")
    return value


def _positive(text: str) -> int:
    """A whole number of at least 1, for --limit."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number") from None
    if value < 1:
        raise argparse.ArgumentTypeError("--limit must be at least 1")
    return value


def _youtube_id(text: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", text):
        raise argparse.ArgumentTypeError("expected an 11-character YouTube video id")
    return text


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m civiccast_brief.weekly")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="find this week's meetings and run each one")
    run.add_argument("--city", type=Path, required=True, help="city folder (sources.json ...)")
    run.add_argument("--work", type=Path, required=True, help="work folder (kept between runs)")
    run.add_argument("--db", type=Path, required=True, help="editor desk database")
    run.add_argument("--days", type=int, default=7, help="how many days back (default 7)")
    run.add_argument("--first", type=date.fromisoformat, help="first day, YYYY-MM-DD")
    run.add_argument("--last", type=date.fromisoformat, help="last day (default: today)")
    run.add_argument("--diarize", action="store_true", help="label caption lines with voices")
    run.add_argument(
        "--transcribe-youtube",
        type=_youtube_id,
        metavar="VIDEO_ID",
        help="run only this YouTube meeting and locally transcribe if both caption paths fail",
    )
    run.add_argument(
        "--redo",
        type=_youtube_id,
        action="append",
        default=[],
        metavar="VIDEO_ID",
        help="run this meeting again even if it is done, replacing its desk items' content "
        "(repeatable)",
    )
    run.add_argument(
        "--time-budget-hours",
        type=_budget_hours,
        default=6.0,
        metavar="HOURS",
        help="start no meeting after this long; 0 means no budget (default 6)",
    )
    run.add_argument(
        "--limit",
        type=_positive,
        default=None,
        metavar="N",
        help="run only the N newest meetings that would be run; skip the roundup",
    )
    run.add_argument(
        "--review-only",
        action="store_true",
        help="stage every item for review; publish nothing",
    )
    run.add_argument(
        "--document-briefs",
        action="store_true",
        help="write a short brief from the documents of a meeting that has no video",
    )
    run.add_argument(
        "--roundups",
        action="store_true",
        help="also make the weekly roundup from two or more meetings (off by default; needs "
        "--audio)",
    )
    run.add_argument(
        "--audio",
        action="store_true",
        help="also make a podcast episode of each meeting (off by default)",
    )
    _site_options(run)
    publish = commands.add_parser("publish", help="build the site from what is published now")
    publish_options(publish)
    return parser


def publish_options(parser: argparse.ArgumentParser) -> None:
    """The options of the site steps alone, for ``weekly publish`` and ``station publish``."""
    parser.add_argument("--city", type=Path, required=True, help="city folder (city.json ...)")
    parser.add_argument("--work", type=Path, required=True, help="the weekly run's work folder")
    parser.add_argument("--db", type=Path, required=True, help="editor desk database")
    _site_options(parser)


def _site_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--episodes", type=Path, help="site input folder (city.json, episodes)")
    parser.add_argument("--media", type=Path, help="folder for the MP3, chapters and VTT files")
    parser.add_argument("--site-out", type=Path, help="folder the site is built into")
    parser.add_argument("--base-url", help="public address of the site")
    parser.add_argument("--media-base-url", help="where the media files will be served")
    parser.add_argument("--audio-engine", help="voice engine (default: the audio command's)")
    parser.add_argument(
        "--audio-fallback-engine",
        help="voice engine to retry with if the audio engine fails (default: none)",
    )
    parser.add_argument(
        "--voices",
        type=Path,
        help=(
            "voices.json: the engine, fallback engine and voices for the audio step "
            "(the --audio-engine and --audio-fallback-engine flags win)"
        ),
    )
    parser.add_argument(
        "--worker",
        type=Path,
        help="the PC worker's folder: a Windows PC sends the YouTube captions and the audio "
        "(for a cloud server; see station/worker.py)",
    )


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    return _publish(args) if args.command == "publish" else _run(args)


if __name__ == "__main__":
    raise SystemExit(main())
