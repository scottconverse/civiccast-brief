"""The weekly run: every new meeting becomes a recap and a story, and an episode when asked for.

For each meeting :mod:`find` turned up, in date order:

0. the body's roster, filled from the meeting's own records (:mod:`rosterfill`): the roll call
   in the minutes and any member list on the agenda, by plain parsing, kept with their source;
1. ``agenda.txt`` from the portal's HTML agenda, when there is one;
2. ``meeting run`` (captions, speakers, recap) with the body's roster;
3. ``documents.json`` from the portal: the meeting's packet and its minutes (published, or the
   draft in a later packet); a document that is not there is a line in the report;
4. ``article skill`` (Scott's report-local-news skill run as an agent in its own folder) and
   ``article stage``, with ``documents.json`` when there is one;
5. ``script write`` from the published story; when the check fails, once more with the report, then
   ``script repair``;
6. the episode goes on the editor desk, published at once when its checks passed.

Steps 5 and 6 are the podcast. They run only with ``Settings.audio`` (``--audio``, off by
default); without it a meeting is done when its story is. A story that is not published gets no
podcast, and the meeting is done.

With ``Settings.roundups`` (``--roundups``, off by default, and only with ``--audio``) and two or
more meetings done in the window, a roundup follows: ``script roundup``, a script, a written title, and its story built from
the new meeting stories (``article from-stories``).

Then, when the site settings are given: ``review export``; for each published episode not built
yet, ``audio``, ``episode assemble`` (with the published story of the same meeting), the media
files copied under their episode names; each published story is written as a stand-alone
story file (so it is on the site with or without an episode); and ``site build``.

With ``Settings.worker`` (``--worker DIR``) a Windows PC does two of these steps for a cloud
server (see :mod:`civiccast_brief.weekly.worker`): a YouTube meeting waits until the PC sent its
captions, and a published episode waits until the PC sent its audio. Waiting is not a failure;
the PC's upload starts the next run or publish.

``weekly-state.json`` in the work folder records each meeting's steps, so a rerun picks up where
the last one stopped: a finished meeting is not run again, a failed one is tried again.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import traceback
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlparse

import httpx

from civiccast_brief.audio.errors import ToolError
from civiccast_brief.audio.ffmpeg import probe_duration
from civiccast_brief.episode.build import (
    fit_episode_id,
    meeting_slug,
    meeting_suffix,
    meeting_video,
)
from civiccast_brief.file_lock import held
from civiccast_brief.meeting.capture import CAPTIONS_NOT_YET_REASON, LIVE_NOT_STARTED_REASON
from civiccast_brief.meeting.cli import (
    CAPTIONS_NOT_YET_EXIT,
    INCOMPLETE_RECAP_EXIT,
    LIVE_NOT_STARTED_EXIT,
)
from civiccast_brief.meeting.direct import short_recordings
from civiccast_brief.meeting.roster import MEETING_ROSTER_FILE
from civiccast_brief.record.video.youtube.listing import VideoError
from civiccast_brief.review import voices
from civiccast_brief.review.export import EXPORT_INTEGRITY_EXIT, MANIFEST_NAME
from civiccast_brief.review.store import (
    DID_NOT_RUN,
    DeskItem,
    ReviewStore,
    first_failure,
    is_untouched_automatic_stage,
    published_by_person,
)
from civiccast_brief.script.cli import UNCHECKED_EXIT
from civiccast_brief.script.spoken import MEETINGS_NAME
from civiccast_brief.script.writer import (
    ROUNDUP_ID,
    ScriptFormatError,
    load_script,
    parse_txt,
    render_txt,
    save_script,
)
from civiccast_brief.site.build import is_site_output
from civiccast_brief.site.model import (
    CITY_FILE,
    EPISODES_KEY,
    ROSTER_FILE,
    SLUG_MAX_LENGTH,
    STORIES_DIR,
    usable_episode,
)
from civiccast_brief.weekly import rosterfill
from civiccast_brief.weekly.choose import choose_runs
from civiccast_brief.weekly.docbrief import (
    BriefSkipped,
    DocumentsUnreadable,
    brief_label,
    brief_problem,
    write_inputs,
)
from civiccast_brief.weekly.documents import DOCUMENTS_NAME, write_documents
from civiccast_brief.weekly.find import (
    ANOTHER_VIDEO,
    NO_MEDIA,
    NO_MEETING_DAY,
    NO_VIDEO,
    Found,
    youtube_link,
)
from civiccast_brief.weekly.listed import not_fetched
from civiccast_brief.weekly.on_site import deployed
from civiccast_brief.weekly.on_site import key as on_site_key
from civiccast_brief.weekly.worker import AUDIO, CAPTIONS, WorkerFolder, audio_key

Main = Callable[[Sequence[str]], int]
STATE_NAME = "weekly-state.json"
#: Redo runs live one level down, so nothing that lists the run folders takes one for the run.
REDO_DIR = "redo"
#: The parts of the state the site steps write; the rest belongs to the run of the meetings.
PUBLISH_KEYS = (
    "built",
    "built_from",
    "lost_episodes",
    "withdrawing",
    "withdrawal_built",
    "names",
    "pages",
    "story_missing",
    "story_from",
    "stories_from",
    "media_off",
    "not_built",
    "handed_over",
    "handed_items",
    "on_site",
)
#: In the state: whether the last whole run made roundups. Without it they are off.
ROUNDUPS_KEY = "roundups_on"
#: In the state: whether the last whole run made podcasts. Without it they are off.
AUDIO_KEY = "audio_on"
ROUNDUPS_NEED_AUDIO = "--roundups needs --audio: a roundup's page is its podcast episode's page"
ROUNDUP_RETRY_DAYS = 21
ROUNDUP_MAX_ATTEMPTS = 3
#: An unfinished meeting is tried for this long after the run that first left it unfinished, and
#: this many times, even when its date has left the run's window. Then the software gives up.
MEETING_RETRY_DAYS = 21
MEETING_MAX_ATTEMPTS = 3
UNFINISHED = frozenset({"failed", "waiting", "running"})
GAVE_UP = "gave up"
NEVER_AIRED_REASON = "the live event never aired"
NOT_TRIED_REASON = "the run ended before its turn"
AUDIO_LATER = "its audio is made after this update"
CUT_OFF_REASON = "the run was cut off while working on it"
#: A source's answer about a video that can be different on the next run. It does not settle a
#: meeting that is still unfinished.
PASSING_REASONS = (NO_MEDIA, NO_MEETING_DAY)
#: A run starts no new meeting after this long; the rest wait for the next week. The station's
#: task has a hard limit shorter than this, and a run cut off mid-meeting leaves broken output.
DEFAULT_TIME_BUDGET_S = 6 * 3600
STOPPED_LINE = (
    "stopped: the task that started this run has ended (Windows may have stopped it at its "
    "time limit); nothing more was started"
)
AUDIO_FILES = ("episode.mp3", "chapters.json", "transcript.vtt")
#: 64 kbps: an MP3's bytes should match its duration at about this rate. A half copy keeps the
#: header's full duration, so the ratio is the only sign the file is short.
MP3_BYTES_PER_SECOND = 8000


def audio_ready(audio: Path) -> bool:
    """True when a finished render is all there and its MP3 is whole.

    A render writes ``episode.mp3``, then ``chapters.json``, then ``transcript.vtt``, none of
    them atomically: a run stopped between them leaves a folder that must be rendered again, and
    a copy stopped halfway leaves an MP3 that still reports its full length."""
    if not all((audio / name).is_file() for name in AUDIO_FILES):
        return False
    mp3 = audio / "episode.mp3"
    try:
        duration = probe_duration(mp3)
    except ToolError:
        return False
    if duration <= 0:
        return False
    rate = mp3.stat().st_size / duration
    return 0.9 * MP3_BYTES_PER_SECOND <= rate <= 1.1 * MP3_BYTES_PER_SECOND


def _real(module: str) -> Main:
    def call(argv: Sequence[str]) -> int:
        import importlib

        name = "__main__" if module == "article" else "cli"
        main = importlib.import_module(f"civiccast_brief.{module}.{name}").main
        return int(main(list(argv)))

    return call


@dataclass
class Steps:
    """The command-line mains the run calls. Tests pass stand-ins."""

    meeting: Main = field(default_factory=lambda: _real("meeting"))
    script: Main = field(default_factory=lambda: _real("script"))
    episode: Main = field(default_factory=lambda: _real("episode"))
    article: Main = field(default_factory=lambda: _real("article"))
    review: Main = field(default_factory=lambda: _real("review"))
    audio: Main = field(default_factory=lambda: _real("audio"))
    site: Main = field(default_factory=lambda: _real("site"))


@dataclass(frozen=True)
class Site:
    """Where published episodes go. All of it, or no site step at all."""

    episodes: Path
    media: Path
    out: Path
    base_url: str
    media_base_url: str
    slug: str
    audio_engine: str = ""
    audio_fallback_engine: str = ""
    #: voices.json: its engine and fallback fill in for flags not given, and its audio part is
    #: handed to the audio command as --config.
    voices: Path | None = None


@dataclass(frozen=True)
class Settings:
    city: Path
    work: Path
    db: Path
    diarize: bool = False
    site: Site | None = None
    #: The PC worker's folder: YouTube captions and audio come from a Windows PC.
    worker: Path | None = None
    #: Stage every item for review and publish nothing (the desk's Test one meeting).
    review_only: bool = False
    #: Explicit caption recovery for one YouTube video in a local operator run.
    transcribe_youtube: str | None = None
    #: Write a short brief from the documents of a meeting that has no video (off by default).
    document_briefs: bool = False
    #: Make the weekly roundup and retry failed ones (off by default). It needs ``audio``: a
    #: roundup's page is its episode's page.
    roundups: bool = False
    #: Write each meeting's podcast script and stage its episode (off by default). An episode
    #: already published gets its audio either way.
    audio: bool = False
    #: Video ids to run again: each is run even when the state says it is done, and the desk
    #: items it already has have their content replaced with this run's.
    redo: tuple[str, ...] = ()
    #: The caller deploys the site itself and then removes a withdrawn episode's media, so no
    #: page still online loses its audio (station/live.py).
    media_after_deploy: bool = False
    #: False leaves out an episode whose audio is still to be made, so a withdrawn page does not
    #: wait for it. The caller publishes again for that episode (``Report.audio_waiting``).
    make_audio: bool = True
    #: Meetings whose episode was withdrawn on the desk: every page of theirs goes.
    withdrawn: frozenset[str] = frozenset()


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def folder_for(meeting: Found) -> str:
    return f"{meeting.day.isoformat()}-{slug(meeting.body)}-{slug(meeting.video)}"


def _redo_folder(work: Path, meeting: Found) -> Path:
    """A new folder for a redo. It is the meeting's folder only once the redo is done and the state
    names it; until then, and after a redo that fails, the earlier run is untouched."""
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S%f")
    return work / REDO_DIR / f"{folder_for(meeting)}-{stamp}"


#: A meeting names its body by type ("City Council Special Meeting"); the roster names the body.
_MEETING_TYPES = (
    "regular meeting",
    "special meeting",
    "study session",
    "work session",
    "regular session",
    "special session",
    "meeting",
)


def _base_name(body: str, city_name: str) -> str:
    """The body without a leading city name and one trailing meeting-type phrase."""
    text = " ".join(body.lower().split())
    name = " ".join(city_name.lower().split())
    if name:
        for prefix in (f"city of {name} ", f"town of {name} ", f"{name} "):
            if text.startswith(prefix):
                text = text[len(prefix) :]
                break
    for phrase in sorted(_MEETING_TYPES, key=len, reverse=True):
        suffix = f" {phrase}"
        if text.endswith(suffix):
            text = text[: -len(suffix)]
            break
    return " ".join(text.split())


def _city_name(city: Path) -> str:
    """The name in ``city.json``; empty without one."""
    file = city / CITY_FILE
    if not file.is_file():
        return ""
    return str(json.loads(file.read_text(encoding="utf-8")).get("name", ""))


def roster_for(city: Path, body: str) -> Path | None:
    """``rosters/<body>.json``, else ``roster.json`` when it is that body's roster."""
    own = city / "rosters" / f"{slug(body)}.json"
    if own.is_file():
        return own
    default = city / "roster.json"
    if default.is_file():
        data = json.loads(default.read_text(encoding="utf-8"))
        if " ".join(str(data.get("body", "")).lower().split()) == " ".join(body.lower().split()):
            return default
    # A meeting type of the same council finds that council's roster: the base names match.
    city_name = _city_name(city)
    base = _base_name(body, city_name)
    if not base:
        return None
    own_base = city / "rosters" / f"{slug(base)}.json"
    if own_base.is_file():
        return own_base
    if default.is_file():
        data = json.loads(default.read_text(encoding="utf-8"))
        if _base_name(str(data.get("body", "")), city_name) == base:
            return default
    return None


class StateError(Exception):
    """``weekly-state.json`` cannot be read or saved; the message says what to do."""


def _when_free[T](action: Callable[[], T]) -> T:
    """Do ``action`` on the state file. Windows refuses while another program (the status page, a
    save) has the file open, so a refusal is tried again for about two seconds."""
    for _ in range(20):
        try:
            return action()
        except PermissionError:
            time.sleep(0.1)
    return action()


def _read_state(path: Path) -> dict[str, Any]:
    """The saved state. A file that cannot be read is never taken for an empty one: that would
    run and publish every meeting again."""
    try:
        data = json.loads(_when_free(lambda: path.read_text(encoding="utf-8")))
        if not all(isinstance(data[part], dict) for part in ("meetings", "roundups")):
            raise ValueError("its meetings or roundups are not a list of entries")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise StateError(
            f"{path} cannot be read, so nothing was run ({type(exc).__name__}: {exc}). "
            "The file was left as it is. Put back a good copy of it, then run again; without it "
            "the software would redo and republish every meeting."
        ) from exc
    return data


def _replace_file(temp: Path, path: Path) -> None:
    """Move ``temp`` over ``path``, or remove it and say what is wrong."""
    try:
        _when_free(lambda: os.replace(temp, path))
    except PermissionError as exc:
        temp.unlink(missing_ok=True)
        raise StateError(
            f"{path} could not be saved, so the run stopped: another program keeps it open "
            f"({exc}). The file still holds the last save. Close that program, then run again."
        ) from exc


