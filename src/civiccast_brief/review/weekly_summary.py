"""Read the most recent completed weekly job for one city's desk."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from civiccast_brief.review.store import REVIEW_ONLY_STAGE_NOTE, ReviewStore
from civiccast_brief.station.runner import MAX_LOG_CHARS, Run, Station

_MEETING = re.compile(
    r"^(\d{4}-\d\d-\d\d .+?): "
    r"(done in an earlier run|(?:not run: |not started: |failed: |waiting for |"
    r"YouTube has not posted).+)$"
)
_STAGED = re.compile(r"^(?:staged|rechecked) (?:article )?item (\d+)(?: \(\w+\))?$")
_EPISODE_HELD = re.compile(r"^error: episode (\d+) \(.+\) needs script repair:$")
_LEGACY_FILE = re.compile(r"^\d{4}-\d\d-\d\d_\d{4}\.log$")
_LEGACY_LINE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d) (.*)$")
#: What a meeting's line says when only its podcast failed (weekly/run.py).
_PODCAST_FAILURE = (
    r"(?:script write failed \(no script was written\)|script repair failed|episode stage failed"
    r"|the script could not be checked against the meeting record; it is tried again next run"
    r"|the recap has no facts from the meeting; no podcast yet, recap retried next run)"
)
_ONLY_PODCAST_FAILED = re.compile(rf"failed: {_PODCAST_FAILURE}(?:; {_PODCAST_FAILURE})*")
#: A meeting the weekly run will not try again, and the last thing that went wrong with it.
_GAVE_UP = re.compile(
    r"^GAVE UP: (.+?): (not done after .+?(?: Last problem: (.+?)\.(?: Video: .+)?)?)$"
)
#: The ``site:`` lines that are no failure (weekly/run.py, station/deploy.py).
_SITE_FINE = (
    "site: not built: no episode is published yet",
    "site: not built yet",
    "site: waiting for the desk",
)
_AWAITING = ("no video", "lists its video", "has not started yet", "captions")


@dataclass(frozen=True)
class Entry:
    label: str
    detail: str = ""
    href: str = ""


@dataclass(frozen=True)
class Summary:
    started_at: datetime
    run_id: int | None
    published: list[Entry]
    waiting: list[Entry]
    held: list[Entry]
    failed: list[Entry]
    earlier: list[str]
    delivery: str


def _legacy_run(db: Path, newer_than: datetime | None) -> Run | None:
    """The older per-city PowerShell tasks keep their results beside the city's desk db."""
    folder = db.parent / "live" / "logs"
    try:
        logs = sorted(folder.glob("*.log"), reverse=True)
    except OSError:
        return None
    for log in logs:
        if not _LEGACY_FILE.fullmatch(log.name):
            continue
        try:
            started = datetime.strptime(log.stem, "%Y-%m-%d_%H%M").astimezone()
            if newer_than is not None and started < newer_than.replace(second=0, microsecond=0):
                break
            with log.open("rb") as stream:
                # The child logs may be large. Match the desk's existing retained log size.
                stream.seek(max(0, log.stat().st_size - MAX_LOG_CHARS), 0)
                output = stream.read(MAX_LOG_CHARS).decode("utf-8", errors="replace")
        except (OSError, ValueError):
            continue
        finished = None
        weekly_code = 0
        deploy_code = 0
        for line in output.splitlines():
            if not (match := _LEGACY_LINE.fullmatch(line.lstrip("\ufeff"))):
                continue
            when, message = match.groups()
            try:
                stamp = datetime.fromisoformat(when).astimezone()
            except ValueError:
                continue
            if message == "weekly run started":
                started = stamp
            elif code := re.fullmatch(r"weekly run exit code (-?\d+)", message):
                weekly_code = int(code[1])
            elif code := re.fullmatch(r"deploy exit code (-?\d+)", message):
                deploy_code = int(code[1])
                finished = stamp
            elif message.startswith("upload failed for "):
                deploy_code = 1
                finished = stamp
            elif message.startswith("site not built in this run;"):
                finished = stamp
        if finished is not None and (newer_than is None or started > newer_than):
            code = weekly_code or deploy_code
            return Run(0, "schedule", started, finished, "failed" if code else "ok", code, output)
    return None


