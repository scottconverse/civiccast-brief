"""Put what the desk publishes in front of readers, and take away what it withdrew.

    python -m civiccast_brief.station publish cloudflare|folder --city ... --work ... --db ...
        <the weekly run's site options> <the deploy options>

This is what a press on the desk runs (review/site_settings.py makes the command). It looks for no
meeting. In order: build the site from what is published, deploy it, remove the media of withdrawn
episodes, and record for each pressed item whether it is really on or off the site.

All of it happens under the city's one publish lock, which the weekly run's own publish step also
takes. It may run while the weekly run is still writing meetings: that part of the run touches
neither the site folders nor the export, audio is made only in the publish step, and each side
saves only its own part of ``weekly-state.json``.

The site is deployed whenever it was built, even when one item could not be: a story that fails
must not keep a killed one online. When something is to come off the site, that is done first, and
any new episode's audio is made after it, in a second update.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from civiccast_brief.file_lock import held
from civiccast_brief.review import live_tasks
from civiccast_brief.review.store import DeskItem, ReviewStore, SiteChange
from civiccast_brief.review.weekly_task import TaskRunner, run_powershell
from civiccast_brief.site.build import is_site_output
from civiccast_brief.site.live_check import END_LINES, WRAPPER_EXIT_RE
from civiccast_brief.station import deploy
from civiccast_brief.weekly.on_site import AUDIO_LEFT
from civiccast_brief.weekly.run import (
    AUDIO_LATER,
    STATE_NAME,
    Report,
    Settings,
    Site,
    State,
    Steps,
    drop_media,
    in_build,
    media_names,
    pages_left,
    publish_lock,
    publish_site,
    site_items,
    slug,
)

#: A city script whose log has not grown for this long has ended without saying so.
SILENT: Final = timedelta(minutes=60)
#: How soon after its Python part frees the lock a city script has written its exit line.
HAND_OVER: Final = timedelta(seconds=30)
POLL_S: Final = 10.0
SYSTEM_ERROR: Final = re.compile(r"(?:\w*Error: )?\[(?:WinError|Errno) -?\d+\].*")
FILE_TROUBLE: Final = (
    "a file could not be read or written; another program may be using it. "
    "The Weekly job page has the details"
)
MAX_REASON_CHARS: Final = 500

Say = Callable[[str], None]


class _Withdrawn(Exception):
    """Somebody took an item off while the site that may still have it was being built."""


@dataclass(frozen=True)
class Folder:
    """A web server's folders, in place of Pages and R2."""

    out: Path
    media_out: Path


def put_live(
    settings: Settings,
    target: deploy.Cloudflare | Folder,
    say: Say,
    *,
    steps: Steps | None = None,
    poll_s: float = POLL_S,
    wrangler: Mapping[str, Any] | None = None,
    live_script: Path | None = None,
    task_runner: TaskRunner = run_powershell,
) -> int:
    """Build, deploy, remove, record. Returns 0 only when all of it worked.

    With a ``live_script``, nothing is touched unless this computer's Task Scheduler runs that
    script: an old copy of the city would put its old state over the live site. ``wrangler``
    holds ``deploy_cloudflare``'s stand-ins for tests."""
    if live_script is not None and (reason := live_tasks.problem(live_script, task_runner)):
        say(f"publish: nothing was changed: {reason}")
        with ReviewStore(settings.db) as store:
            _fail(store, store.open_site_changes(), reason)
        return 1
    waiting = "publish: waiting for the weekly run to finish its own publish step"
    while True:
        # Waited for without the lock: a weekly run may need it before that script can end.
        _wait_for_city_script(settings, say, poll_s)
        lock = held(
            publish_lock(settings.db), who="publish", waiting=waiting, say=say, poll_s=poll_s
        )
        with lock:
            if _deploying(settings) is None:
                with ReviewStore(settings.db) as store:
                    return _update(settings, target, say, steps, dict(wrangler or {}), store)