class State:
    """``weekly-state.json``: one entry per meeting key, and what the site was built from.

    The desk can publish while the weekly run is writing meetings, so two processes save this
    file. Each writes only its own part: with ``publishing`` the ``PUBLISH_KEYS``, else the
    rest. The other part is taken from the file as it is now."""

    def __init__(self, path: Path, *, publishing: bool = False) -> None:
        self.path = path
        self.publishing = publishing
        self.data: dict[str, Any] = {"format": 1, "meetings": {}, "roundups": {}}
        if path.exists():
            self.data = _read_state(path)

    def _locked(self) -> AbstractContextManager[None]:
        return held(
            self.path.with_suffix(".lock"),
            who="state",
            waiting=f"state: waiting for {self.path.name}",
            say=lambda _: None,
            poll_s=0.05,
        )

    def meeting(self, key: str) -> dict[str, Any]:
        return self.data["meetings"].setdefault(key, {})

    def save(self) -> None:
        """Write a whole new file beside the state, then swap it in: a crash while writing
        leaves the last good state."""
        with self._locked():
            if self.path.exists():
                self._take_the_other_part(_read_state(self.path))
            text = json.dumps(self.data, indent=2, ensure_ascii=False) + "\n"
            temp = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
            with temp.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            _replace_file(temp, self.path)

    def _take_the_other_part(self, saved: dict[str, Any]) -> None:
        for key in {*self.data, *saved}:
            if (key in PUBLISH_KEYS) == self.publishing:
                continue
            if key in saved:
                self.data[key] = saved[key]
            else:
                self.data.pop(key, None)


def _is_unfinished(entry: Mapping[str, Any]) -> bool:
    """Whether the software still owes this meeting a run. A live event that had not started is
    "not run", and is owed like one that waits for its captions."""
    status = entry.get("status")
    return status in UNFINISHED or (
        status == "not run" and entry.get("error") == LIVE_NOT_STARTED_REASON
    )


def _attempts(entry: dict[str, Any]) -> int:
    """How often the meeting was tried. A failure saved before this was counted is one."""
    return int(entry.get("attempts", 1 if entry.get("status") == "failed" else 0))


def _first_unfinished(entry: dict[str, Any]) -> date | None:
    """The day of the run that first left the meeting unfinished. An entry saved before this was
    recorded has only the day of its last run."""
    try:
        return date.fromisoformat(str(entry.get("since") or entry.get("week")))
    except ValueError:
        return None


def owed_meetings(state: State, last: date) -> dict[str, dict[str, Any]]:
    """Key -> entry of every unfinished meeting a run on ``last`` still tries, wherever its own
    date is."""
    owed: dict[str, dict[str, Any]] = {}
    for key, entry in state.data["meetings"].items():
        since = _first_unfinished(entry)
        if (
            _is_unfinished(entry)
            and since is not None
            and since <= last <= since + timedelta(days=MEETING_RETRY_DAYS)
            and _attempts(entry) < MEETING_MAX_ATTEMPTS
        ):
            owed[key] = entry
    return owed


def _only_podcast_left(settings: Settings, entry: Mapping[str, Any]) -> bool:
    """Whether an unfinished meeting has its story, and this run makes no podcast."""
    return not settings.audio and _is_unfinished(entry) and "article" in entry.get("done", [])


def finish_without_podcast(
    state: State, settings: Settings, meetings: Iterable[Found] = ()
) -> None:
    """Without ``--audio``, a meeting that an earlier run left unfinished only because of its
    podcast is done. One of ``meetings`` whose official record gives it another date is not: its
    story is of the wrong day."""
    days = {m.key: m.day.isoformat() for m in meetings if m.official_record is not None}
    for key, entry in state.data["meetings"].items():
        if _only_podcast_left(settings, entry) and days.get(key) in (None, entry.get("day")):
            entry.update(status="done", error="")


def _episode_run(entry: Mapping[str, Any]) -> dict[str, Any]:
    """What a redo keeps of the earlier run until it made a new episode: the folder and the script
    the old one was made from. That one stays on the desk, and builds only from those."""
    if not entry.get("script_json") and "episode" not in entry.get("done", []):
        return {}
    kept = {key: entry[key] for key in ("script_txt", "script_json") if key in entry}
    return {**kept, "episode_folder": entry.get("episode_folder") or entry["folder"]}


def _mark_owed(entry: dict[str, Any], meeting: Found, last: date) -> None:
    """Record a meeting this run means to do before its turn comes, so one the time budget, an
    ended task or a crash cuts off is still owed. An unfinished entry keeps its history, and so
    does a video that stood behind another one of its meeting: two bad videos that take turns are
    still given up on."""
    if str(entry.get("error") or "").startswith(ANOTHER_VIDEO) and entry.get("since"):
        entry.update(status="waiting", error=NOT_TRIED_REASON)
    elif not _is_unfinished(entry):
        entry.pop("attempts", None)
        entry.update(
            status="waiting",
            error=NOT_TRIED_REASON,
            since=last.isoformat(),
            week=last.isoformat(),
        )
    entry.setdefault("since", entry.get("week") or last.isoformat())
    entry.update(title=meeting.title, body=meeting.body, day=meeting.day.isoformat())
    if meeting.link:
        entry["link"] = meeting.link


def _begin(state: State, entry: dict[str, Any], meeting: Found, last: date, late: bool) -> None:
    """Count an attempt and save it before the work starts, so a run killed in the middle still
    leaves the meeting owed, and still counts. The last real error stays until the work ends: it is
    what GAVE UP names when every later run is killed too."""
    _mark_owed(entry, meeting, last)
    tried = entry["status"] in ("failed", "running")
    entry.update(
        attempts=_attempts(entry) + 1,
        week=last.isoformat(),
        status="running",
        error=(tried and entry.get("error")) or CUT_OFF_REASON,
    )
    if late:
        entry["late"] = True
    state.save()


def _give_up_or_name(
    report: Report, state: State, in_window: set[str], late: set[str], last: date
) -> None:
    """Say so when an unfinished meeting outside the window is given up on, or is not listed. A
    live event that never aired is dropped with a plain line: nothing failed.

    One in the window is tried again however often it failed. ``late`` holds the keys this run
    found again before the window."""
    owed = owed_meetings(state, last)
    for key, entry in sorted(state.data["meetings"].items()):
        since = _first_unfinished(entry)
        if key in in_window or not _is_unfinished(entry) or since is None or since > last:
            continue
        name = f"{entry.get('day') or since} {entry.get('title') or key}"
        if key not in owed and entry.get("error") == LIVE_NOT_STARTED_REASON:
            report.add(f"{name}: dropped: {NEVER_AIRED_REASON}")
            entry["error"] = NEVER_AIRED_REASON
            state.save()
        elif key not in owed:
            link = youtube_link(key) if key.startswith("youtube:") else entry.get("link")
            video = f" Video: {link}" if link else ""
            report.add(
                f"GAVE UP: {name}: not done after {_attempts(entry)} attempt(s) since {since}; "
                f"it will not be tried again. Last problem: {entry.get('error')}.{video}",
                failed=True,
            )
            entry["status"] = GAVE_UP
            state.save()
        elif key not in late:
            report.add(
                f"{name}: still not done ({entry.get('error')}); not listed by its source now; "
                f"looked for again until {since + timedelta(days=MEETING_RETRY_DAYS)}"
            )


class Waiting(Exception):
    """A step waits for the PC worker; the meeting is tried again on the next run."""


class NotStarted(Exception):
    """The video is a live event or premiere that has not aired; try it on a later week."""


class StepFailed(Exception):
    """A step returned non-zero; the message names it."""


class SiteKept(StepFailed):
    """The site was not built, because no page would be left. ``log`` says what is damaged."""

    def __init__(self, message: str, log: list[tuple[str, bool]]) -> None:
        self.log = log
        super().__init__(message)


#: The ways a meeting's or a roundup's steps end that the software foresaw.
_FORESEEN = (StateError, Waiting, NotStarted, StepFailed, BriefSkipped, DocumentsUnreadable)


def _run_steps(steps: Callable[[], None]) -> None:
    """Do the steps. An error nobody foresaw becomes a failed step, with its traceback in the log,
    so one meeting or roundup cannot end the run."""
    try:
        steps()
    except _FORESEEN:
        raise
    except Exception as exc:
        traceback.print_exc()
        raise StepFailed(f"unexpected error: {type(exc).__name__}: {exc}") from exc


def _work(state: State, meeting: Found, entry: dict[str, Any], steps: Callable[[], None]) -> None:
    """Do one meeting's steps. A redo's ``entry`` takes the old one's place only here, when every
    step went well: one that fails, waits or is killed leaves the earlier run's record."""
    _run_steps(steps)
    state.data["meetings"][meeting.key] = entry


def _call(main: Main, argv: list[str], what: str) -> None:
    if main(argv) != 0:
        raise StepFailed(f"{what} failed")


#: What reading JSON raises for a garbled file; the last is for one nested too deep.
GARBLED = (ValueError, RecursionError)
#: What the last site build could not use, and why.
LEFT_OUT_NAME = "left-out.json"
#: Every page the site ever had, for the site build.
PAST_PAGES_NAME = "past-pages.json"
#: The story of each episode that once had another id, for the site build.
EPISODE_STORIES_NAME = "episode-stories.json"
#: Said of a meeting that is done with a story and an empty recap.
NO_FACTS_LINE = "NOTE: the recap has no facts from the meeting; the story is from the record alone"
#: Said of a meeting that is done with no podcast, because its story is not published.
NO_PODCAST_LINE = "NOTE: no podcast: the story is {} on the desk, not published"
#: Why a published episode made from a story is not built.
STORY_KILLED_LINE = "its story is killed on the desk, so the episode is not on the site"
STORY_WAITS_LINE = (
    "its story is {} on the desk, so the episode is not built; one on the site stays as it is"
)
STORY_CHANGED_LINE = (
    "its story was changed after the podcast was made, so the episode is not built; one on the "
    "site stays as it is. weekly run --redo {} --audio makes a new one"
)
#: In a meeting's folder while its saved script waits to be checked: what was tried by then.
SCRIPT_WAITS = "script-unchecked.txt"
WRITTEN, REWRITTEN = "written", "rewritten"


def _script(
    steps: Steps, settings: Settings, folder: Path, body: str = "", story: Path | None = None
) -> tuple[Path, Path]:
    """Write the script; on a failed check, write once more with the report, then repair. The
    ``story`` on the desk is its only source of facts; a roundup has none and uses its recap.

    A script that could not be checked is kept, and the next run starts from it: it is paid for.
    Returns the spoken script and its JSON."""
    recap = str(folder / "recap.json")
    txt, js = folder / "script.txt", folder / "script.json"
    city = ["--city", str(settings.city)]
    roster = _sitting_roster(settings.city, body, folder)
    # A bare first name the claims carry ("Rob") prints as the roster's full name.
    roster_arg = ["--roster", str(roster)] if roster else []
    story_arg = ["--story", str(story), "--db", str(settings.db)] if story else []

    waits = folder / SCRIPT_WAITS
    tried = waits.read_text(encoding="utf-8") if waits.is_file() and js.exists() else ""
    waits.unlink(missing_ok=True)

    def passes(argv: list[str], tried: str) -> bool:
        code = steps.script([*argv, *story_arg, *city, *roster_arg])
        if code == UNCHECKED_EXIT:
            waits.write_text(tried, encoding="utf-8")
            # Another script would not change that: the next run tries again.
            raise StepFailed(
                "the script could not be checked against the meeting record; "
                "it is tried again next run"
            )
        return code == 0

    report = folder / "script-report.txt"
    check = ["check", "--recap", recap, "--script", str(js), "--report", str(report)]
    if tried:
        if passes([*check, "--ask-again"], tried):
            return txt, js
    else:
        if passes(["write", "--recap", recap, "--out", str(txt)], WRITTEN):
            return txt, js
        if not js.exists():
            raise StepFailed("script write failed (no script was written)")
        passes(check, WRITTEN)
    if tried != REWRITTEN:
        feedback = ["--feedback", str(report)] if report.exists() else []
        if passes(["write", "--recap", recap, "--out", str(txt), *feedback], REWRITTEN):
            return txt, js
    final = folder / "script-final.txt"
    repair = ["repair", "--recap", recap, "--script", str(js), "--out", str(final)]
    if not passes(repair, REWRITTEN):
        raise StepFailed("script repair failed")
    return final, final.with_suffix(".json")


