"""Command line for the Phase 4 meeting pipeline.

    python -m civiccast_brief.meeting run <youtube_video_id> --out DIR
    python -m civiccast_brief.meeting run <clip_id> --granicus HOST --view-id N --out DIR
    python -m civiccast_brief.meeting run <meeting_id> --media-url URL --captions-url VTT --out DIR
    python -m civiccast_brief.meeting run <video_or_clip_id> --city CITY_DIR --out DIR
        [--agenda AGENDA.txt] [--documents documents.json] [--roster ROSTER.json]
        [--meeting-date "November 2, 2026"] [--ytdlp-python PATH]
        [--window-minutes 30] [--model NAME] [--reuse-draft]

With --city and no --model, the recap and the judge use the city's model picks (models.json).

Writes transcript.json, speakers.json and recap.json (plus draft.json, verify-report.json and
summary.json) under DIR. Exit 0 when every stage finished; 1 when capture or the pipeline failed;
3 when the video is a live event that has not started yet (nothing to run; try a later week);
4 when YouTube has not posted the video's captions yet (try a later week);
5 when recap coverage is incomplete and the checked draft windows can be resumed.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from civiccast_brief import models
from civiccast_brief.city import CityError, load_city
from civiccast_brief.meeting import cablecast as cablecast_mod
from civiccast_brief.meeting import capture as capture_mod
from civiccast_brief.meeting import direct as direct_mod
from civiccast_brief.meeting import granicus as granicus_mod
from civiccast_brief.meeting.pipeline import Complete, IncompleteRecapError, PipelineError, run
from civiccast_brief.meeting.recap import DEFAULT_WINDOW_S
from civiccast_brief.script import llm

#: Exit code for a scheduled live event or premiere that has not aired yet: not a failure, and
#: the weekly run records it as "not run" so a later week picks the video up again.
LIVE_NOT_STARTED_EXIT = 3
#: Exit code for a recently posted video whose captions YouTube has not made yet: not a failure,
#: and the weekly run leaves it "waiting" so a later run tries the video again.
CAPTIONS_NOT_YET_EXIT = 4
INCOMPLETE_RECAP_EXIT = 5


def _city_defaults(args: argparse.Namespace) -> None:
    """Fill the roster and the Granicus settings from --city, unless given on the command line."""
    if not args.city:
        return
    city = load_city(args.city)
    args.roster = args.roster or city.roster_path
    if city.platform == "cablecast" and not args.cablecast:
        args.cablecast = city.cablecast_host
    if city.platform == "granicus" and not args.granicus:
        args.granicus = city.granicus_host
        args.view_id = args.view_id if args.view_id is not None else city.granicus_view_id


def _roster_body(path: Path | None) -> str:
    """The body the roster is for. Only that field is read here: the pipeline checks the
    members, and an empty roster is reported there."""
    if path is None:
        return ""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    body = data.get("body") if isinstance(data, dict) else None
    return body if isinstance(body, str) else ""


def _writers(args: argparse.Namespace) -> tuple[str, Complete | None, Complete | None]:
    """The recap and judge writers. ``--model`` is an Ollama model tried first, then the rest of
    the ladder; without it a ``--city`` run takes the city's picks (models.json) for the roster's
    body, and a run without ``--city`` uses the ladder."""
    body = _roster_body(args.roster)
    if args.model:
        pick = f"ollama:{args.model}"
        return (
            args.model,
            _logged(models.ladder_complete("recap", body, pick=pick)),
            _logged(models.ladder_complete("judge", body, pick=pick)),
        )
    if not args.city:
        return (
            llm.DEFAULT_MODEL,
            _logged(models.ladder_complete("recap", body)),
            _logged(models.ladder_complete("judge", body)),
        )
    settings = models.load_settings(args.city)
    picks = f"recap={settings.pick('recap', body)} judge={settings.pick('judge', body)}"
    return (
        picks,
        _logged(models.complete_for(args.city, "recap", body)),
        _logged(models.complete_for(args.city, "judge", body)),
    )


def _logged(inner: Complete) -> Complete:
    def complete(prompt: str) -> tuple[str, object]:
        text, receipt = inner(prompt)
        print(f"model: {receipt.line() if hasattr(receipt, 'line') else receipt}", file=sys.stderr)
        return text, receipt

    return complete


def _run(args: argparse.Namespace) -> int:
    try:
        _city_defaults(args)
        model, recap_writer, judge_writer = _writers(args)
        summary = run(
            args.video_id,
            args.out,
            ytdlp_python=args.ytdlp_python,
            roster_path=args.roster,
            agenda_path=args.agenda,
            documents_path=args.documents,
            window_s=args.window_minutes * 60.0,
            model=model,
            complete=recap_writer,
            judge_complete=judge_writer,
            reuse_draft=args.reuse_draft,
            diarize=args.diarize,
            transcribe_youtube=args.transcribe_youtube,
            transcribe_uncaptioned=args.transcribe_uncaptioned,
            granicus_host=args.granicus,
            granicus_view_id=args.view_id,
            cablecast_host=args.cablecast,
            media_url=args.media_url,
            captions_url=args.captions_url,
            direct_video_url=args.video_url,
            title=args.title,
            meeting_date=args.meeting_date,
        )
    except capture_mod.LiveNotStarted as exc:
        # A scheduled stream that has not aired: nothing to report yet, so not a failure.
        print(f"not run: {exc}", file=sys.stderr)
        return LIVE_NOT_STARTED_EXIT
    except capture_mod.CaptionsNotYet as exc:
        # YouTube has not made this new video's captions yet: nothing to report, so try later.
        print(f"not run: {exc}", file=sys.stderr)
        return CAPTIONS_NOT_YET_EXIT
    except (IncompleteRecapError, models.ModelCallTimeout) as exc:
        # The next run keeps the windows that are done.
        print(f"run failed: {exc}", file=sys.stderr)
        return INCOMPLETE_RECAP_EXIT
    except models.AllModelsOut as exc:
        # A recap whose every rung timed out keeps exit 5, so a later run reuses finished windows.
        print(f"run failed: {exc}", file=sys.stderr)
        return INCOMPLETE_RECAP_EXIT if exc.all_timeout else 1
    except (
        capture_mod.CaptureError,
        granicus_mod.GranicusError,
        cablecast_mod.CablecastError,
        direct_mod.DirectError,
        CityError,
        PipelineError,
        llm.ModelError,
        models.ModelCallError,
        models.ModelSettingsError,
        OSError,
    ) as exc:
        print(f"run failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m civiccast_brief.meeting")
    commands = parser.add_subparsers(dest="command", required=True)

    run_cmd = commands.add_parser("run", help="capture, speakers and recap for one video")
    run_cmd.add_argument(
        "video_id",
        help="the YouTube video id (e.g. uHFuCfd5MVQ), with --granicus the clip id, with "
        "--cablecast the show id, or with --media-url the source's meeting id",
    )
    run_cmd.add_argument(
        "--granicus", metavar="HOST", help="Granicus host, e.g. oakland.granicus.com"
    )
    run_cmd.add_argument(
        "--view-id", type=int, help="Granicus ViewPublisher view_id that lists the clip"
    )
    run_cmd.add_argument(
        "--cablecast",
        metavar="HOST",
        help="Cablecast host, e.g. reflect-yourcity.cablecast.tv; the video id is the show id",
    )
    run_cmd.add_argument(
        "--media-url",
        help="a source's own MP4 or HLS address (CivicClerk, eScribe, Vimeo); the video id is "
        "the source's meeting id",
    )
    run_cmd.add_argument("--video-url", help="stable public watch page for direct media")
    run_cmd.add_argument(
        "--captions-url",
        help="the source's public caption file (WebVTT) for --media-url",
    )
    run_cmd.add_argument(
        "--title",
        help="the authoritative meeting title, including for a corrected upload title",
    )
    run_cmd.add_argument("--out", type=Path, required=True, help="output folder")
    run_cmd.add_argument("--agenda", type=Path, help="official agenda text file (see agenda.py)")
    run_cmd.add_argument(
        "--documents",
        type=Path,
        help="the meeting's documents.json (packet and minutes text); names a voice that "
        "introduces itself by a name printed there",
    )
    run_cmd.add_argument(
        "--city", type=Path, help="city folder from `python -m civiccast_brief setup`"
    )
    run_cmd.add_argument("--roster", type=Path, help="roster JSON (default: the --city roster)")
    run_cmd.add_argument(
        "--meeting-date",
        help="the authoritative meeting date, e.g. 'November 2, 2026'",
    )
    run_cmd.add_argument(
        "--ytdlp-python",
        help="the python.exe that runs yt-dlp (default: CivicCast Brief's private yt-dlp runtime)",
    )
    run_cmd.add_argument(
        "--window-minutes",
        type=float,
        default=DEFAULT_WINDOW_S / 60,
        help="minutes of transcript per model call",
    )
    run_cmd.add_argument(
        "--model",
        help="an Ollama model for the recap and the judge, tried first, then the rest of the "
        f"ladder (default: the --city picks in models.json, or the ladder starting at {llm.DEFAULT_MODEL})",
    )
    run_cmd.add_argument(
        "--reuse-draft",
        action="store_true",
        help="use the saved draft.json instead of calling the model again",
    )
    run_cmd.add_argument(
        "--diarize",
        action="store_true",
        help="label caption lines with voices (needs the audio and the diarize extra)",
    )
    run_cmd.add_argument(
        "--transcribe-youtube",
        action="store_true",
        help="locally transcribe a confirmed public YouTube recording if both caption paths fail",
    )
    run_cmd.add_argument(
        "--transcribe-uncaptioned",
        action="store_true",
        help="the weekly run's own: transcribe a YouTube recording that was posted a week or more "
        "ago and has no captions",
    )
    run_cmd.set_defaults(run=_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    return args.run(args)