def _update(
    settings: Settings,
    target: deploy.Cloudflare | Folder,
    say: Say,
    steps: Steps | None,
    wrangler: dict[str, Any],
    store: ReviewStore,
) -> int:
    """Update the site, from the start again each time a takedown comes in before the deploy: a
    story killed in time never goes on. One pressed during the deploy is the next update's."""
    while True:
        try:
            return _update_once(settings, target, say, steps, wrangler, store)
        except _Withdrawn:
            say("publish: an item was taken off meanwhile; building the site again without it")


def _update_once(
    settings: Settings,
    target: deploy.Cloudflare | Folder,
    say: Say,
    steps: Steps | None,
    wrangler: dict[str, Any],
    store: ReviewStore,
) -> int:
    """Take off what was withdrawn, then put on the rest. One update does both when nothing was
    withdrawn or no audio is to be made."""
    # Read before the export: a press made after this stays open for the next run.
    changes = store.open_site_changes()
    store.start_site_changes(changes)
    withdrawn = [change for change in changes if change.wanted == "off"]
    items = [store.get_item(change.item_id) for change in withdrawn]
    settings = replace(
        settings,
        media_after_deploy=True,
        make_audio=not withdrawn,
        withdrawn=frozenset(item.meeting_id for item in items if item and item.kind == "episode"),
    )
    try:
        code, audio_waiting = _publish(settings, target, say, steps, wrangler, store, changes)
        if audio_waiting:
            changes = _still_open(store, changes)
            _stop_if_withdrawn(store, changes)
            settings = replace(settings, make_audio=True)
            code, _ = _publish(settings, target, say, steps, wrangler, store, changes)
    except _Withdrawn:
        raise
    except Exception as exc:
        _fail(store, _still_open(store, changes), f"{type(exc).__name__}: {exc}")
        raise
    return code


def _publish(
    settings: Settings,
    target: deploy.Cloudflare | Folder,
    say: Say,
    steps: Steps | None,
    wrangler: dict[str, Any],
    store: ReviewStore,
    changes: list[SiteChange],
) -> tuple[int, bool]:
    """One update. Returns its exit code, and whether audio is still to be made for another. A
    build or deploy that failed asks for no other: it would only fail again, after the audio."""
    assert settings.site is not None
    report = publish_site(settings, steps)
    for line in report.lines:
        say(line)
    if not report.site_built:
        _fail(store, changes, report.lines[-1].removeprefix("site: "))
        return 1, False
    _stop_if_withdrawn(store, changes)
    try:
        # A city with nothing published has no site yet, so there is nothing to put online.
        if is_site_output(settings.site.out):
            _deploy(settings.site, target, say, wrangler)
    except (deploy.DeployError, OSError) as exc:
        say(f"error: {exc}")
        _fail(store, changes, str(exc))
        return 1, False
    state = State(settings.work / STATE_NAME, publishing=True)
    now = datetime.now(UTC).isoformat()
    state.data["on_site"] = {"at": now, "items": site_items(state, settings.site, store)}
    state.save()
    media_problem = _remove_media(settings.site, state, target, say, wrangler)
    failed = report.failed
    for change in changes:
        item = store.get_item(change.item_id)
        assert item is not None
        problem = _problem(change, item, report, state, settings.site, media_problem)
        if problem == AUDIO_LATER:
            continue  # still waiting; the next update does it
        failed += bool(problem)
        store.settle_site_change(change, "failed" if problem else "done", _short(problem))
    return 1 if failed or media_problem else 0, report.audio_waiting


def _wait_for_city_script(settings: Settings, say: Say, poll_s: float) -> None:
    said = False
    while (log := _deploying(settings)) is not None:
        if not said:
            say(f"publish: the weekly run is still deploying ({log.name}); waiting for it")
            said = True
        time.sleep(poll_s)


def _deploying(settings: Settings) -> Path | None:
    """The log of a city script (ops/weekly-city.ps1, ops/publish-city.ps1) that is uploading or
    deploying now, or None.

    It does that after its Python part has ended and freed the lock. Then its log has the exit
    line and no end line yet. A run that still writes meetings has neither, and is not waited
    for. In the moment before the exit line is written, ``handed_over`` in the state tells."""
    assert settings.site is not None
    logs = settings.site.out.parent / "logs"
    now = datetime.now(UTC)
    handed_over = State(settings.work / STATE_NAME).data.get("handed_over")
    just_ended = handed_over is not None and now - datetime.fromisoformat(handed_over) < HAND_OVER
    for log in sorted(logs.glob("*.log")):
        if now - datetime.fromtimestamp(log.stat().st_mtime, tz=UTC) > SILENT:
            continue
        text = log.read_text(encoding="utf-8", errors="replace").lower()
        if any(line in text for line in END_LINES):
            continue
        if just_ended or WRAPPER_EXIT_RE.search(text):
            return log
    return None