def _recap_facts(folder: Path) -> int:
    """How many facts (claims) the meeting's recap holds; 0 when it cannot be read."""
    try:
        recap = json.loads((folder / "recap.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    claims = recap.get("claims") if isinstance(recap, dict) else None
    return len(claims) if isinstance(claims, list) else 0


def _on_desk(settings: Settings, folder: Path, kind: str) -> DeskItem | None:
    """Find the row staged by a run that stopped before saving its progress."""
    if not Path(settings.db).is_file():
        return None
    recap = json.loads((folder / "recap.json").read_text(encoding="utf-8"))
    meeting_id = str(recap.get("video_id", ROUNDUP_ID))
    if meeting_id == ROUNDUP_ID:
        meeting_id = f"roundup {recap.get('meeting_date', '')}"
    with ReviewStore(settings.db) as store:
        return next(
            (i for i in store.list_items() if i.kind == kind and i.meeting_id == meeting_id),
            None,
        )


def _redo_line(settings: Settings, meeting: Found, entry: Mapping[str, Any]) -> str:
    """``redo <id>: replaced item N (episode) and M (article): <status>`` for the log. Without
    a script of this run (no ``--audio``, or its podcast was not made) only the story was replaced."""
    with ReviewStore(settings.db) as store:
        episode = store.item_for(meeting.video, "episode")
        article = store.item_for(meeting.video, "article")
    script = entry.get("script_json")
    if not script or Path(script).parent != Path(entry["folder"]):
        replaced = "no article item" if article is None else f"item {article.id} (article)"
        status = "absent" if article is None else article.status
        return f"redo {meeting.video}: replaced {replaced}: article {status}"

    def part(item: DeskItem | None, kind: str) -> str:
        return f"item {item.id} ({kind})" if item is not None else f"no {kind} item"

    statuses = "; ".join(
        f"{kind} {item.status if item is not None else 'absent'}"
        for kind, item in (("episode", episode), ("article", article))
    )
    return (
        f"redo {meeting.video}: replaced {part(episode, 'episode')} and "
        f"{part(article, 'article')}: {statuses}"
    )


def _stage_mode(settings: Settings) -> list[str]:
    """Manual runs request review; automatic runs report a failed publication check."""
    return ["--review-only"] if settings.review_only else ["--require-published"]


def _failed_stage(item: DeskItem, settings: Settings) -> bool:
    if (
        settings.review_only
        or item.status not in ("review", "held")
        or item.checks_passed is not False
    ):
        return False
    with ReviewStore(settings.db) as store:
        return is_untouched_automatic_stage(
            [(entry.action, entry.note) for entry in store.history(item.id)], item.kind
        )


def _stage_article(
    steps: Steps, settings: Settings, folder: Path, argv: list[str], what: str
) -> None:
    """Run an article stage call. A story held because it still fails is named, with why."""
    try:
        _call(steps.article, argv, what)
    except StepFailed:
        item = _on_desk(settings, folder, "article")
        if item is None or item.status != "held" or not item.note.startswith(DID_NOT_RUN):
            raise
        raise StepFailed(
            f'"{item.title}" did not run: {item.note.removeprefix(DID_NOT_RUN)}'
        ) from None


def _stage_episode(
    steps: Steps,
    settings: Settings,
    folder: Path,
    script_json: Path,
    body: str = "",
    story: Path | None = None,
    story_hash: str = "",
) -> None:
    prior = _on_desk(settings, folder, "episode")
    redo = bool(settings.redo)
    # An episode a stopped run staged from the story before an edit is not this one.
    old = story is not None and prior is not None and _of_old_story(settings, prior, story_hash)
    if prior is not None and not redo and not old and not _failed_stage(prior, settings):
        return
    roster = _sitting_roster(settings.city, body, folder)
    roster_arg = ["--roster", str(roster)] if roster is not None else []
    story_arg = ["--story", str(story)] if story is not None else []
    # A failed draft of another script (one made from the recap, or from the story before an edit)
    # is replaced: a recheck takes only the same text.
    other = old or (
        story is not None and prior is not None and not _same_script(prior, script_json)
    )
    retry = ["--recheck"] if prior is not None and not redo and not other else []
    replacing = ["--redo"] if redo or other else []
    _call(
        steps.episode,
        [
            "stage",
            "--db",
            str(settings.db),
            "--meeting",
            str(folder),
            "--script",
            str(script_json),
            *story_arg,
            *roster_arg,
            *retry,
            *replacing,
            *_stage_mode(settings),
        ],
        "episode stage",
    )


def _of_old_story(settings: Settings, episode: DeskItem, story_hash: str) -> bool:
    """Whether the run staged this episode from another text of the story and nobody touched it
    since. One a person changed, published or stopped is theirs: ``publish`` does not build it."""
    with ReviewStore(settings.db) as store:
        made_from = store.script_story(episode.id)
        actions = {entry.action for entry in store.history(episode.id)}
    return (
        made_from not in ("", story_hash)
        and actions <= {"staged", "rechecked", "redone", "published"}
        and not published_by_person(episode.published_by)
    )


def _same_script(item: DeskItem, script_json: Path) -> bool:
    return item.script == render_txt(load_script(script_json))


def _no_podcast(story: DeskItem | None) -> list[str]:
    """Why this story gets no podcast, or nothing for a published one: a person decides about it,
    or decided against it."""
    if story is not None and story.status == "published":
        return []
    return [NO_PODCAST_LINE.format("missing" if story is None else story.status)]


def _podcast(
    steps: Steps, settings: Settings, folder: Path, entry: dict[str, Any], failures: list[str]
) -> None:
    """Write the script from the meeting's story as it is on the desk now, and stage the episode.
    A story that is not published gets none."""
    done: list[str] = entry["done"]
    entry.pop("no_podcast", None)
    if "episode" in done:
        return
    story = _on_desk(settings, folder, "article")
    if why := _no_podcast(story):
        entry["no_podcast"] = why
        return
    assert story is not None
    if entry.get("script_story") != story.content_hash:
        # No script yet, or one of another text: an earlier version's made from the recap, or one
        # from before an editor changed the story.
        entry["script_story"] = story.content_hash
        if "script" in done:
            done.remove("script")
        for name in (SCRIPT_WAITS, "script.txt", "script.json"):
            (folder / name).unlink(missing_ok=True)
    story_json = folder / "article.json"

    def script() -> None:
        # Audio here speaks a script of an earlier try, whose episode was published already.
        if (folder / "audio").is_dir():
            shutil.rmtree(folder / "audio")
        # The meeting's own roster lets a bare first name in the claims print in full.
        txt, js = _script(steps, settings, folder, entry["body"], story_json)
        entry.update(script_txt=str(txt), script_json=str(js))

    def episode() -> None:
        now = _on_desk(settings, folder, "article")
        if now is None or (now.status, now.content_hash) != ("published", entry["script_story"]):
            raise StepFailed("the story was changed on the desk after its script was written")
        script_json, made_from = Path(entry["script_json"]), entry["script_story"]
        _stage_episode(steps, settings, folder, script_json, entry["body"], story_json, made_from)

    _try_step(done, "script", script, failures)
    if "script" in done:
        _try_step(done, "episode", episode, failures)


def _redo_podcast(steps: Steps, settings: Settings, entry: dict[str, Any]) -> None:
    """The podcast of a redo whose story is replaced already. ``entry`` says so, as after a redo
    without ``--audio``. It takes this run's script only when the desk's episode has it: one that
    was not replaced is still built from the earlier run."""
    if "recap" not in entry["done"]:
        raise StepFailed("the recap has no facts from the meeting")
    folder = Path(entry["folder"])
    before = _on_desk(settings, folder, "episode")
    made = {**entry, "done": [*entry["done"]]}
    failures: list[str] = []
    _podcast(steps, settings, folder, made, failures)
    after = _on_desk(settings, folder, "episode")
    # A new script that failed its check on the desk is there too, waiting for the editor.
    if "episode" in made["done"] or (
        after is not None and (before is None or after.content_hash != before.content_hash)
    ):
        made.pop("episode_folder", None)
        entry.clear()
        entry.update(made)
    elif "no_podcast" in made:
        entry["no_podcast"] = made["no_podcast"]
    if failures:
        raise StepFailed("; ".join(failures))


def _article(steps: Steps, settings: Settings, folder: Path) -> str:
    """Write and stage the story. A story that still fails its check is held on the desk as
    "did not run" (it is never published by itself); no story at all is a failure."""
    recap = str(folder / "recap.json")
    out = folder / "article"
    city = ["--city", str(settings.city)]
    documents = folder / DOCUMENTS_NAME
    docs = ["--documents", str(documents)] if documents.is_file() else []
    article = out.with_suffix(".json")
    prior = _on_desk(settings, folder, "article")
    redo = bool(settings.redo)
    if prior is None or redo:
        article.unlink(missing_ok=True)
        # The story is written the TownReporter way: Scott's report-local-news skill, run
        # as an agent in its own folder, with the record supplied and no web search.
        steps.article(["skill", "--recap", recap, "--out", str(out), *city, *docs])
    elif not _failed_stage(prior, settings):
        return str(article)
    if not article.exists():
        raise StepFailed("article skill failed (no story was written)")
    _stage_article(
        steps,
        settings,
        folder,
        [
            "stage",
            "--db",
            str(settings.db),
            "--recap",
            recap,
            "--article",
            str(article),
            *city,
            *docs,
            *(["--recheck", "--repair"] if prior is not None and not redo else []),
            *(["--redo"] if redo else []),
            *_stage_mode(settings),
        ],
        "article stage",
    )
    return str(article)


def _fill_roster(
    settings: Settings, meeting: Found, folder: Path, *, fill_configured: bool
) -> list[str]:
    """Merge the members this meeting's records print into the body's roster. Never stops the
    meeting: a record that cannot be read is a line for the report."""
    try:
        path = roster_for(settings.city, meeting.body) or (
            settings.city / "rosters" / f"{slug(meeting.body)}.json"
        )
        documents = folder / DOCUMENTS_NAME
        data = json.loads(documents.read_text(encoding="utf-8")) if documents.is_file() else None
        local = rosterfill.write_sitting_roster(
            folder, settings.city, meeting.body, meeting.day, data, configured=path
        )
        if (folder / MEETING_ROSTER_FILE).is_file() or not fill_configured:
            return local
        agenda = meeting.agenda.text(meeting.day) if meeting.agenda is not None else ""
        return [
            *local,
            *rosterfill.fill_roster(path, settings.city, meeting.body, meeting.day, data, agenda),
        ]
    except Exception as exc:  # noqa: BLE001 - a record that will not parse must not stop the meeting
        (folder / MEETING_ROSTER_FILE).unlink(missing_ok=True)
        return [f"roster {meeting.body}: not filled from the records: {exc}"]


def _sitting_roster(city: Path, body: str, folder: Path) -> Path | None:
    path = folder / MEETING_ROSTER_FILE
    if path.is_file():
        return path
    return roster_for(city, body) if body else None


def _recap_retry_key(argv: list[str], evidence: list[Path]) -> str:
    """Bind automatic draft reuse to the same source arguments and local evidence."""
    revisions = [(str(path), hashlib.sha256(path.read_bytes()).hexdigest()) for path in evidence]
    return hashlib.sha256(json.dumps([argv, revisions]).encode()).hexdigest()


def _media_links(meeting: Found, entry: dict[str, Any]) -> tuple[str, str]:
    """The meeting's (media, captions) links, asked for again when its source's links expire.

    Longmont, Dec 24 2026: the links listed at 06:00 expired at 10:20, and the meeting the run
    reached at 11:45 failed with HTTP 403. A failed or thinner second answer never costs the
    meeting anything it had: the listed link is used and a plain line says so.
    """
    entry.pop("links", None)
    if meeting.fresh_links is None:
        return meeting.media_url, meeting.captions_url
    try:
        media_url, captions_url = meeting.fresh_links()
    except (VideoError, httpx.HTTPError, httpx.InvalidURL, OSError, ValueError) as exc:
        # ValueError and InvalidURL: an address in Vimeo's answer that cannot be read.
        entry["links"] = [f"links not refreshed, the listed ones were used: {exc}"]
        return meeting.media_url, meeting.captions_url
    if not captions_url and meeting.captions_url:
        entry["links"] = ["no fresh captions link; the listed one was used"]
        return media_url, meeting.captions_url
    return media_url, captions_url or ""


def _entry_lines(entry: Mapping[str, Any]) -> list[str]:
    """What a meeting's steps have to say in the report, whether it was made or failed."""
    return [
        line
        for part in ("documents", "audio", "no_facts", "no_podcast", "roster", "links")
        for line in entry.get(part, [])
    ]


def run_meeting(steps: Steps, settings: Settings, meeting: Found, entry: dict[str, Any]) -> None:
    """Run one meeting's steps, skipping the ones ``entry`` says are done. Updates ``entry``."""
    folder = settings.work / folder_for(meeting)
    if settings.redo:
        folder = _redo_folder(settings.work, meeting)
    if meeting.official_record is not None:
        previous = entry.get("folder")
        if previous and Path(previous).resolve() != folder.resolve():
            # A corrected date changes the run folder, while the source key stays the same.
            # Preserve the earlier folder on disk, but never carry its stage outputs forward.
            for field in (
                "done",
                "documents",
                "audio",
                "no_facts",
                "no_podcast",
                "roster",
                "script_txt",
                "script_json",
                "script_story",
                "article",
                "incomplete_recap",
            ):
                entry.pop(field, None)
        entry["official_record"] = meeting.official_record.to_json()
    folder.mkdir(parents=True, exist_ok=True)
    entry.update(folder=str(folder), body=meeting.body, day=meeting.day.isoformat())
    done: list[str] = entry.setdefault("done", [])
    # The documents come first: the recap names a voice from a self-introduction only when
    # the packet, the minutes or the agenda print that name.
    if "documents" not in done and meeting.documents is not None:
        try:
            data, lines = meeting.documents()
        except Exception as exc:
            # Not done: no file was written, so the meeting is never handed a documents.json that
            # does not exist, and a run that has to try the meeting again asks the portal again.
            entry["documents"] = [not_fetched("the meeting's documents", exc)]
            if meeting.official_record is not None:
                raise StepFailed(
                    f"corrected meeting's official documents could not be read: {exc}"
                ) from exc
        else:
            if meeting.official_record is not None and not data.get("documents"):
                raise StepFailed(
                    "corrected meeting's official docket returned no readable documents"
                )
            write_documents(folder, data)
            entry["documents"] = lines
            done.append("documents")
    roster_pending = "roster" not in done
    roster_lines = _fill_roster(settings, meeting, folder, fill_configured=roster_pending)
    if roster_pending or roster_lines:
        entry["roster"] = roster_lines
    if roster_pending:
        done.append("roster")
    if "recap" not in done:
        roster = _sitting_roster(settings.city, meeting.body, folder)
        if roster is None:
            raise StepFailed(
                f"no roster for {meeting.body} (add rosters/{slug(meeting.body)}.json)"
            )
        direct = bool(meeting.media_url)
        youtube = meeting.video and not (meeting.granicus_host or meeting.cablecast_host or direct)
        if settings.worker is not None and youtube:
            inbox = WorkerFolder(settings.worker)
            if not inbox.copy_into(CAPTIONS, meeting.video, folder / "raw"):
                inbox.want_captions(meeting.video)
                raise Waiting("waiting for its captions from the PC worker")
        argv = ["run", "--out", str(folder), "--city", str(settings.city)]
        argv += ["--roster", str(roster)]
        evidence = [roster]
        model_settings = settings.city / "models.json"
        if model_settings.is_file():
            evidence.append(model_settings)
        if youtube:
            # The joined listed meeting is authoritative when the upload title has no day.
            argv += [
                "--meeting-date",
                f"{meeting.day:%B} {meeting.day.day}, {meeting.day.year}",
            ]
            if meeting.official_record is not None:
                argv += ["--title", meeting.title]
            if settings.transcribe_youtube == meeting.video:
                argv.append("--transcribe-youtube")
            elif settings.worker is None:  # a cloud run has no speech program
                argv.append("--transcribe-uncaptioned")
        if meeting.agenda is not None:
            agenda = folder / "agenda.txt"
            agenda.write_text(meeting.agenda.text(date.today()), encoding="utf-8", newline="\n")
            argv += ["--agenda", str(agenda)]
            evidence.append(agenda)
        documents = folder / DOCUMENTS_NAME
        if documents.is_file():
            argv += ["--documents", str(documents)]
            evidence.append(documents)
        if meeting.granicus_host:
            argv += [
                "--granicus",
                meeting.granicus_host,
                "--view-id",
                str(meeting.granicus_view_id),
            ]
        if meeting.cablecast_host:
            argv += ["--cablecast", meeting.cablecast_host]
        if direct:
            # A CivicClerk, eScribe or Vimeo meeting: the source's own media and its caption
            # file when it lists one; without captions the run transcribes the audio.
            media_url, captions_url = _media_links(meeting, entry)
            argv += [
                "--media-url",
                media_url,
                "--title",
                meeting.title,
                "--meeting-date",
                f"{meeting.day:%B} {meeting.day.day}, {meeting.day.year}",
            ]
            if captions_url:
                argv += ["--captions-url", captions_url]
            if meeting.video_url:
                argv += ["--video-url", meeting.video_url]
        if settings.diarize:
            argv.append("--diarize")
        # argparse would read a leading-dash id as an option; -- keeps it positional.
        source = ["--", meeting.video]
        try:
            retry_key = _recap_retry_key([*argv, *source], evidence)
        except OSError as exc:
            raise StepFailed(f"cannot read recap inputs: {exc}") from exc
        if entry.pop("incomplete_recap", None) == retry_key:
            argv.append("--reuse-draft")
        code = steps.meeting([*argv, *source])
        entry["audio"] = [f"AUDIO PROBLEM: {short}" for short in short_recordings(folder)]
        entry.pop("no_facts", None)
        if code == INCOMPLETE_RECAP_EXIT:
            entry["incomplete_recap"] = retry_key
            raise StepFailed("meeting run failed: recap coverage incomplete")
        if code == LIVE_NOT_STARTED_EXIT:
            # A scheduled stream or premiere that has not aired: nothing to report yet, so the
            # meeting is "not run" and a later week tries the video again.
            raise NotStarted(LIVE_NOT_STARTED_REASON)
        if code == CAPTIONS_NOT_YET_EXIT:
            # A new video whose captions YouTube has not made yet: the meeting is "waiting"
            # and the next run tries the video again.
            raise Waiting(CAPTIONS_NOT_YET_REASON)
        if code != 0:
            raise StepFailed("meeting run failed")
        done.append("recap")
    if "script" not in done and not _recap_facts(folder):
        # Boulder, Nov 15 2026: the recap failed in every window and the podcast was a
        # 24-second welcome and sign-off. With no facts there is no podcast yet. The story is
        # written from the record on its own, so it still runs; the recap runs again next time.
        done.remove("recap")
        if "article" not in done:
            entry["article"] = _article(steps, settings, folder)
            done.append("article")
        if not settings.audio:
            entry["no_facts"] = [NO_FACTS_LINE]
            return
        if why := _no_podcast(_on_desk(settings, folder, "article")):
            # There will be no podcast to wait for, so the recap need not run again.
            entry.update(no_facts=[NO_FACTS_LINE], no_podcast=why)
            return
        raise StepFailed(
            "the recap has no facts from the meeting; no podcast yet, recap retried next run"
        )

    def article() -> None:
        entry["article"] = _article(steps, settings, folder)

    failures: list[str] = []
    _try_step(done, "article", article, failures)
    if settings.audio and "article" in done:
        _podcast(steps, settings, folder, entry, failures)
    if failures:
        raise StepFailed("; ".join(failures))


def _try_step(done: list[str], name: str, step: Callable[[], None], failures: list[str]) -> None:
    """Do a step not done yet. One that fails is added to ``failures``; the caller decides which
    others still run."""
    if name in done:
        return
    try:
        _run_steps(step)
    except StepFailed as exc:
        failures.append(str(exc))
    else:
        done.append(name)


def run_document_brief(
    steps: Steps, settings: Settings, meeting: Found, entry: dict[str, Any]
) -> None:
    """Write and stage a brief from a meeting's documents, with no video and no transcript."""
    folder = settings.work / folder_for(meeting)
    folder.mkdir(parents=True, exist_ok=True)
    entry.update(folder=str(folder), body=meeting.body, day=meeting.day.isoformat())
    done: list[str] = entry.setdefault("done", [])
    if "documents" not in done:
        try:
            data, lines = meeting.documents()  # type: ignore[misc]
        except Exception as exc:  # a listed document that will not fetch
            raise StepFailed(f"the meeting's documents could not be read: {exc}") from exc
        if not data.get("documents"):
            entry["documents"] = lines
            raise DocumentsUnreadable("the meeting lists documents but none could be read")
        write_documents(folder, data)
        entry["documents"] = lines
        done.append("documents")
    data = json.loads((folder / DOCUMENTS_NAME).read_text(encoding="utf-8"))
    problem = brief_problem(data)
    if problem:
        raise BriefSkipped(problem)
    kind = write_inputs(folder, settings.city, meeting)
    entry["brief"] = kind
    if "article" in done:
        return
    recap = str(folder / "recap.json")
    documents = folder / DOCUMENTS_NAME
    out = folder / "article"
    prior = _on_desk(settings, folder, "article")
    redo = bool(settings.redo)
    if prior is None or redo:
        out.with_suffix(".json").unlink(missing_ok=True)
        # The same report-local-news skill and checks a meeting story uses, in document mode.
        steps.article(
            [
                "skill",
                "--recap",
                recap,
                "--out",
                str(out),
                "--city",
                str(settings.city),
                "--documents",
                str(documents),
                "--brief",
                kind,
                "--work",
                str(folder / "skill"),
            ]
        )
    elif not _failed_stage(prior, settings):
        done.append("article")
        return
    if not out.with_suffix(".json").is_file():
        raise StepFailed("the document brief was not written")
    _stage_article(
        steps,
        settings,
        folder,
        [
            "stage",
            "--db",
            str(settings.db),
            "--recap",
            recap,
            "--article",
            str(out.with_suffix(".json")),
            "--city",
            str(settings.city),
            "--documents",
            str(documents),
            *(["--recheck", "--repair"] if prior is not None and not redo else []),
            *(["--redo"] if redo else []),
            *_stage_mode(settings),
        ],
        "article stage",
    )
    done.append("article")


def _record(state: State, entry: dict[str, Any], error: str) -> None:
    entry["status"] = "failed" if error else "done"
    entry["error"] = error
    state.save()


def _roundup_stages(
    steps: Steps,
    settings: Settings,
    entry: dict[str, Any],
    meetings: list[dict[str, Any]],
) -> None:
    """Run the roundup's unfinished stages, in order, using the entry's folder."""
    done: list[str] = entry.setdefault("done", [])
    folder = Path(entry["folder"])
    folder.mkdir(parents=True, exist_ok=True)
    # A roundup begun before the script check has no list of its meetings to read it against.
    listed = "script" in done or (folder / MEETINGS_NAME).is_file()
    if "recap" not in done or not listed:
        argv = ["roundup", "--out", str(folder / "recap.json"), "--city", str(settings.city)]
        for m in sorted(meetings, key=lambda m: m["day"]):
            argv += ["--recap", str(Path(m["folder"]) / "recap.json")]
        _call(steps.script, argv, "script roundup")
        if "recap" not in done:
            done.append("recap")

    def script() -> None:
        # A roundup carries several bodies, so no single roster applies to its names.
        txt, js = _script(steps, settings, folder)
        entry.update(script_txt=str(txt), script_json=str(js))

    failures: list[str] = []
    _try_step(done, "script", script, failures)
    if "title" not in done:
        # No title that passes is not a failure: the episode keeps its dated title.
        recap = str(folder / "recap.json")
        steps.article(["title", "--recap", recap, "--city", str(settings.city)])
        done.append("title")
    article = partial(_roundup_article, steps, settings, entry, meetings)
    _try_step(done, "article", article, failures)
    if "script" in done:
        episode = partial(_stage_episode, steps, settings, folder)
        _try_step(done, "episode", lambda: episode(Path(entry["script_json"])), failures)
    if failures:
        raise StepFailed("; ".join(failures))


def _roundup_article(
    steps: Steps, settings: Settings, entry: dict[str, Any], meetings: list[dict[str, Any]]
) -> None:
    """Build the roundup's story from its meetings' saved stories, and stage it."""
    folder = Path(entry["folder"])
    recap = str(folder / "recap.json")
    out = folder / "article"
    prior = _on_desk(settings, folder, "article")
    if prior is None or _failed_stage(prior, settings):
        # A retry builds the roundup again from the saved stories, so it can be repaired.
        # The old file stays until then: it is still staged if the build cannot run.
        if prior is None:
            out.with_suffix(".json").unlink(missing_ok=True)
        stories = [str(m["article"]) for m in meetings if m.get("article")]
        if not stories:
            raise StepFailed("roundup article write failed (no saved meeting stories)")
        steps.article(
            [
                "from-stories",
                "--recap",
                recap,
                "--out",
                str(out),
                "--city",
                str(settings.city),
                *[part for story in stories for part in ("--story", story)],
            ]
        )
    if prior is None or _failed_stage(prior, settings):
        if not out.with_suffix(".json").exists():
            raise StepFailed("roundup article write failed (no story was written)")
        _stage_article(
            steps,
            settings,
            folder,
            [
                "stage",
                "--db",
                str(settings.db),
                "--recap",
                recap,
                "--article",
                str(out.with_suffix(".json")),
                "--city",
                str(settings.city),
                *(["--recheck", "--repair"] if prior is not None else []),
                *_stage_mode(settings),
            ],
            "roundup article stage",
        )
    entry["article"] = str(out.with_suffix(".json"))


def _attempt_roundup(
    steps: Steps,
    settings: Settings,
    state: State,
    key: str,
    entry: dict[str, Any],
    meetings: list[dict[str, Any]],
    *,
    retry: bool,
) -> tuple[str, bool]:
    """Count and run one roundup attempt. Returns its report line and whether it failed."""
    entry["attempts"] = int(entry.get("attempts", 1 if retry else 0)) + 1
    # Saved as failed until it finishes: a run cut off mid-roundup (the task's time limit)
    # leaves an entry the next run retries, not one whose meetings count as covered.
    entry.update(status="failed", error="interrupted before the roundup finished")
    state.save()
    label = f"roundup {key} (retry {entry['attempts']})" if retry else "roundup"
    try:
        _run_steps(partial(_roundup_stages, steps, settings, entry, meetings))
    except StepFailed as exc:
        entry.update(status="failed", error=str(exc))
        state.save()
        return f"{label}: failed: {exc}", True
    entry.update(status="done", error="")
    state.save()
    return f"{label}: done ({len(meetings)} meetings)", False


def _late_and_recent(meeting: dict[str, Any], last: date) -> bool:
    """Whether a meeting was done after its date left the window, in the last few runs."""
    if not meeting.get("late"):
        return False
    done = date.fromisoformat(meeting["week"])
    return last - timedelta(days=ROUNDUP_RETRY_DAYS) <= done <= last


def run_roundup(steps: Steps, settings: Settings, state: State, last: date) -> str:
    """The roundup of the meetings done in the window that no earlier roundup covered. A meeting
    posted twice (two videos of one body on one day) counts once, also when an earlier roundup
    covered the first. A meeting done late counts in
    the week it was done, or in the next roundup when that week made none: no later run lists it
    again, so nothing else would carry it over. Returns a line for the log."""
    key = last.isoformat()
    covered = {
        meeting
        for other, roundup in state.data["roundups"].items()
        if other != key
        for meeting in roundup.get("meetings", [])
    }
    meetings: list[dict[str, Any]] = []
    seen = {
        (m.get("body", ""), m.get("day", ""))
        for meeting_key, m in state.data["meetings"].items()
        if meeting_key in covered
    }
    for meeting_key, m in sorted(state.data["meetings"].items()):
        if (
            m.get("status") != "done"
            or not (m.get("week") == key or _late_and_recent(m, last))
            or meeting_key in covered
            or m.get("brief")  # a document brief has no audio for the roundup
        ):
            continue
        if (m.get("body", ""), m.get("day", "")) in seen:
            continue
        seen.add((m.get("body", ""), m.get("day", "")))
        meetings.append({**m, "key": meeting_key})
    if len(meetings) < 2:
        return f"roundup: not made ({len(meetings)} meeting(s) done this week; it needs 2)"
    existing = key in state.data["roundups"]
    entry = state.data["roundups"].setdefault(key, {})
    if existing:
        entry.setdefault("attempts", 1)
    entry.setdefault("meetings", [m["key"] for m in meetings])
    entry["folder"] = str(settings.work / f"{key}-roundup")
    line, _ = _attempt_roundup(steps, settings, state, key, entry, meetings, retry=False)
    return line


def _exported(folder: Path) -> list[tuple[Path, dict[str, Any]]]:
    """Read the items this export listed; skip stray folders from any earlier export."""
    try:
        manifest = json.loads((folder / MANIFEST_NAME).read_text(encoding="utf-8"))
        names = sorted(entry["folder"] for entry in manifest["items"])
        items = []
        for name in names:
            item = folder / name
            if item.name != name or item.resolve().parent != folder.resolve():
                raise ValueError("invalid item folder")
            meta = json.loads((item / "item.json").read_text(encoding="utf-8"))
            if not isinstance(meta, dict) or meta.get("status") != "published":
                raise ValueError("item manifest contains an unpublished entry")
            items.append((item, meta))
        return items
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise StepFailed(f"review export is unreadable: {exc}") from exc


def _run_folders(state: State) -> dict[str, dict[str, Any]]:
    """Meeting id -> the run entry, for every meeting and roundup that built an item.

    A meeting does not have to be wholly ``done``: the no-facts branch publishes the story and
    then marks the meeting failed, and that published story must still reach the site. Only an
    entry with a folder, a readable ``recap.json`` and a built item qualifies."""
    by_id: dict[str, dict[str, Any]] = {}
    for entry in [*state.data["meetings"].values(), *state.data["roundups"].values()]:
        folder = entry.get("folder") or ""
        done = entry.get("done", [])
        if not folder or ("article" not in done and "episode" not in done):
            continue
        recap_path = Path(folder) / "recap.json"
        if not recap_path.is_file():
            continue
        try:
            recap = json.loads(recap_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(recap, dict):
            continue
        transcript = recap_path.with_name("transcript.json")
        if transcript.is_file():
            # A failed meeting can leave a half-written transcript.json. It is skipped, not
            # allowed to end the publish before the site is built.
            try:
                meeting_id = str(json.loads(transcript.read_text(encoding="utf-8"))["video_id"])
            except (OSError, ValueError, KeyError, TypeError):
                continue
        else:
            meeting_id = f"roundup {recap.get('meeting_date', '')}"
        by_id[meeting_id] = entry
    return by_id


def _desk_script(
    folder: Path, entry: dict[str, Any], item: Path, meta: dict[str, Any]
) -> tuple[Path, Path, Path]:
    """The script to speak, its JSON and the audio folder for a published episode.

    The desk's script is the one published. When a redraft or an edit changed it from the run's,
    it is written to its own folder and spoken from there, so the old audio is not used."""
    run_txt = Path(entry.get("script_txt") or folder / "script.txt")
    run_json = Path(entry.get("script_json") or folder / "script.json")
    desk_txt = item / "script.txt"
    if not desk_txt.is_file():
        return run_txt, run_json, folder / "audio"
    words = desk_txt.read_text(encoding="utf-8")
    try:
        lines = parse_txt(words)
    except ScriptFormatError as exc:
        raise StepFailed(f"the desk's script cannot be spoken: {exc}") from exc
    if run_txt.is_file() and run_json.is_file():
        try:
            if parse_txt(run_txt.read_text(encoding="utf-8")) == lines and render_txt(
                load_script(run_json)
            ) == render_txt(lines):
                return run_txt, run_json, folder / "audio"
        except (OSError, ValueError):
            pass  # Rebuild from the checked, published export when the draft is unusable.
    key = str(meta.get("content_hash") or hashlib.sha256(words.encode()).hexdigest())[:12]
    desk = folder / f"desk-{key}"
    desk.mkdir(exist_ok=True)
    save_script(lines, desk / "script.txt", desk / "script.json")
    return desk / "script.txt", desk / "script.json", desk / "audio"


def _needs_new_id(built: dict[str, str], ids: dict[str, str], meeting_id: str) -> bool:
    """Whether a built episode's file must be built again to sit at its planned id.

    True when the plan gives the meeting another id, and when its file's name is shared with a
    meeting the plan now names differently: that one file can hold only one of the two episodes."""
    name = built.get(meeting_id)
    if name is None:
        return False
    # A file written under an id the site refuses (longer than the limit) is built again and
    # fitted by the assemble or story step, even when nothing on the desk changed.
    if len(name) > SLUG_MAX_LENGTH:
        return True
    planned = ids.get(meeting_id, name)
    if planned != name:
        return True
    return any(
        other != meeting_id and other_name == name and ids.get(other, other_name) != name
        for other, other_name in built.items()
    )


def _story_ids(items: list[tuple[Path, dict[str, Any]]], site: Site) -> dict[str, str]:
    """Meeting id -> the page id its published story has on the site now."""
    ids: dict[str, str] = {}
    for _path, meta in items:
        meeting_id = str(meta.get("meeting_id") or "")
        file = site.episodes / STORIES_DIR / f"{slug(meeting_id)}.json"
        if meta.get("kind") == "article" and meta.get("status") == "published" and file.is_file():
            ids[meeting_id] = _file_id(file)
    return ids


def _same_day_ids(
    items: list[tuple[Path, dict[str, Any]]],
    runs: dict[str, dict[str, Any]],
    built: dict[str, str],
    city_slug: str,
) -> dict[str, str]:
    """Meeting id -> the id its episode and story get, for a day that holds two meetings.

    ``episode_slug`` names a meeting by its date, city and body. A body that meets twice on one
    day (Longmont's Board of Education, Nov 11 2026: a Regular Meeting and a Study Session) would
    give both meetings one id, and the site would refuse it. The second meeting's id takes the
    session kind its title names: "2026-11-11-longmont-board-of-education-study-session".

    Only a day whose meetings have different titles is split. Two videos of one meeting carry
    one title and keep one id, so the one-copy guard still treats them as one meeting.

    The meeting that keeps the plain id is the one already built (the state's ``built`` map says
    which file each meeting's episode went to), else the first by video id: the same answer on
    every run, whatever order the desk lists them in. An id a meeting already has is kept, so a
    later run does not move a page that is already on the site, also while the other meeting is
    off the desk. A published meeting whose run cannot be read now keeps its page too: no other
    meeting may take that id."""
    found: dict[str, list[tuple[str, str, str]]] = {}
    #: The ids of published meetings that are not placed below.
    unplaced = {
        meeting_id: built[meeting_id]
        for _path, meta in items
        if meta.get("status") == "published"
        and (meeting_id := str(meta.get("meeting_id") or "")) in built
    }
    for _path, meta in items:
        if meta.get("kind") not in ("episode", "article") or meta.get("status") != "published":
            continue
        meeting_id = str(meta.get("meeting_id") or "")
        if not meeting_id or meeting_id.startswith("roundup "):
            continue
        entry = runs.get(meeting_id)
        if entry is None:
            continue
        folder = Path(entry["folder"])
        recap_path = folder / "recap.json"
        if not recap_path.is_file():
            continue
        try:
            recap = json.loads(recap_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(recap, dict):
            continue
        title = str(entry.get("title") or "")
        if not title:
            try:
                data = json.loads((folder / "transcript.json").read_text(encoding="utf-8"))
                title = str(data.get("title") or "")
            except (OSError, ValueError, AttributeError):
                title = ""
        try:
            base = meeting_slug(
                str(recap.get("meeting_date") or ""),
                str(recap.get("body") or ""),
                str(recap.get("video_id") or meeting_id),
                city_slug,
            )
        except ValueError:
            continue
        unplaced.pop(meeting_id, None)
        found.setdefault(base, []).append(
            (
                meeting_id,
                title,
                meeting_suffix(title, str(recap.get("body") or ""), meeting_id, city_slug),
            )
        )

    plan: dict[str, str] = {}
    reserved = set(unplaced.values())
    for base, meetings in found.items():
        meetings.sort(key=lambda m: m[0])
        # One title is one meeting, however many videos it was uploaded as.
        by_title: dict[str, list[tuple[str, str, str]]] = {}
        for meeting in meetings:
            key = " ".join(meeting[1].lower().split())
            by_title.setdefault(key, []).append(meeting)
        alone = len(by_title) < 2
        one_per_meeting = [members[0] for members in by_title.values()]
        one_per_meeting.sort(key=lambda m: m[0])
        wanted: dict[str, str] = {}
        for meeting_id, _title, suffix in one_per_meeting:
            name = built.get(meeting_id)
            # Keep the page the site already has, unless the site refuses its id. Both meetings
            # of a day built under one id before this fix: only the first by video id keeps it,
            # the other moves aside.
            if (
                name is not None
                and len(name) <= SLUG_MAX_LENGTH
                and name in _names_for(base, suffix, meeting_id)
                and name not in wanted.values()
            ):
                wanted[meeting_id] = name
        for meeting_id, _title, suffix in one_per_meeting:
            if meeting_id in wanted:
                continue
            # The last name is for two titles whose words came out the same.
            taken = reserved | set(wanted.values())
            names = _names_for(base, suffix, meeting_id)
            wanted[meeting_id] = next((name for name in names if name not in taken), names[-1])
        if alone and set(wanted.values()) == {base}:
            continue  # the name it gets anyway
        for members in by_title.values():
            name = wanted[members[0][0]]
            for meeting_id, _title, _suffix in members:
                plan[meeting_id] = name
    return plan


def _names_for(base: str, suffix: str, meeting_id: str) -> list[str]:
    """The page ids a meeting can have, the first choice first."""
    by_video = meeting_suffix("", "", meeting_id)
    names = (base, f"{base}-{suffix}", f"{base}-{by_video}")
    return [fit_episode_id(name, meeting_id) for name in names]


def _publish_stories(
    steps: Steps,
    site: Site,
    state: State,
    items: list[tuple[Path, dict[str, Any]]],
    runs: dict[str, dict[str, Any]],
    published: str,
    ids: dict[str, str],
) -> list[tuple[str, bool]]:
    """Write each published story as a stand-alone story file in ``<episodes>/stories``.

    A story is on the site whether or not its meeting has an episode: with an episode the site
    merges them, without one it is a page of its own. A story that is no longer published (held,
    killed or edited since) has its file removed, so it leaves the site on the next build.
    """
    log: list[tuple[str, bool]] = []
    folder = site.episodes / STORIES_DIR
    folder.mkdir(parents=True, exist_ok=True)
    built_from: dict[str, str | None] = state.data.setdefault("stories_from", {})
    wanted: set[str] = set()
    for path, meta in items:
        if meta.get("kind") != "article" or meta.get("status") != "published":
            continue
        meeting_id = str(meta.get("meeting_id"))
        if meeting_id.startswith("roundup "):
            # A roundup has no meeting of its own: its story is rendered on the roundup page.
            if meeting_id not in state.data["built"]:
                line = "the story is not on the site: it waits for its episode, whose page it is on"
                log.append((f"{meeting_id}: {line}", False))
            continue
        name = f"{slug(meeting_id)}.json"
        wanted.add(name)
        out = folder / name
        current_id = _file_id(out) if out.is_file() else ""
        if (
            out.is_file()
            and built_from.get(meeting_id) == meta.get("content_hash")
            # A file under an id the site refuses is written again and fitted by the story step.
            and len(current_id) <= SLUG_MAX_LENGTH
            and (meeting_id not in ids or current_id == ids[meeting_id])
        ):
            log += _refresh_names(steps, out, runs.get(meeting_id), meeting_id)
            continue
        entry = runs.get(meeting_id)
        if entry is None:
            log.append(
                (f"{meeting_id}: story published, but no run of it is in this work folder", False)
            )
            continue
        argv = [
            "story",
            "--article", str(path),
            "--meeting", str(entry["folder"]),
            "--city", site.slug,
            "--published", published,
            "--out", str(out),
        ]  # fmt: skip
        if meeting_id in ids:
            argv += ["--slug", ids[meeting_id]]
        try:
            _call(steps.episode, argv, "episode story")
        except StepFailed as exc:
            log.append((f"{meeting_id}: {exc}", True))
            continue
        built_from[meeting_id] = meta.get("content_hash")
        state.save()
        log.append((f"{meeting_id}: built story {name}", False))
    log += _drop_twice_published(folder, wanted, state.data.get("built", {}))
    for old in folder.glob("*.json"):
        if old.name not in wanted:
            old.unlink()
            _open_withdrawal(state)
            log.append((f"{old.stem}: story is no longer published; removed from the site", False))
    return log


def _refresh_names(
    steps: Steps, site_file: Path, entry: dict[str, Any] | None, meeting_id: str
) -> list[tuple[str, bool]]:
    """Bring a built file's name fixes up to the current code and records. The file is built
    again only when its desk item changes, so without this a better name match never reached
    a meeting already on the site."""
    if entry is None:
        return []
    argv = ["names", "--file", str(site_file), "--meeting", str(entry["folder"])]
    try:
        _call(steps.episode, argv, "episode names")
    except StepFailed as exc:
        return [(f"{meeting_id}: {exc}", True)]
    return []


def _rebase_media(site_file: Path, media: Path, media_base_url: str) -> list[tuple[str, bool]]:
    """Move a built episode's media links to the city's current media address. The episode is
    built again only when its desk content changes, so a Website step that changes the media
    address never reached an episode already on the site, and the feed and its pages kept
    pointing at the old one. A link moves only to a file the media folder holds."""
    try:
        data = json.loads(site_file.read_text(encoding="utf-8"))
    except (OSError, *GARBLED):
        return []
    if not isinstance(data, dict):
        return []
    base = media_base_url.rstrip("/")
    spots: list[tuple[dict[str, Any], str]] = []
    audio = data.get("audio")
    if isinstance(audio, dict):
        spots.append((audio, "url"))
    spots.append((data, "chapters_url"))
    spots.append((data, "vtt_url"))
    changed = False
    for holder, key in spots:
        url = holder.get(key)
        if not isinstance(url, str) or not url:
            continue
        name = PurePosixPath(urlparse(url).path).name
        want = f"{base}/{name}"
        if url == want:
            continue
        if (media / name).is_file():
            holder[key] = want
            changed = True
    if not changed:
        return []
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    site_file.write_text(text, encoding="utf-8", newline="\n")
    return [(f"{data.get('id')}: media links moved to {base}", False)]


def _file_id(path: Path) -> str:
    """The ``id`` a built site file carries, or "" when it is missing or unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, *GARBLED):
        return ""
    return str(data.get("id") or "") if isinstance(data, dict) else ""


def _episode_video(path: Path) -> str:
    """The video a built episode file came from: its ``video_url`` (a YouTube watch link or the
    meeting's own MP4), else its ``media_url``. Empty when the file or address is missing."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, *GARBLED):
        return ""
    if not isinstance(data, dict):
        return ""
    return str(data.get("video_url") or data.get("media_url") or "")


def _story_video(data: dict[str, Any]) -> str:
    """The video a built story file came from, the same address shape as an episode's."""
    return str(data.get("video_url") or data.get("media_url") or "")


def media_names(name: str) -> tuple[str, str, str]:
    """Every media file an episode called ``name`` has, and no other episode's."""
    return f"{name}.mp3", f"{name}-chapters.json", f"{name}.vtt"


def drop_media(media: Path, name: str) -> None:
    """Remove one episode's files from the media folder. The run folder keeps its audio."""
    for file in media_names(name):
        (media / file).unlink(missing_ok=True)


def _withdraw_page(site: Site, state: State, name: str, keep_media: bool) -> None:
    """Remove one episode's page file, and put its media on the ``media_off`` list."""
    (site.episodes / f"{name}.json").unlink(missing_ok=True)
    if not keep_media:
        drop_media(site.media, name)
    if name not in state.data["media_off"]:
        state.data["media_off"].append(name)


def _drop_old_names(
    site: Site, state: State, before: dict[str, str], keep_media: bool
) -> list[tuple[str, bool]]:
    """Remove the files under the name an episode had before this run built it under another.

    Left there, the old page would stay online beside the new one, and a later kill would not
    know it. An old name past the site's length limit would also fail the whole build. A name
    another meeting uses now is that meeting's page and stays."""
    log: list[tuple[str, bool]] = []
    built: dict[str, str] = state.data["built"]
    in_use = set(built.values())
    for meeting_id, name in built.items():
        old = before.get(meeting_id, name)
        if old in in_use:
            continue
        _withdraw_page(site, state, old, keep_media)
        if len(old) > SLUG_MAX_LENGTH:
            log.append((f"episode id {old} is too long for the site; removed its old files", False))
        else:
            log.append((f"{meeting_id}: now called {name}; removed its old page {old}", False))
    state.save()
    return log


def _meeting_videos(state: State, meeting_ids: Iterable[str]) -> set[str]:
    """The video addresses the pages of these meetings carry, read from their run folders."""
    runs = _run_folders(state)
    videos: set[str] = set()
    for meeting_id in meeting_ids:
        folder = (runs.get(meeting_id) or {}).get("folder")
        if folder is None:
            continue
        try:
            data = json.loads((Path(folder) / "transcript.json").read_text(encoding="utf-8"))
        except (OSError, *GARBLED):
            continue  # a roundup, or a brief from documents: it has no video
        if isinstance(data, dict):
            videos.add(meeting_video(data))
    return videos - {""}


def pages_left(state: State, site: Site, kind: str, meeting_id: str) -> list[str]:
    """The pages of the built site that still show an item the desk withdrew.

    This looks at what was built, not at what the state says, and at every name the meeting ever
    had. Another published meeting may use the same page name (two videos of one meeting): that
    page is this meeting's only while it still holds this meeting's video."""
    videos = _meeting_videos(state, [meeting_id])
    if kind == "article":
        section, sources = STORIES_DIR, site.episodes / STORIES_DIR
        others = {file.stem: file for file in sources.glob("*.json")}
        others.pop(slug(meeting_id), None)
        taken = {_episode_id(file) for file in others.values()}
    else:
        section, sources = "episodes", site.episodes
        built = state.data.get("built", {})
        taken = {name for other, name in built.items() if other != meeting_id}
        videos -= _meeting_videos(state, set(built) - {meeting_id})
    names = set(state.data.get("names", {}).get(meeting_id, []))
    left = []
    for page in sorted((site.out / section).glob("*/index.html")):
        name = page.parent.name
        video = _episode_video(sources / f"{name}.json") if kind == "episode" else ""
        if (video and video in videos) or (name in names and name not in taken):
            left.append(f"{section}/{name}")
    return left


def site_items(state: State, site: Site, store: ReviewStore) -> dict[str, str]:
    """Every item in the site as built now, with the hash of its desk text, or "" for a page that
    is still there though its item was withdrawn (``weekly/on_site.py``)."""
    built = state.data.get("built", {})
    found = [("episode", meeting_id) for meeting_id in built]
    found += [("article", m) for m in (*state.data.get("stories_from", {}), *built)]
    texts = {on_site_key(*item): in_build(state, site, *item) for item in found}
    items = {name: text for name, text in texts.items() if text is not None}
    for change in store.open_site_changes():
        item = store.get_item(change.item_id)
        if (
            item is not None
            and item.status != "published"
            and pages_left(state, site, item.kind, item.meeting_id)
        ):
            items.setdefault(on_site_key(item.kind, item.meeting_id), "")
    return items


def _episode_id(path: Path) -> str:
    try:
        return str(json.loads(path.read_text(encoding="utf-8"))["id"])
    except (OSError, *GARBLED, KeyError, TypeError):
        return ""


def _drop_twice_published(
    folder: Path, wanted: set[str], built: dict[str, str]
) -> list[tuple[str, bool]]:
    """Keep one story per story id. Two published videos of one meeting (a city that uploads
    the same session twice) give the same id, and the site refuses a story id used twice, so
    one file is left off the site and the editor is told to kill one copy on the desk.

    The one kept is the story of the video the episode file on the site was built from: the
    episode and its story carry the same ``video_url`` (a YouTube link or the meeting's own
    MP4). The file is read after the episodes are written, so it is the episode this run left,
    or the one built in an earlier run. Without a matching address the state's ``built`` map is
    tried (meeting id -> episode name; an episode and its story share the id), and without an
    episode the first file by name is kept, as before."""
    log: list[tuple[str, bool]] = []
    by_id: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for name in sorted(wanted):
        path = folder / name
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, *GARBLED, AttributeError):
            continue  # a missing or broken file is reported by the site build
        if not isinstance(data, dict) or not isinstance(data.get("id"), str):
            continue
        by_id.setdefault(data["id"], []).append((name, data))
    for story_id, entries in by_id.items():
        names = [name for name, _ in entries]
        if len(names) < 2:
            continue
        keep = ""
        site_video = _episode_video(folder.parent / f"{story_id}.json")
        if site_video:
            keep = next((name for name, data in entries if _story_video(data) == site_video), "")
        if not keep:
            from_episode = {
                slug(meeting_id) for meeting_id, episode in built.items() if episode == story_id
            }
            keep = next((name for name in names if name.removesuffix(".json") in from_episode), "")
        keep = keep or names[0]
        for name in names:
            if name == keep:
                continue
            (folder / name).unlink()  # built again next run, and left off again until killed
            why = (
                f"{Path(name).stem}: same meeting as {Path(keep).stem} (story {story_id}); "
                "left off the site so it is not published twice. Kill one copy on the desk"
            )
            log.append((why, True))
    return log


def _drop_unpublished_episodes(
    site: Site,
    state: State,
    items: list[tuple[Path, dict[str, Any]]],
    *,
    keep_media: bool = False,
    withdrawn: frozenset[str] = frozenset(),
) -> list[tuple[str, bool]]:
    """Remove the files of each episode this run built whose item is no longer published
    (unpublished, held or killed on the desk), so it leaves the site on the next build. Files
    the run did not build are left alone, except a page of a ``withdrawn`` meeting: that one goes
    whatever its name, because an older version left the old page when an episode was renamed.

    The episode's name goes on the state's ``media_off`` list, for the desk to remove its media
    from where readers get it. ``keep_media`` leaves the local copies for that step too."""
    built: dict[str, str] = state.data.setdefault("built", {})
    built_from: dict[str, str | None] = state.data.setdefault("built_from", {})
    published = {
        str(meta.get("meeting_id"))
        for _, meta in items
        if meta.get("kind") == "episode" and meta.get("status") == "published"
    }
    state.data.setdefault("media_off", [])
    keep = {name for meeting_id, name in built.items() if meeting_id in published}
    log: list[tuple[str, bool]] = []
    for meeting_id in [m for m in built if m not in published]:
        name = built.pop(meeting_id)
        built_from.pop(meeting_id, None)
        if name in keep:
            # Two videos of one meeting share the name, and the file may hold the killed one's
            # episode: build the published one again over it. Until that is done, which can wait
            # for audio, the killed one's page and media must not stay up.
            others = [other for other, other_name in built.items() if other_name == name]
            for other in others:
                built_from.pop(other, None)
            shown = _episode_video(site.episodes / f"{name}.json")
            if not shown or shown not in _meeting_videos(state, others):
                _withdraw_page(site, state, name, keep_media)
            log.append((f"{meeting_id}: no longer published; episode {name} is built again", False))
            continue
        _withdraw_page(site, state, name, keep_media)
        log.append((f"{meeting_id}: no longer published; episode {name} removed", False))
    gone = withdrawn - published
    names = {
        name for meeting_id in gone for name in state.data.get("names", {}).get(meeting_id, [])
    }
    videos = _meeting_videos(state, gone)
    for page in sorted(site.episodes.glob("*.json")) if gone else []:
        if page.stem not in keep and (page.stem in names or _episode_video(page) in videos):
            _withdraw_page(site, state, page.stem, keep_media)
            log.append((f"{page.stem}: another page of a withdrawn episode; removed", False))
    if log:
        _open_withdrawal(state)
    state.save()
    return log


def _drop_unpublished_stories(
    site: Site, state: State, published: set[str]
) -> list[tuple[str, bool]]:
    """Take a story that is no longer published out of its episode's file.

    An episode file keeps the copy of the story it was built with, so a story killed on its own
    stayed on the episode's page. ``published`` is the meeting ids of
    the stories the desk has published."""
    log: list[tuple[str, bool]] = []
    for meeting_id, name in state.data["built"].items():
        path = site.episodes / f"{name}.json"
        if meeting_id in published or not path.is_file():
            continue
        # The page can still show a story whose copy is in a file too damaged to read.
        if (
            not _take_story_out(state, path, meeting_id)
            and state.data["story_from"].pop(meeting_id, None) is None
        ):
            continue
        log.append((f"{meeting_id}: story is no longer published; taken out of {name}", False))
    if log:
        _open_withdrawal(state)
        state.save()
    return log


def _take_story_out(state: State, path: Path, meeting_id: str) -> bool:
    """Remove the copy of its story from an episode's file. Whether it had one. A damaged file has
    none to remove: the site cannot use it either."""
    try:
        episode = json.loads(path.read_text(encoding="utf-8"))
    except GARBLED:
        return False
    except OSError as exc:
        raise StepFailed(f"{path.name} cannot be read now, so its story stays: {exc}") from exc
    if not isinstance(episode, dict) or not episode.pop("article", None):
        return False
    text = json.dumps(episode, indent=2, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")
    state.data["story_from"].pop(meeting_id, None)
    if meeting_id.startswith("roundup ") and meeting_id not in state.data["story_missing"]:
        # A roundup's story has no file of its own, so publishing it again must add it here.
        state.data["story_missing"].append(meeting_id)
    return True


def _carries_story(path: Path) -> bool:
    """Whether a built episode's file has a copy of its story."""
    try:
        return bool(json.loads(path.read_text(encoding="utf-8")).get("article"))
    except (OSError, *GARBLED, AttributeError):
        return False


def _roundup_story_changed(state: State, built_file: Path, story: dict[str, Any]) -> bool:
    """True when a roundup's episode carries an older text of its story than the desk's.

    A meeting's story reaches its page through its own file; a roundup's only through here. An
    episode built before ``story_from`` was kept is compared by time instead."""
    meeting_id = str(story["meeting_id"])
    if not meeting_id.startswith("roundup "):
        return False
    carried = state.data["story_from"].get(meeting_id)
    if carried is not None:
        return carried != story.get("content_hash")
    try:
        built = json.loads(built_file.read_text(encoding="utf-8"))["published"]
        return datetime.fromisoformat(story["published_at"]) > datetime.fromisoformat(built)
    except (OSError, *GARBLED, KeyError, TypeError):
        return False


def _published_time(copies: Iterable[Path], otherwise: str) -> str:
    """When a built episode was first published, from the first of its files that says so, so
    building it again does not re-date it. A date the site cannot use is not kept."""
    for path in copies:
        try:
            published = json.loads(path.read_text(encoding="utf-8"))["published"]
            if datetime.fromisoformat(published).tzinfo is not None:
                return str(published)
        except (OSError, *GARBLED, KeyError, TypeError):
            continue
    return otherwise


def in_build(state: State, site: Site, kind: str, meeting_id: str) -> str | None:
    """The hash of the desk text the last site build used for an item, or None when the item is
    not in the build. A story with no file of its own can still be on its episode's page: "" when
    that copy is there and its text is not known."""
    data = state.data
    if (
        kind == "article"
        and not meeting_id.startswith("roundup ")
        and (site.episodes / STORIES_DIR / f"{slug(meeting_id)}.json").is_file()
    ):
        return data.get("stories_from", {}).get(meeting_id)
    name = data.get("built", {}).get(meeting_id)
    if name is None or not (site.episodes / f"{name}.json").is_file():
        return None
    if kind == "episode":
        lost = meeting_id in data.get("lost_episodes", [])
        return None if lost else data.get("built_from", {}).get(meeting_id)
    if not _carries_story(site.episodes / f"{name}.json"):
        return None
    return data.get("story_from", {}).get(meeting_id) or ""


def _keep_built(
    steps: Steps, site: Site, built_file: Path, entry: dict[str, Any] | None, meeting_id: str
) -> list[tuple[str, bool]]:
    """An episode that stays as built: only its name fixes and media links are brought up."""
    log = _refresh_names(steps, built_file, entry, meeting_id)
    return log + _rebase_media(built_file, site.media, site.media_base_url)


def _story_gate(
    settings: Settings, items: list[tuple[Path, dict[str, Any]]]
) -> tuple[frozenset[str], dict[str, str]]:
    """The published episodes whose own story is killed, and why each other one is not built now:
    its story waits for a person, or is not the text its script was made from. A script made from
    a recap (a roundup's, or an older one) has no story to compare."""
    killed: set[str] = set()
    waits: dict[str, str] = {}
    if not Path(settings.db).is_file():
        return frozenset(), waits
    with ReviewStore(settings.db) as store:
        for _path, meta in items:
            meeting_id = str(meta.get("meeting_id"))
            episode = store.item_for(meeting_id, "episode")
            if meta.get("kind") != "episode" or episode is None:
                continue
            made_from = store.script_story(episode.id)
            if not made_from:
                continue
            story = store.item_for(meeting_id, "article")
            status = "missing" if story is None else story.status
            if status == "killed":
                killed.add(meeting_id)
            elif story is None or status != "published":
                waits[meeting_id] = STORY_WAITS_LINE.format(status)
            elif story.content_hash != made_from:
                waits[meeting_id] = STORY_CHANGED_LINE.format(meeting_id)
    return frozenset(killed), waits


def publish(
    steps: Steps, settings: Settings, state: State, published: str
) -> list[tuple[str, bool]]:
    """Export the desk, build each published episode not built yet, and build the site.

    Returns the log lines, each with whether it is a failure."""
    site = settings.site
    assert site is not None
    log: list[tuple[str, bool]] = []
    exported = settings.work / "exported"
    export_code = steps.review(["export", "--db", str(settings.db), "--out", str(exported)])
    if export_code == EXPORT_INTEGRITY_EXIT:
        log.append(
            ("review export: published items failed verification; see item errors above", True)
        )
    elif export_code:
        raise StepFailed("review export failed")
    items = _exported(exported)
    killed, waits = _story_gate(settings, items)
    # An episode goes with its story: it leaves the site as one killed itself does.
    items = [
        (path, meta)
        for path, meta in items
        if meta.get("kind") != "episode" or str(meta.get("meeting_id")) not in killed
    ]
    log += [(f"{meeting_id}: {STORY_KILLED_LINE}", False) for meeting_id in sorted(killed)]
    #: Published episodes that are not built on purpose, so the desk does not call them missing.
    state.data["not_built"] = sorted({*killed, *waits})
    published_stories = [
        (path, meta)
        for path, meta in items
        if meta.get("kind") == "article" and meta.get("status") == "published"
    ]
    stories = {meta["meeting_id"]: meta for _, meta in published_stories}
    runs = _run_folders(state)
    #: The same, with the folder each episode was made in (:func:`_episode_run`).
    episode_runs = {
        meeting_id: {**entry, "folder": entry.get("episode_folder") or entry["folder"]}
        for meeting_id, entry in runs.items()
    }
    #: The story each episode is assembled with. One from a later run than its episode rests on
    #: that run's claims, so it reaches the episode's page through its own file only.
    articles = {
        meta["meeting_id"]: path
        for path, meta in published_stories
        if "episode_folder" not in runs.get(meta["meeting_id"], {})
    }
    built: dict[str, str] = state.data.setdefault("built", {})
    #: The desk content each built episode was built from, so a redraft is built again.
    built_from: dict[str, str | None] = state.data.setdefault("built_from", {})
    #: Meetings whose episode file the last site build could not use.
    state.data.setdefault("lost_episodes", [])
    _settle_withdrawal(site, state)
    #: Meetings whose episode went on the site without its published story, because assemble
    #: failed with it. Every run tries the story again until one attaches it.
    story_missing: list[str] = state.data.setdefault("story_missing", [])
    #: The desk text of the story each built episode carries.
    story_from: dict[str, str | None] = state.data.setdefault("story_from", {})
    missing_why = (
        "the episode is on the site without its story, because the step that adds the story failed"
    )
    old_story_why = (
        "the episode's page still shows the old version of its story, because the step that adds "
        "the new one failed"
    )
    site.episodes.mkdir(parents=True, exist_ok=True)
    site.media.mkdir(parents=True, exist_ok=True)
    # The site build reads city.json from the episodes folder, so the run keeps the city
    # folder's copy there and an edit to the city settings reaches the site on the next build.
    city_file = settings.city / CITY_FILE
    if city_file.is_file():
        shutil.copyfile(city_file, site.episodes / CITY_FILE)
    #: Every name each episode was ever built under, so no old page is forgotten.
    names: dict[str, list[str]] = state.data.setdefault("names", {})
    for meeting_id, name in built.items():
        if name not in names.setdefault(meeting_id, []):
            names[meeting_id].append(name)
    _keep_pages(site, state)
    log += _drop_unpublished_episodes(
        site,
        state,
        items,
        keep_media=settings.media_after_deploy,
        withdrawn=settings.withdrawn | killed,
    )
    log += _drop_unpublished_stories(site, state, set(stories))
    # The city's voices, when the run was given a voices.json: they fill in engine flags not
    # given, and their audio part is the file the audio command reads.
    spoken: voices.Voices | None = None
    audio_config: Path | None = None
    if site.voices is not None:
        try:
            spoken = voices.load_file(site.voices)
            audio_config = voices.write_audio_config(settings.work / "audio-config.json", spoken)
        except (voices.VoicesError, OSError) as exc:
            raise StepFailed(f"voices: {exc}") from exc
    ids = _same_day_ids(items, runs, {**_story_ids(items, site), **built}, site.slug)
    before = dict(built)
    for path, meta in items:
        meeting_id = str(meta.get("meeting_id"))
        if meta.get("kind") != "episode":
            continue
        built_file = site.episodes / f"{built.get(meeting_id)}.json"
        if meeting_id in waits:
            log.append((f"{meeting_id}: {waits[meeting_id]}", False))
            if built_file.is_file():
                log += _keep_built(
                    steps, site, built_file, episode_runs.get(meeting_id), meeting_id
                )
            continue
        same_text = (
            meeting_id in built
            and built_from.get(meeting_id) == meta.get("content_hash")
            # A file shared with another meeting of the day may hold that meeting, and a file
            # under the old id must move to its own: both are built again.
            and not _needs_new_id(built, ids, meeting_id)
            and built_file.is_file()
        )
        # A file the site cannot use, or could not last time, is built again from the same text.
        unchanged = (
            same_text
            and meeting_id not in state.data["lost_episodes"]
            and usable_episode(built_file)
        )
        story_wanted = meeting_id in articles and (
            meeting_id in story_missing
            or _roundup_story_changed(state, built_file, stories[meeting_id])
        )
        if unchanged and not story_wanted:
            log += _keep_built(steps, site, built_file, episode_runs.get(meeting_id), meeting_id)
            continue
        entry = episode_runs.get(meeting_id)
        if entry is None:
            if unchanged:
                why = old_story_why if _carries_story(built_file) else missing_why
                log.append((f"{meeting_id}: {why}", True))
                log += _keep_built(steps, site, built_file, None, meeting_id)
            else:
                why = "published, but no run of it is in this work folder"
                log.append((f"{meeting_id}: {why}", False))
            continue
        folder = Path(entry["folder"])
        try:
            script_txt, script_json, audio = _desk_script(folder, entry, path, meta)
            if not audio_ready(audio):
                if settings.worker is not None:
                    # The worker's .done marker means its three files are a finished render;
                    # the cloud does not probe or re-render what the PC sent.
                    words = script_txt.read_text(encoding="utf-8")
                    key = audio_key(words, site.audio_engine)
                    inbox = WorkerFolder(settings.worker)
                    if not inbox.copy_into(AUDIO, key, audio):
                        inbox.want_audio(key, words, site.audio_engine)
                        log.append(
                            (f"{meeting_id}: waiting for its audio from the PC worker", False)
                        )
                        continue
                elif not settings.make_audio:
                    log.append((f"{meeting_id}: {AUDIO_LATER}", False))
                    continue
                else:
                    engine_name = site.audio_engine or (spoken.engine if spoken else "")
                    fallback = site.audio_fallback_engine or (
                        spoken.fallback_engine if spoken else ""
                    )
                    engine = ["--engine", engine_name] if engine_name else []
                    if fallback:
                        engine += ["--fallback-engine", fallback]
                    config = ["--config", str(audio_config)] if audio_config is not None else []
                    _call(
                        steps.audio,
                        [str(script_txt), "--out", str(audio), *engine, *config],
                        "audio",
                    )
            out = folder / "episode.json"
            first = _published_time((built_file, out), published) if same_text else published
            argv = [
                "assemble",
                "--item", str(path),
                "--meeting", str(folder),
                "--script", str(script_json),
                "--audio", str(audio),
                "--media-base-url", site.media_base_url,
                "--city", site.slug,
                "--published", first,
                "--out", str(out),
            ]  # fmt: skip
            if meeting_id in ids:
                argv += ["--slug", ids[meeting_id]]
            story = ["--article", str(articles[meeting_id])] if meeting_id in articles else []
            story_left_out = False
            try:
                _call(steps.episode, [*argv, *story], "episode assemble")
            except StepFailed:
                # An episode already on the site without its story is left alone: building it
                # again would only move its publish date.
                if not story or unchanged:
                    raise
                # Lafayette, Dec 24 2026: an editor published a roundup story that fails the
                # check, assemble refused it, and the finished audio never reached the site.
                # A person's Publish now has the last word on that check, but a story can still be
                # refused, so the audio goes on without it.
                _call(steps.episode, argv, "episode assemble")
                story_left_out = True
            episode = json.loads(out.read_text(encoding="utf-8"))
            name = episode["id"]
            # Its name is saved and its media copied before the page file: a page is never on the
            # site without its audio, or unknown to a later kill.
            if name not in names.setdefault(meeting_id, []):
                names[meeting_id].append(name)
                state.save()
            for source, target in (
                ("episode.mp3", f"{name}.mp3"),
                ("chapters.json", f"{name}-chapters.json"),
                ("transcript.vtt", f"{name}.vtt"),
            ):
                shutil.copyfile(audio / source, site.media / target)
            shutil.copyfile(out, site.episodes / f"{name}.json")
        except (StepFailed, OSError) as exc:
            # One item's bad audio or missing file is logged; the other items and the site
            # build still run.
            if unchanged:  # only the story was being tried again
                why = old_story_why if _carries_story(built_file) else missing_why
                log.append((f"{meeting_id}: {why}", True))
                log += _keep_built(steps, site, built_file, entry, meeting_id)
            else:
                log.append((f"{meeting_id}: {exc}", True))
            continue
        built[meeting_id] = name
        built_from[meeting_id] = meta.get("content_hash")
        if name in state.data["media_off"]:
            state.data["media_off"].remove(name)
        if story and not story_left_out:
            story_from[meeting_id] = stories[meeting_id].get("content_hash")
        else:
            story_from.pop(meeting_id, None)
        if story_left_out and meeting_id not in story_missing:
            story_missing.append(meeting_id)
        elif story and not story_left_out and meeting_id in story_missing:
            story_missing.remove(meeting_id)
        state.save()
        log.append((f"{meeting_id}: built episode {name}", False))
        if story_left_out:
            log.append((f"{meeting_id}: {missing_why}", True))
    log.extend(_drop_old_names(site, state, before, settings.media_after_deploy))
    log.extend(_publish_stories(steps, site, state, items, runs, published, ids))
    if (
        not is_site_output(site.out)
        and not any((site.episodes / STORIES_DIR).glob("*.json"))
        and not any(p.name not in (CITY_FILE, ROSTER_FILE) for p in site.episodes.glob("*.json"))
    ):
        # Skip an initial empty site. An existing site needs a fresh build to withdraw old URLs.
        log.append(
            ("site: not built: no episode is published yet; approve items on the desk", False)
        )
        return log
    left_out = settings.work / LEFT_OUT_NAME
    left_out.unlink(missing_ok=True)
    argv = ["build", "--episodes", str(site.episodes), "--out", str(site.out), "--stills"]
    argv += ["--base-url", site.base_url, "--publisher-db", str(settings.db)]
    if state.data["withdrawing"]:
        argv.append("--allow-empty")
    past_pages = settings.work / PAST_PAGES_NAME
    past_pages.write_text(json.dumps(_past_pages(state)), encoding="utf-8")
    argv += ["--past-pages", str(past_pages)]
    if moved := _episode_stories(site, state):
        episode_stories = settings.work / EPISODE_STORIES_NAME
        episode_stories.write_text(json.dumps(moved), encoding="utf-8")
        argv += ["--episode-stories", str(episode_stories)]
    state.save()
    try:
        _call(steps.site, [*argv, "--left-out", str(left_out)], "site build")
    except StepFailed as exc:
        said = _left_out(left_out)
        if not said:
            raise
        log += _name_lost_episodes(site, state, said, kept=True)
        state.save()
        why = "; ".join(f"{name}: {why}" for name, why in said.items())
        message = f"not built, so it stays as it was: no file can be used: {why}"
        raise SiteKept(message, log) from exc
    _keep_pages(site, state)
    state.data["withdrawal_built"] = datetime.now().astimezone().isoformat()
    log.append((f"site: built into {site.out}", False))
    return log + _drop_left_out(site, state, items, left_out)


def _keep_pages(site: Site, state: State) -> None:
    """Keep the path of every page the site ever had, the ones it has now last. Called before a
    build clears the last one's folder, and after each build that worked.

    An episode killed before this was kept is only in ``names``."""
    now = {
        f"/{page.parent.relative_to(site.out).as_posix()}/"
        for page in site.out.glob("*/**/index.html")
    }
    kept: list[str] = state.data.get("pages", [])
    known = {*kept, *now}
    for name in dict.fromkeys(name for names in state.data["names"].values() for name in names):
        if (page := f"/episodes/{name}/") not in known:
            kept = [*kept, page, f"{page}transcript/"]
    state.data["pages"] = [page for page in kept if page not in now] + sorted(now)


def _past_pages(state: State) -> list[str]:
    """Every page the site ever had: episodes and stories first, and of each kind the one that
    was on the site last."""
    items = ("/episodes/", f"/{STORIES_DIR}/")
    newest_first = state.data["pages"][::-1]
    return sorted(newest_first, key=lambda page: not page.startswith(items))


def _episode_stories(site: Site, state: State) -> dict[str, str]:
    """Every name an episode had that is not the id of its meeting's story, and that id. The two
    are the same but for an episode that was renamed. A name that two meetings of one day had is
    left out: it may be the other one's."""
    owners = Counter(name for names in state.data["names"].values() for name in set(names))
    found: dict[str, str] = {}
    for meeting_id, names in state.data["names"].items():
        story_id = _file_id(site.episodes / STORIES_DIR / f"{slug(meeting_id)}.json")
        if story_id:
            found |= {name: story_id for name in names if name != story_id and owners[name] == 1}
    return found


def _left_out(file: Path) -> dict[str, str]:
    """What the site build could not use, by name, and why."""
    return json.loads(file.read_text(encoding="utf-8")) if file.is_file() else {}


def _drop_left_out(
    site: Site, state: State, items: list[tuple[Path, dict[str, Any]]], left_out: Path
) -> list[tuple[str, bool]]:
    """Name each story the site build could not use, and remove its file, or its copy in the
    episode's: the state then says it is not on the site, the desk says why, and the next publish
    builds it again. When the episode's page still shows an older version, the line says that."""
    said = _left_out(left_out)
    log = _name_lost_episodes(site, state, said)
    for _, meta in items:
        meeting_id = str(meta.get("meeting_id"))
        name = f"{STORIES_DIR}/{slug(meeting_id)}.json"
        page = f"{state.data['built'].get(meeting_id)}.json"
        why = said.get(name) or said.get(page)
        if meta.get("kind") != "article" or why is None:
            continue
        (site.episodes / name).unlink(missing_ok=True)
        if page in said:
            _take_story_out(state, site.episodes / page, meeting_id)
        if in_build(state, site, "article", meeting_id) is None:
            line = f"its story is not on the site: {why}"
        else:
            line = (
                "the episode's page still shows the old version of its story, because the site "
                f"could not use the new one: {why}"
            )
        log.append((f"{meeting_id}: {line}", True))
    state.save()
    return log


def _open_withdrawal(state: State) -> None:
    """Something was withdrawn: only a deploy of a build made after this moment takes it off."""
    state.data["withdrawing"] = True
    state.data["withdrawal_built"] = ""


def _settle_withdrawal(site: Site, state: State) -> None:
    """Forget what was withdrawn once a build made after it is online.

    ``withdrawing`` says that something withdrawn can still be on the public site, so the next
    build must be made and deployed even when it has no page. A deploy can fail after the build,
    so only one recorded after ``withdrawal_built`` counts (weekly/on_site.py)."""
    state.data.setdefault("withdrawing", False)
    built = state.data.setdefault("withdrawal_built", "")
    last = deployed(state.data, site.out.parent / "logs")
    if built and last and datetime.fromisoformat(last["at"]) >= datetime.fromisoformat(built):
        state.data["withdrawing"] = False
        # The next withdrawal needs a build of its own.
        state.data["withdrawal_built"] = ""


def _is_deployed(site: Site, state: State) -> bool:
    """Whether this city's site is put online at all: by the desk, or by a script with a log."""
    logs = site.out.parent / "logs"
    return bool(state.data.get("on_site")) or any(logs.glob("*.log"))


def _name_lost_episodes(
    site: Site, state: State, said: Mapping[str, str], *, kept: bool = False
) -> list[tuple[str, bool]]:
    """Name each episode file the site build could not use, as a failure: its page is gone, or
    with ``kept`` it is still the one of an earlier build. The state keeps which ones, so the desk
    says why an episode is not on the site, and the next publish builds the file again. The file
    itself stays, for its publish date, and so that a run that cannot build it again reports it
    again."""
    log: list[tuple[str, bool]] = []
    built: dict[str, str] = state.data["built"]
    lost: list[str] = []
    for key, why in said.items():
        if not key.startswith(EPISODES_KEY):
            continue
        file = key.removeprefix(EPISODES_KEY)
        owners = [meeting_id for meeting_id, name in built.items() if f"{name}.json" == file]
        page = site.out / "episodes" / file.removesuffix(".json") / "index.html"
        is_so = "its episode is not on the site"
        if kept and page.is_file():
            is_so = "its page stays as it was, but its file cannot be used"
        for meeting_id in owners:
            lost.append(meeting_id)
            # The copy of the story on that page went with it.
            _take_story_out(state, site.episodes / file, meeting_id)
            log.append((f"{meeting_id}: {is_so}: {why}", True))
        if not owners:
            log.append((f"{file}: this episode is not on the site: {why}", True))
    state.data["lost_episodes"] = lost
    return log


@dataclass
class Report:
    lines: list[str] = field(default_factory=list)
    failed: int = 0
    #: The lines that are failures.
    problems: list[str] = field(default_factory=list)
    #: True when the site steps got to the end: the site folder holds what is published now.
    site_built: bool = False

    @property
    def audio_waiting(self) -> bool:
        """An episode was left out because its audio is still to be made."""
        return any(line.endswith(AUDIO_LATER) for line in self.lines)

    def add(self, line: str, failed: bool = False) -> None:
        self.lines.append(line)
        self.failed += int(failed)
        if failed:
            self.problems.append(line)


def _can_run(settings: Settings, meeting: Found) -> bool:
    """Whether a run works on the meeting: it has a video, or it gets a document brief."""
    return not meeting.reason or (
        settings.document_briefs and meeting.reason == NO_VIDEO and meeting.documents is not None
    )


def run_week(
    settings: Settings,
    meetings: Sequence[Found],
    last: date,
    steps: Steps | None = None,
    published: str | None = None,
    limit: int | None = None,
    time_budget_s: float | None = DEFAULT_TIME_BUDGET_S,
    clock: Callable[[], float] = time.monotonic,
    parent_check: Callable[[], bool] | None = None,
    late: Sequence[Found] = (),
) -> Report:
    """Run every meeting not done yet, the roundup when ``settings.roundups`` asks for it, and the
    site. One meeting's failure is recorded and the run goes on with the next.

    With ``limit`` only that many of the newest meetings that would be run (no ``reason`` and
    not ``done``) are tried, newest day first. A meeting that ends ``waiting`` or ``not run``
    does not count: the run goes on to the next-newest runnable meeting until ``limit``
    meetings ended done or failed, or none are left. Meetings never tried are left out and not
    recorded in the state. The roundup is skipped, since it would cover meetings not run.

    ``late`` holds the unfinished meetings of earlier runs whose date is before the window
    (:func:`owed_meetings`); they run first. One that used up its days or attempts is given up
    on, with a line that counts as a failure. :func:`choose_runs` gives each meeting one run over
    both lists and what is already done.

    A run starts no new meeting once ``time_budget_s`` seconds have passed (``None`` for no
    budget): the meeting stays "waiting" in the state, and so does every meeting after it, each
    with a line. The roundup and the site build still run. With ``parent_check``, a run whose parent
    task has ended stops at once: the state is saved, and the roundup and the site build are
    skipped."""
    if settings.roundups and not settings.audio:
        raise ValueError(ROUNDUPS_NEED_AUDIO)
    steps = steps or Steps()
    state = State(settings.work / STATE_NAME)
    if limit is None and not settings.redo:
        finish_without_podcast(state, settings, [*late, *meetings])
    report = Report()
    started = clock()
    settled: dict[str, str] = {}
    if not (settings.redo or settings.transcribe_youtube):  # those run the video they name
        late, meetings, settled = choose_runs(
            state.data["meetings"],
            _is_unfinished,
            _attempts,
            late,
            meetings,
            partial(_can_run, settings),
            _city_name(settings.city),
        )
    selected = [*late, *meetings]
    late_keys = {meeting.key for meeting in late}
    redo = set(settings.redo)
    if redo:
        # A redo runs only the meeting(s) named, even when the state says they are done.
        selected = [meeting for meeting in meetings if meeting.video in redo]
        for video in sorted(redo - {meeting.video for meeting in selected}):
            report.add(
                f"redo {video}: no meeting with that video id in this city and date range",
                failed=True,
            )
    elif limit is not None:
        runnable = [
            meeting
            for meeting in meetings
            if not meeting.reason
            and state.data["meetings"].get(meeting.key, {}).get("status") != "done"
            and not _only_podcast_left(settings, state.data["meetings"].get(meeting.key, {}))
        ]
        runnable.sort(key=lambda meeting: meeting.day, reverse=True)
        selected = runnable
    else:
        for key, reason in settled.items():
            entry = state.data["meetings"][key]
            entry.update(status="not run", error=reason)
            report.add(f"{entry['day']} {entry.get('title') or key}: not run: {reason}")
        for meeting in selected:
            if _can_run(settings, meeting) and (
                state.data["meetings"].get(meeting.key, {}).get("status") != "done"
            ):
                _mark_owed(state.meeting(meeting.key), meeting, last)
        # The status page and the desk read these: an old failed roundup or podcast is no
        # problem while off.
        state.data[ROUNDUPS_KEY] = settings.roundups
        state.data[AUDIO_KEY] = settings.audio
        state.save()
    if settings.audio and not state.data.get(AUDIO_KEY):
        # A run of one meeting with a podcast can fail too, and that is told. Only a whole run
        # says podcasts are off.
        state.data[AUDIO_KEY] = True
        state.save()
    counted = 0
    for meeting in selected:
        if limit is not None and counted >= limit:
            break
        entry = state.data["meetings"].get(meeting.key)
        redoing = meeting.video in redo
        # A meeting run before keeps its run, even when it would not be run now: its episode
        # and story are on the desk and are built from that run's folder. A redo runs it again.
        if not redoing and entry is not None and entry.get("status") == "done":
            if meeting.official_record is not None and entry.get("day") != meeting.day.isoformat():
                report.add(
                    f"{meeting.key}: completed run has a different date from its official record",
                    failed=True,
                )
                continue
            entry.update(title=meeting.title, week=last.isoformat())
            report.add(f"{meeting.day} {meeting.title}: done in an earlier run")
            continue
        if meeting.reason and not redoing:
            entry = state.meeting(meeting.key)
            if _can_run(settings, meeting):
                if parent_check is not None and not parent_check():
                    report.add(STOPPED_LINE, failed=True)
                    state.save()
                    return report
                if time_budget_s is not None and clock() - started >= time_budget_s:
                    report.add(
                        f"{meeting.day} {meeting.title}: not started: the run's "
                        f"{time_budget_s / 3600:g}-hour time budget is used; it runs next week"
                    )
                    continue
                _begin(state, entry, meeting, last, meeting.key in late_keys)
                try:
                    _work(
                        state,
                        meeting,
                        entry,
                        partial(run_document_brief, steps, settings, meeting, entry),
                    )
                except BriefSkipped as exc:
                    entry["status"] = "not run"
                    entry["error"] = str(exc)
                    state.save()
                    report.add(f"{meeting.day} {meeting.title}: not run: {exc}")
                    for line in entry.get("documents", []):
                        report.add(f"{meeting.day} {meeting.title}: {line}")
                    continue
                except DocumentsUnreadable as exc:
                    entry["status"] = "not run"
                    entry["error"] = str(exc)
                    state.save()
                    report.add(f"{meeting.day} {meeting.title}: NOTE: not run: {exc}")
                    for line in entry.get("documents", []):
                        report.add(f"{meeting.day} {meeting.title}: {line}")
                    continue
                except StepFailed as exc:
                    counted += 1
                    _record(state, entry, str(exc))
                    report.add(f"{meeting.day} {meeting.title}: brief failed: {exc}", failed=True)
                    for line in entry.get("documents", []):
                        report.add(f"{meeting.day} {meeting.title}: {line}")
                    continue
                counted += 1
                _record(state, entry, "")
                report.add(
                    f"{meeting.day} {meeting.title}: briefed ({brief_label(entry['brief'])})"
                )
                for line in entry.get("documents", []):
                    report.add(f"{meeting.day} {meeting.title}: {line}")
                continue
            if not (_is_unfinished(entry) and meeting.reason in PASSING_REASONS):
                entry.update(status="not run", error=meeting.reason)
            entry.update(
                title=meeting.title,
                body=meeting.body,
                day=meeting.day.isoformat(),
                week=last.isoformat(),
            )
            state.save()
            report.add(f"{meeting.day} {meeting.title}: not run: {meeting.reason}")
            continue
        if parent_check is not None and not parent_check():
            report.add(STOPPED_LINE, failed=True)
            state.save()
            return report
        if time_budget_s is not None and not redoing and clock() - started >= time_budget_s:
            report.add(
                f"{meeting.day} {meeting.title}: not started: the run's "
                f"{time_budget_s / 3600:g}-hour time budget is used; it runs next week"
            )
            continue
        if redoing:
            # A fresh entry: everything is done again. _work puts it in the state at the end.
            entry = _episode_run(entry or {})
        else:
            entry = state.meeting(meeting.key)
        _begin(state, entry, meeting, last, meeting.key in late_keys)
        # A redo replaces the story first and records that. Its podcast comes after: when that
        # fails, or the run is cut off, the state still names what is on the desk.
        this = replace(settings, audio=False) if redoing else settings
        try:
            _work(state, meeting, entry, partial(run_meeting, steps, this, meeting, entry))
        except Waiting as exc:
            # Nothing was wrong with the meeting, so waiting does not use up an attempt.
            entry.update(status="waiting", error=str(exc), attempts=_attempts(entry) - 1)
            state.save()
            report.add(f"{meeting.day} {meeting.title}: {exc}")
            continue
        except NotStarted as exc:
            entry.update(status="not run", error=str(exc), attempts=_attempts(entry) - 1)
            state.save()
            report.add(f"{meeting.day} {meeting.title}: not run: {exc}")
            continue
        except StepFailed as exc:
            counted += 1
            _record(state, entry, str(exc))
            report.add(f"{meeting.day} {meeting.title}: failed: {exc}", failed=True)
            for line in _entry_lines(entry):
                report.add(f"{meeting.day} {meeting.title}: {line}")
            continue
        counted += 1
        _record(state, entry, "")
        problem = ""
        if redoing and settings.audio:
            try:
                _run_steps(partial(_redo_podcast, steps, settings, entry))
            except StepFailed as exc:
                problem = str(exc)
            state.save()
        if problem:
            report.add(
                f"{meeting.day} {meeting.title}: failed: the story was replaced, but there is no "
                f"new podcast: {problem}",
                failed=True,
            )
        else:
            report.add(f"{meeting.day} {meeting.title}: done")
        if redoing:
            report.add(_redo_line(settings, meeting, entry))
        for line in _entry_lines(entry):
            report.add(f"{meeting.day} {meeting.title}: {line}")
    if redo:
        report.add("roundup: skipped (redo)")
    elif limit is not None:
        report.add("roundup: skipped (--limit)")
    else:
        _give_up_or_name(report, state, {meeting.key for meeting in meetings}, late_keys, last)
        if settings.roundups:
            _roundups(report, steps, settings, state, last)
        else:
            report.add("roundup: off")
        _hold_stopped_stories(report, settings)
    if settings.site is not None:
        if parent_check is not None and not parent_check():
            report.add(STOPPED_LINE, failed=True)
            state.save()
            return report
        state.save()
        locked_publish(report, steps, settings, published)
    return report


def _roundups(report: Report, steps: Steps, settings: Settings, state: State, last: date) -> None:
    """Try the failed roundups again, then make this week's."""
    earliest = last - timedelta(days=ROUNDUP_RETRY_DAYS)
    for key in sorted(state.data["roundups"]):
        entry = state.data["roundups"][key]
        if entry.get("status") != "failed":
            continue
        try:
            day = date.fromisoformat(key)
        except ValueError:
            continue
        if not earliest <= day < last:
            continue
        if int(entry.get("attempts", 1)) >= ROUNDUP_MAX_ATTEMPTS:
            continue
        retry_meetings = [
            {**state.data["meetings"][meeting_key], "key": meeting_key}
            for meeting_key in entry.get("meetings") or []
            if meeting_key in state.data["meetings"]
        ]
        entry.setdefault("folder", str(settings.work / f"{key}-roundup"))
        line, failed = _attempt_roundup(
            steps, settings, state, key, entry, retry_meetings, retry=True
        )
        report.add(line, failed=failed)
    line = run_roundup(steps, settings, state, last)
    report.add(line, failed=line.startswith("roundup: failed"))


def _hold_stopped_stories(report: Report, settings: Settings) -> None:
    """Hold every failed automatic story still waiting in review: too old to be retried, or
    left by a run cut off before it could hold it. Nobody has to review it."""
    if settings.review_only or not settings.db.is_file():
        return
    with ReviewStore(settings.db) as store:
        for item in store.list_items("review"):
            if item.kind != "article" or item.checks_passed is not False:
                continue
            held = store.hold_did_not_run(item.id, first_failure(item.checks_note))
            if held.status == "held":
                report.add(f'"{held.title}" did not run: {held.note.removeprefix(DID_NOT_RUN)}')


def publish_lock(db: Path) -> Path:
    """The city's one publish lock, beside its desk. Whoever builds or deploys the site holds it."""
    return db.with_name("publish.lock")


def locked_publish(
    report: Report, steps: Steps, settings: Settings, published: str | None = None
) -> None:
    """The site steps for a run whose caller uploads and deploys after this process ends.

    The city scripts deploy in PowerShell, outside the lock. ``handed_over`` tells the desk's own
    publish to wait for that too; it is written before the lock is freed. ``handed_items`` is
    what readers get if that deploy works (weekly/on_site.py)."""
    assert settings.site is not None
    waiting = "site: waiting for the desk to finish publishing"
    with held(publish_lock(settings.db), who="site", waiting=waiting):
        state = State(settings.work / STATE_NAME, publishing=True)
        _publish_into(report, steps, settings, state, published)
        # What an earlier script deployed is kept before this hand-over takes its place.
        state.data["on_site"] = deployed(state.data, settings.site.out.parent / "logs")
        with ReviewStore(settings.db) as store:
            state.data["handed_items"] = site_items(state, settings.site, store)
        state.data["handed_over"] = datetime.now().astimezone().isoformat()
        if report.site_built and not _is_deployed(settings.site, state):
            state.data["withdrawing"] = False
        state.save()


def publish_site(
    settings: Settings, steps: Steps | None = None, published: str | None = None
) -> Report:
    """Only the site steps: export the desk, build what is published, build the site.

    The desk runs this about half a minute after an editor publishes, edits or kills a public
    item (station/live.py), so the site follows the desk without waiting for the weekly run.
    The caller holds ``publish_lock``."""
    assert settings.site is not None, "publish_site needs the site settings"
    report = Report()
    state = State(settings.work / STATE_NAME, publishing=True)
    _publish_into(report, steps or Steps(), settings, state, published)
    return report


def _publish_into(
    report: Report, steps: Steps, settings: Settings, state: State, published: str | None
) -> None:
    when = published or datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        for line, failed in publish(steps, settings, state, when):
            report.add(line, failed=failed)
        report.site_built = True
    except StepFailed as exc:
        for line, failed in exc.log if isinstance(exc, SiteKept) else ():
            report.add(line, failed=failed)
        report.add(f"site: {exc}", failed=True)