def _item_results(
    store: ReviewStore, run: Run, ids: set[int], roundups: bool, audio: bool
) -> tuple[list[Entry], list[Entry]]:
    published: list[Entry] = []
    held: list[Entry] = []
    assert run.finished_at is not None
    for item_id in sorted(ids):
        item = store.get_item(item_id)
        if item is None:
            continue
        events = [
            event
            for event in store.history(item_id)
            if run.started_at <= datetime.fromisoformat(event.at).astimezone() <= run.finished_at
        ]
        name = (
            "Weekly roundup" if item.meeting_id.startswith("roundup ") else item.body or item.title
        )
        label = f"{item.meeting_date} {name} ({item.kind})"
        link = f"/items/{item.id}"
        if any(
            event.action == "published" and event.note.startswith("auto-publish")
            for event in events
        ):
            current = "" if item.status == "published" else f"Now {item.status} on the desk."
            published.append(Entry(label, current, link))
        elif (
            item.meeting_id.startswith("roundup ")
            and not roundups
            or item.kind == "episode"
            and not audio
        ):
            continue
        elif item.status in ("review", "held") and any(
            event.action in ("staged", "rechecked")
            and not event.note.startswith(REVIEW_ONLY_STAGE_NOTE)
            for event in events
        ):
            detail = (
                "Check failed. Open the item to see why."
                if item.checks_passed is False
                else "Review on the desk."
            )
            held.append(Entry(label, detail, link))
    return published, held


def latest(
    store: ReviewStore, station: Station | None, *, roundups: bool = True, audio: bool = True
) -> Summary | None:
    """Summarize one actual week. Test and publish-only jobs do not replace it. With ``roundups``
    off, a roundup left from before that failed or is held is not reported; with ``audio`` off,
    nor is a podcast."""
    station_run = station.last_weekly_run() if station is not None else None
    run = _legacy_run(store.path, station_run.started_at if station_run else None) or station_run
    if run is None:
        return None

    waiting: list[Entry] = []
    failed: list[Entry] = []
    earlier: list[str] = []
    ids: set[int] = set()
    delivery = ""
    built = False
    left_over = False
    run_href = f"/runs/{run.id}" if run.id else ""
    for line in run.log.splitlines():
        if match := _STAGED.fullmatch(line) or _EPISODE_HELD.fullmatch(line):
            ids.add(int(match[1]))
        elif meeting := _MEETING.fullmatch(line):
            title, result = meeting.groups()
            if result == "done in an earlier run":
                earlier.append(title)
            elif not audio and _ONLY_PODCAST_FAILED.fullmatch(result):
                left_over = True
            elif result.startswith("failed: "):
                failed.append(Entry(title, result.removeprefix("failed: "), run_href))
            elif result.startswith(("not run: ", "waiting for ", "YouTube has not posted")):
                reason = result.removeprefix("not run: ")
                if any(marker in reason for marker in _AWAITING):
                    waiting.append(Entry(title, reason))
                elif not reason.startswith(("another video", "the meeting was cancelled")):
                    failed.append(Entry(title, reason, run_href))
            elif result.startswith("not started: "):
                failed.append(Entry(title, result.removeprefix("not started: "), run_href))
        elif gave_up := _GAVE_UP.fullmatch(line):
            if not audio and _ONLY_PODCAST_FAILED.fullmatch(f"failed: {gave_up[3]}"):
                left_over = True
            else:
                failed.append(Entry(gave_up[1], f"Given up: {gave_up[2]}", run_href))
        elif line.startswith("roundup: failed: ") and not roundups:
            left_over = True
        elif line.startswith(("roundup: failed: ", "source problem: ")):
            name, _, reason = line.partition(": ")
            failed.append(Entry(name.capitalize(), reason.removeprefix("failed: "), run_href))
        elif line.startswith("site: built into "):
            built = True
        elif line.startswith("site: deployed to Pages project ") or re.search(
            r" deploy exit code 0\s*$", line
        ):
            delivery = "Website deployment reported successful."
        elif line.startswith("site: ") and " file(s) copied" in line:
            delivery = "Website files copied to the configured folder."
        elif line.startswith("site: ") and not line.startswith(_SITE_FINE):
            reason = line.removeprefix("site: ").removeprefix("failed: ")
            failed.append(Entry("Website", reason, run_href))
        elif re.search(r" deploy exit code -?[1-9]\d*$| upload failed for ", line):
            delivery = "Website delivery failed."
            failed.append(Entry("Website delivery", "Check the deployment output.", run_href))
        elif ": waiting for its audio from the PC worker" in line:
            label, _, detail = line.partition(": ")
            waiting.append(Entry(label, detail))
        elif "> " in line and " -m civiccast_brief.station deploy " in line:
            # If this command is followed by a failure, the deployment did not finish.
            delivery = "Website delivery did not report success."

    published, held = _item_results(store, run, ids, roundups, audio)
    if not failed and run.status in (("interrupted",) if left_over else ("failed", "interrupted")):
        failed.append(Entry("Weekly job", f"The run {run.status}. Check its output.", run_href))
    if built and not delivery:
        delivery = "Website built. Delivery is unconfirmed."
    return Summary(
        run.started_at, run.id or None, published, waiting, held, failed, earlier, delivery
    )