def _deploy(
    site: Site, target: deploy.Cloudflare | Folder, say: Say, wrangler: dict[str, Any]
) -> None:
    if isinstance(target, Folder):
        deploy.deploy_folder(site.out, site.media, target.out, target.media_out, say)
    else:
        deploy.deploy_cloudflare(site.out, site.media, target, say, **wrangler)


def _remove_media(
    site: Site,
    state: State,
    target: deploy.Cloudflare | Folder,
    say: Say,
    wrangler: dict[str, Any],
) -> str:
    """Remove the media of episodes the deployed site no longer has. Returns the problem, or "".

    A name leaves ``media_off`` only when its files are gone, so a failed removal is tried again
    by the next run. A name that is on the site again is only taken off the list."""
    in_use = {
        name
        for name in state.data.get("built", {}).values()
        if (site.episodes / f"{name}.json").is_file()
    }
    names: list[str] = state.data.get("media_off", [])
    tools = {key: value for key, value in wrangler.items() if key != "head"}
    try:
        for name in list(names):
            if name not in in_use:
                # The local copy goes first: every upload sends what is in that folder, so a run
                # cut off between the two must not find it there again.
                drop_media(site.media, name)
                if isinstance(target, deploy.Cloudflare):
                    deploy.delete_media(media_names(name), target, say, **tools)
            names.remove(name)
            state.save()
        if isinstance(target, Folder):
            deploy.sync_folder(site.media, target.media_out, say, "media")
    except (deploy.DeployError, OSError) as exc:
        say(f"error: {exc}")
        return str(exc)
    return ""


def _problem(
    change: SiteChange,
    item: DeskItem,
    report: Report,
    state: State,
    site: Site,
    media_problem: str,
) -> str:
    """Why a press has not done what it says, or "" when it has."""
    text = in_build(state, site, item.kind, item.meeting_id)
    if change.wanted == "off":
        if left := pages_left(state, site, item.kind, item.meeting_id):
            return f"the site still has its page {', '.join(left)}"
        if text is not None:
            return "it is still part of the site that was built"
        if media_problem and item.kind == "episode":
            return f"{AUDIO_LEFT}: {media_problem}"
        return ""
    if text == item.content_hash:
        return ""
    if item.kind == "episode" and item.meeting_id in state.data.get("not_built", []):
        return ""  # its story is killed, waits or was changed; the output says which
    return _line_about(item, report) or "it was left out of the site"


def _line_about(item: DeskItem, report: Report) -> str:
    """What the build said about an item it left out: a failure first, else any other reason."""
    for line in [*report.problems, *report.lines]:
        for name in (item.meeting_id, slug(item.meeting_id)):
            said = line.removeprefix(f"{name}: ")
            if said != line and not said.startswith("built "):
                return said
    return ""


def _still_open(store: ReviewStore, changes: list[SiteChange]) -> list[SiteChange]:
    open_ids = {change.id for change in store.open_site_changes()}
    return [change for change in changes if change.id in open_ids]


def _stop_if_withdrawn(store: ReviewStore, changes: list[SiteChange]) -> None:
    known = {change.id for change in changes}
    if any(c.wanted == "off" and c.id not in known for c in store.open_site_changes()):
        raise _Withdrawn


def _fail(store: ReviewStore, changes: list[SiteChange], reason: str) -> None:
    for change in changes:
        store.settle_site_change(change, "failed", _short(reason))


def _short(reason: str) -> str:
    """The reason in one line, with plain words in place of a raw Windows error. The raw one is
    in the run's output."""
    return SYSTEM_ERROR.sub(FILE_TROUBLE, " ".join(reason.split()))[:MAX_REASON_CHARS]
