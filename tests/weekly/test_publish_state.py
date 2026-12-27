"""The site steps run from two places, the weekly run and the desk. What they share must hold."""

from __future__ import annotations

import json
import shutil
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from civiccast_brief.file_lock import held
from civiccast_brief.site import cli as site_cli
from civiccast_brief.site.build import MARKER as SITE_MARKER
from civiccast_brief.site.model import usable_episode
from civiccast_brief.weekly import run as W
from civiccast_brief.weekly.run import STATE_NAME, Site, State, publish_lock, publish_site

EPISODE = "oWZpzjzjwnE"
ROUNDUP = "roundup November 9, 2026"


def _site(tmp_path) -> Site:
    return Site(
        episodes=tmp_path / "live" / "episodes",
        media=tmp_path / "live" / "media",
        out=tmp_path / "live" / "site",
        base_url="https://longmont.example.org",
        media_base_url="https://media.example.org/longmont",
        slug="longmont",
    )


class Desk:
    """Stand-ins for the export, assemble, story, audio and site build steps."""

    def __init__(self, tmp_path) -> None:
        self.work = tmp_path / "runs" / "weekly"
        self.settings = W.Settings(
            city=tmp_path / "cities" / "longmont",
            work=self.work,
            db=tmp_path / "desk.db",
            site=_site(tmp_path),
        )
        self.items: list[dict] = []
        self.fail: set[str] = set()
        self.assembled: list[list[str]] = []
        self.during_site = lambda: None
        self.data: dict = {"format": 1, "meetings": {}, "roundups": {}}

    def meeting(self, meeting_id: str, group: str = "meetings") -> None:
        """A finished run of a meeting, with its audio already made."""
        folder = self.work / W.slug(meeting_id)
        (folder / "audio").mkdir(parents=True)
        recap = {"meeting_date": meeting_id.removeprefix("roundup "), "body": "City Council"}
        (folder / "recap.json").write_text(json.dumps(recap), encoding="utf-8")
        if group == "meetings":
            (folder / "transcript.json").write_text(
                json.dumps({"video_id": meeting_id}), encoding="utf-8"
            )
        for name in W.AUDIO_FILES:
            (folder / "audio" / name).write_text("sound", encoding="utf-8")
        self.data[group][meeting_id] = {"folder": str(folder), "done": ["article", "episode"]}
        self.work.mkdir(parents=True, exist_ok=True)
        (self.work / STATE_NAME).write_text(json.dumps(self.data), encoding="utf-8")

    def publish(self, *items: tuple[str, str, str]) -> None:
        self.items = [
            {
                "kind": kind,
                "meeting_id": meeting_id,
                "content_hash": content_hash,
                "status": "published",
                "published_at": "2026-12-20T09:00:00-07:00",
            }
            for kind, meeting_id, content_hash in items
        ]

    def steps(self) -> W.Steps:
        return W.Steps(
            review=self._review, episode=self._episode, audio=lambda argv: 1, site=self._build
        )

    def state(self) -> dict:
        return json.loads((self.work / STATE_NAME).read_text(encoding="utf-8"))

    def _review(self, argv) -> int:
        out = self.work / "exported"
        rows = []
        for number, item in enumerate(self.items, start=1):
            folder = out / f"{number:04d}-{item['kind']}"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "item.json").write_text(json.dumps(item), encoding="utf-8")
            rows.append({"folder": folder.name})
        out.mkdir(parents=True, exist_ok=True)
        (out / "manifest.json").write_text(json.dumps({"items": rows}), encoding="utf-8")
        return 0

    def _episode(self, argv) -> int:
        argv = list(argv)
        if argv[0] in self.fail:
            return 1
        if argv[0] == "names":
            return 0
        flag = "--item" if argv[0] == "assemble" else "--article"
        folder = argv[argv.index(flag) + 1]
        meta = json.loads(Path(folder, "item.json").read_text(encoding="utf-8"))
        made = {
            "id": f"ep-{W.slug(meta['meeting_id'])}",
            "published": argv[argv.index("--published") + 1],
        }
        if argv[0] == "assemble":
            self.assembled.append(argv)
            if "--article" in argv:
                story = argv[argv.index("--article") + 1]
                said = json.loads(Path(story, "item.json").read_text(encoding="utf-8"))
                made["article"] = {"headline": said["content_hash"]}
        with open(argv[argv.index("--out") + 1], "w", encoding="utf-8") as handle:
            json.dump(made, handle)
        return 0

    def _build(self, argv) -> int:
        self.during_site()
        out = self.settings.site.out
        out.mkdir(parents=True, exist_ok=True)
        (out / "index.html").write_text("built", encoding="utf-8")
        return 1 if "site" in self.fail else 0

    def run(self, **changes) -> W.Report:
        from dataclasses import replace

        return publish_site(
            replace(self.settings, **changes), self.steps(), "2026-12-21T10:00:00-07:00"
        )

    def episode_file(self, meeting_id: str) -> dict:
        path = self.settings.site.episodes / f"ep-{W.slug(meeting_id)}.json"
        return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def desk(tmp_path, monkeypatch) -> Desk:
    monkeypatch.setattr(W, "audio_ready", lambda audio: True)
    # The stand-in episodes are too small for the site's own check; ``real`` uses that one.
    monkeypatch.setattr(W, "usable_episode", _readable)
    return Desk(tmp_path)


def _readable(path: Path) -> bool:
    try:
        return isinstance(json.loads(path.read_text(encoding="utf-8")), dict)
    except OSError:
        return True
    except (ValueError, RecursionError):
        return False


# ----- weekly-state.json, written by two processes -------------------------------------------


def test_a_desk_publish_during_the_weekly_run_keeps_both_sides_of_the_state(tmp_path):
    path = tmp_path / STATE_NAME
    weekly = State(path)
    weekly.meeting("youtube:one")["status"] = "done"
    weekly.save()

    desk = State(path, publishing=True)  # the desk's publish starts while meetings are written
    weekly.meeting("youtube:two")["status"] = "done"
    weekly.save()
    desk.data["built"] = {"one": "ep-one"}
    desk.save()
    after = State(path).data
    assert set(after["meetings"]) == {"youtube:one", "youtube:two"}  # the desk lost no meeting
    assert after["built"] == {"one": "ep-one"}

    weekly.meeting("youtube:three")["status"] = "done"
    weekly.save()  # the weekly run read the file before the desk built anything
    after = State(path).data
    assert "youtube:three" in after["meetings"]
    assert after["built"] == {"one": "ep-one"}  # and the weekly run lost no episode


def test_the_publish_step_waits_for_the_city_s_lock(desk):
    desk.meeting(EPISODE)
    desk.publish(("episode", EPISODE, "h1"))
    done: list[bool] = []

    def weekly() -> None:
        W.locked_publish(W.Report(), desk.steps(), desk.settings, None)
        done.append(True)

    with held(publish_lock(desk.settings.db), who="desk", waiting="waiting"):
        thread = threading.Thread(target=weekly, daemon=True)
        thread.start()
        time.sleep(0.3)
        assert done == []
        assert not desk.settings.site.out.exists()
    thread.join(20)
    assert done == [True]
    # The city's script still uploads and deploys after this, so the desk is told to wait for it.
    assert desk.state()["handed_over"]


# ----- what a withdrawn item leaves behind ---------------------------------------------------


def test_a_killed_episode_s_media_waits_for_the_deploy_and_its_name_is_kept(desk):
    desk.meeting(EPISODE)
    desk.publish(("episode", EPISODE, "h1"))
    desk.run()
    media = desk.settings.site.media
    names = sorted(p.name for p in media.iterdir())
    assert names == sorted(W.media_names("ep-owzpzjzjwne"))

    desk.publish()
    desk.run(media_after_deploy=True)
    assert sorted(p.name for p in media.iterdir()) == names  # still there: nothing is deployed yet
    assert desk.state()["media_off"] == ["ep-owzpzjzjwne"]
    assert not (desk.settings.site.episodes / "ep-owzpzjzjwne.json").exists()


def test_the_weekly_run_removes_the_local_media_and_leaves_the_name_for_the_desk(desk):
    desk.meeting(EPISODE)
    desk.publish(("episode", EPISODE, "h1"))
    desk.run()
    desk.publish()
    desk.run()
    assert list(desk.settings.site.media.iterdir()) == []
    assert desk.state()["media_off"] == ["ep-owzpzjzjwne"]


def test_publishing_again_uses_the_kept_audio_and_takes_the_name_off_the_list(desk):
    desk.meeting(EPISODE)
    desk.publish(("episode", EPISODE, "h1"))
    desk.run()
    desk.publish()
    desk.run()
    desk.publish(("episode", EPISODE, "h1"))
    report = desk.run()  # the audio step in this test always fails, so the kept audio was used
    assert report.failed == 0, report.lines
    assert (desk.settings.site.media / "ep-owzpzjzjwne.mp3").is_file()
    assert desk.state()["media_off"] == []


# ----- the copy of a story inside its episode ------------------------------------------------


def test_killing_only_the_story_takes_it_out_of_its_episode(desk):
    desk.meeting(EPISODE)
    desk.publish(("episode", EPISODE, "h1"), ("article", EPISODE, "a1"))
    desk.run()
    assert desk.episode_file(EPISODE)["article"] == {"headline": "a1"}

    desk.publish(("episode", EPISODE, "h1"))
    report = desk.run()
    assert report.failed == 0, report.lines
    kept = desk.episode_file(EPISODE)
    assert "article" not in kept
    assert len(desk.assembled) == 1  # the episode itself is left as built

    desk.publish(("episode", EPISODE, "h1"), ("article", EPISODE, "a1"))
    desk.run()
    # Put back: the story's own file carries it to the episode's page, and the episode stays.
    assert (desk.settings.site.episodes / "stories" / "owzpzjzjwne.json").is_file()
    assert len(desk.assembled) == 1


def test_an_edited_roundup_story_reaches_the_roundup_page(desk):
    """A roundup's story has no file of its own, so its episode must be given the new text."""
    desk.meeting(ROUNDUP, "roundups")
    desk.publish(("episode", ROUNDUP, "h1"), ("article", ROUNDUP, "a1"))
    desk.run()
    desk.run()
    assert len(desk.assembled) == 1
    desk.publish(("episode", ROUNDUP, "h1"), ("article", ROUNDUP, "a2"))
    desk.run()
    assert desk.episode_file(ROUNDUP)["article"] == {"headline": "a2"}

    desk.publish(("episode", ROUNDUP, "h1"))  # and killing it takes it off
    desk.run()
    assert "article" not in desk.episode_file(ROUNDUP)
    desk.publish(("episode", ROUNDUP, "h1"), ("article", ROUNDUP, "a2"))
    desk.run()
    assert desk.episode_file(ROUNDUP)["article"] == {"headline": "a2"}


def test_a_roundup_built_before_this_was_recorded_follows_a_later_edit(desk):
    desk.meeting(ROUNDUP, "roundups")
    desk.publish(("episode", ROUNDUP, "h1"), ("article", ROUNDUP, "a1"))
    desk.run()
    state = desk.state()
    del state["story_from"]
    (desk.work / STATE_NAME).write_text(json.dumps(state), encoding="utf-8")
    desk.run()  # published before the episode was built: nothing to do
    assert len(desk.assembled) == 1
    desk.publish(("episode", ROUNDUP, "h1"), ("article", ROUNDUP, "a2"))
    desk.items[1]["published_at"] = "2026-12-24T09:00:00-07:00"
    desk.run()
    assert desk.episode_file(ROUNDUP)["article"] == {"headline": "a2"}


# ----- is an item in the build? --------------------------------------------------------------


def test_a_report_says_whether_the_site_was_built(desk):
    desk.meeting(EPISODE)
    desk.publish(("episode", EPISODE, "h1"))
    assert desk.run().site_built
    desk.fail = {"site"}
    assert not desk.run().site_built


def test_in_build_answers_for_exact_text(desk):
    desk.meeting(EPISODE)
    desk.publish(("episode", EPISODE, "h1"), ("article", EPISODE, "a1"))
    desk.run()
    state, site = State(desk.work / STATE_NAME), desk.settings.site
    assert W.in_build(state, site, "episode", EPISODE) == "h1"
    assert W.in_build(state, site, "article", EPISODE) == "a1"
    assert W.in_build(state, site, "episode", "other") is None
    desk.publish()
    desk.run()
    state = State(desk.work / STATE_NAME)
    assert W.in_build(state, site, "episode", EPISODE) is None
    assert W.in_build(state, site, "article", EPISODE) is None


# ----- a story the site cannot use --------------------------------------------------------------


def _leave_out(desk, monkeypatch, **said) -> None:
    """The site build leaves out these files, by name, with why."""
    build = desk._build

    def left_out(argv) -> int:
        target = Path(argv[argv.index("--left-out") + 1])
        target.write_text(json.dumps(said), encoding="utf-8")
        return build(argv)

    monkeypatch.setattr(desk, "_build", left_out)


def test_a_corrected_story_left_out_says_the_old_one_is_still_online(desk, monkeypatch):
    desk.meeting(EPISODE)
    desk.publish(("episode", EPISODE, "h1"), ("article", EPISODE, "a1"))
    desk.run()
    desk.publish(("episode", EPISODE, "h1"), ("article", EPISODE, "a2"))
    _leave_out(desk, monkeypatch, **{"stories/owzpzjzjwne.json": "dek is too long"})
    report = desk.run()
    [problem] = report.problems
    assert problem == (
        f"{EPISODE}: the episode's page still shows the old version of its story, because the "
        "site could not use the new one: dek is too long"
    )
    state = State(desk.work / STATE_NAME)
    assert W.in_build(state, desk.settings.site, "article", EPISODE) == "a1"


@pytest.mark.parametrize(("meeting", "group"), [(EPISODE, "meetings"), (ROUNDUP, "roundups")])
def test_a_story_left_out_of_its_episode_is_off_the_site_until_it_can_be_used(
    desk, monkeypatch, meeting, group
):
    desk.meeting(meeting, group)
    desk.publish(("episode", meeting, "h1"), ("article", meeting, "a1"))
    page = f"ep-{W.slug(meeting)}.json"
    said = {page: "article: dek is too long", f"stories/{W.slug(meeting)}.json": "dek is too long"}
    with monkeypatch.context() as patch:
        _leave_out(desk, patch, **said)
        report = desk.run()
    [problem] = report.problems
    assert problem.startswith(f"{meeting}: its story is not on the site: ")
    state = State(desk.work / STATE_NAME)
    assert W.in_build(state, desk.settings.site, "article", meeting) is None
    assert W.in_build(state, desk.settings.site, "episode", meeting) == "h1"
    assert "article" not in desk.episode_file(meeting)

    assert desk.run().failed == 0
    state = State(desk.work / STATE_NAME)
    assert W.in_build(state, desk.settings.site, "article", meeting) == "a1"


@pytest.mark.parametrize("broken", [False, True])
@pytest.mark.parametrize(("meeting", "group"), [(EPISODE, "meetings"), (ROUNDUP, "roundups")])
def test_an_episode_the_site_cannot_use_is_a_failure_and_is_built_again(
    desk, monkeypatch, meeting, group, broken
):
    desk.meeting(meeting, group)
    desk.publish(("episode", meeting, "h1"), ("article", meeting, "a1"))
    page = f"ep-{W.slug(meeting)}.json"
    build = desk._build

    def left_out(argv) -> int:
        if broken:
            (desk.settings.site.episodes / page).write_text("{not json", encoding="utf-8")
        target = Path(argv[argv.index("--left-out") + 1])
        target.write_text(json.dumps({f"episodes/{page}": "script is required"}), "utf-8")
        return build(argv)

    with monkeypatch.context() as patch:
        patch.setattr(desk, "_build", left_out)
        report = desk.run()
    assert report.site_built
    assert report.problems == [f"{meeting}: its episode is not on the site: script is required"]
    state, site = State(desk.work / STATE_NAME), desk.settings.site
    assert W.in_build(state, site, "episode", meeting) is None
    # A meeting's story has a page of its own; a roundup's was on the lost page.
    assert W.in_build(state, site, "article", meeting) == ("a1" if group == "meetings" else None)

    assert desk.run().failed == 0
    state = State(desk.work / STATE_NAME)
    assert W.in_build(state, site, "episode", meeting) == "h1"
    assert W.in_build(state, site, "article", meeting) == "a1"


@pytest.mark.parametrize("damage", ["{half", "[" * 200_000, None])
def test_an_episode_built_again_keeps_the_date_it_was_first_published(desk, monkeypatch, damage):
    """With a new date it would come back as a new episode in the feed."""
    desk.meeting(EPISODE)
    desk.publish(("episode", EPISODE, "h1"))
    publish_site(desk.settings, desk.steps(), "2026-01-01T10:00:00-07:00")
    page = desk.settings.site.episodes / f"ep-{W.slug(EPISODE)}.json"
    if damage:
        page.write_text(damage, encoding="utf-8")
    with monkeypatch.context() as patch:
        _leave_out(desk, patch, **{f"episodes/{page.name}": "script is required"})
        desk.run()
    built = len(desk.assembled)
    assert desk.run().failed == 0
    assert len(desk.assembled) == built + 1
    assert desk.episode_file(EPISODE)["published"] == "2026-01-01T10:00:00-07:00"
    desk.run()
    assert len(desk.assembled) == built + 1  # a good page is left as built

    desk.publish(("episode", EPISODE, "h2"))
    desk.run()
    assert desk.episode_file(EPISODE)["published"] == "2026-12-21T10:00:00-07:00"


def test_a_date_no_site_can_use_is_not_kept(desk):
    desk.meeting(EPISODE)
    desk.publish(("episode", EPISODE, "h1"))
    desk.run()
    state = desk.state()
    state["lost_episodes"] = [EPISODE]
    (desk.work / STATE_NAME).write_text(json.dumps(state), encoding="utf-8")
    for file in (
        desk.settings.site.episodes / f"ep-{W.slug(EPISODE)}.json",
        desk.work / W.slug(EPISODE) / "episode.json",
    ):
        file.write_text(json.dumps({"id": "x", "published": "soon"}), encoding="utf-8")
    desk.run()
    assert desk.episode_file(EPISODE)["published"] == "2026-12-21T10:00:00-07:00"


def test_a_killed_story_in_a_file_that_cannot_be_read_stops_the_update(desk, monkeypatch):
    desk.meeting(EPISODE)
    desk.publish(("episode", EPISODE, "h1"), ("article", EPISODE, "a1"))
    desk.run()
    page = desk.settings.site.episodes / f"ep-{W.slug(EPISODE)}.json"
    real = Path.read_text

    def read_text(self, *args, **kwargs):
        if self == page:
            raise PermissionError(13, "Permission denied", str(self))
        return real(self, *args, **kwargs)

    desk.publish(("episode", EPISODE, "h1"))
    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", read_text)
        report = desk.run()
    assert not report.site_built
    assert "cannot be read" in report.problems[0]
    assert desk.run().site_built
    assert "article" not in desk.episode_file(EPISODE)


def test_a_left_out_page_that_no_item_owns_is_reported_too(desk, monkeypatch):
    desk.meeting(EPISODE)
    desk.publish(("episode", EPISODE, "h1"))
    _leave_out(desk, monkeypatch, **{"episodes/by-hand.json": "not valid JSON"})
    assert desk.run().problems == ["by-hand.json: this episode is not on the site: not valid JSON"]


@pytest.mark.parametrize("damage", ["{not json", "[" * 200_000])
def test_a_broken_page_does_not_stop_a_killed_story_from_leaving_the_site(desk, damage):
    desk.meeting(EPISODE)
    desk.publish(("episode", EPISODE, "h1"), ("article", EPISODE, "a1"))
    desk.run()
    page = desk.settings.site.episodes / f"ep-{W.slug(EPISODE)}.json"
    page.write_text(damage, encoding="utf-8")
    desk.publish(("episode", EPISODE, "h1"))
    assert desk.run().site_built


def test_an_edited_roundup_story_that_cannot_be_added_says_the_old_one_is_still_online(desk):
    desk.meeting(ROUNDUP, "roundups")
    desk.publish(("episode", ROUNDUP, "h1"), ("article", ROUNDUP, "a1"))
    desk.run()
    desk.publish(("episode", ROUNDUP, "h1"), ("article", ROUNDUP, "a2"))
    desk.fail = {"assemble"}
    report = desk.run()
    [problem] = report.problems
    assert problem == (
        f"{ROUNDUP}: the episode's page still shows the old version of its story, because the "
        "step that adds the new one failed"
    )


# ----- a damaged episode and the real site build ------------------------------------------------

SITE_FIXTURES = Path(__file__).parents[1] / "site" / "fixtures" / "episodes"
OTHER = "zzzzzzzzzzz"


@pytest.fixture
def real(desk, monkeypatch) -> Desk:
    """The desk with the real site build, and episodes that build accepts."""
    good = json.loads((SITE_FIXTURES / "ep-2026-10-20-example-council.json").read_text("utf-8"))
    del good["article"]
    shutil.copytree(SITE_FIXTURES, desk.settings.city)
    episodes = desk.settings.site.episodes
    episodes.mkdir(parents=True)
    for image in (*desk.settings.city.glob("*.png"), *desk.settings.city.glob("*.jpg")):
        shutil.copy(image, episodes)
    assemble = desk._episode

    def episode(argv) -> int:
        code = assemble(argv)
        if argv[0] == "assemble" and code == 0:
            out = Path(argv[argv.index("--out") + 1])
            made = json.loads(out.read_text("utf-8"))
            out.write_text(json.dumps({**good, **made, **desk.spoiled}), "utf-8")
        return code

    def build(argv) -> int:
        argv = [a for a in argv if a != "--stills"]
        at = argv.index("--publisher-db")
        return site_cli.main([*argv[:at], *argv[at + 2 :]])

    monkeypatch.setattr(W, "usable_episode", usable_episode)
    desk.spoiled = {}
    monkeypatch.setattr(desk, "_episode", episode)
    monkeypatch.setattr(desk, "_build", build)
    return desk


def _online(desk) -> list[str]:
    pages = (desk.settings.site.out / "episodes").glob("*/index.html")
    return sorted(page.parent.name for page in pages)


def _page(meeting: str) -> str:
    return f"ep-{W.slug(meeting)}"


def _spoil(desk, meeting: str, text: str) -> None:
    """``"{half"`` is a file cut off; ``"{}"`` is good JSON that is no episode."""
    file = desk.settings.site.episodes / f"{_page(meeting)}.json"
    file.write_text(text, encoding="utf-8")


@pytest.mark.parametrize("damage", ["{half", "{}"])
def test_a_city_s_only_episode_when_damaged_is_built_again_at_once(real, damage):
    real.meeting(EPISODE)
    real.publish(("episode", EPISODE, "h1"))
    real.run()
    _spoil(real, EPISODE, damage)
    report = real.run()
    assert report.site_built and report.failed == 0, report.lines
    assert _online(real) == [_page(EPISODE)]
    assert len(real.assembled) == 2


@pytest.mark.parametrize("damage", ["{half", "{}"])
def test_the_last_good_page_is_killed_while_the_other_is_damaged(real, damage):
    """The damaged one is built again in the same publish, so the kill empties no site."""
    real.meeting(EPISODE)
    real.meeting(OTHER)
    real.publish(("episode", EPISODE, "h1"), ("episode", OTHER, "h2"))
    real.run()
    assert _online(real) == [_page(EPISODE), _page(OTHER)]
    _spoil(real, EPISODE, damage)
    real.publish(("episode", EPISODE, "h1"))
    report = real.run()
    assert report.site_built
    assert report.failed == 0, report.lines
    assert _online(real) == [_page(EPISODE)]


def test_a_kill_waits_for_no_page_that_cannot_be_built_again(real):
    real.meeting(EPISODE)
    real.meeting(OTHER)
    real.publish(("episode", EPISODE, "h1"), ("episode", OTHER, "h2"))
    real.run()
    state = real.state()
    del state["meetings"][EPISODE]  # its run folder is not known any more
    (real.work / STATE_NAME).write_text(json.dumps(state), encoding="utf-8")
    _spoil(real, EPISODE, "{half")
    real.publish(("episode", EPISODE, "h1"))
    with pytest.MonkeyPatch.context() as patch:  # the build after the kill fails for another reason
        patch.setattr(real, "_build", lambda argv: 1)
        assert not real.run().site_built
    assert _online(real) == [_page(EPISODE), _page(OTHER)]
    assert real.run().site_built
    assert _online(real) == []


def test_a_fault_in_every_file_empties_no_site(real):
    real.meeting(EPISODE)
    real.meeting(OTHER)
    real.publish(("episode", EPISODE, "h1"), ("episode", OTHER, "h2"))
    real.run()
    real.spoiled = {"script": ""}
    for meeting in (EPISODE, OTHER):
        _spoil(real, meeting, "{}")
    for _ in range(3):
        report = real.run()
        assert not report.site_built
        assert report.problems[0].startswith(
            f"{EPISODE}: its page stays as it was, but its file cannot be used: script is"
        )
        assert len(report.problems) == 3
    assert _online(real) == [_page(EPISODE), _page(OTHER)]
    real.spoiled = {}
    assert real.run().failed == 0


def test_a_story_killed_on_the_only_damaged_episode_leaves_the_site(real):
    real.meeting(EPISODE)
    real.publish(("episode", EPISODE, "h1"), ("article", EPISODE, "a1"))
    state_file = real.work / STATE_NAME
    state = json.loads(state_file.read_text("utf-8"))
    name = _page(EPISODE)
    state |= {
        "built": {EPISODE: name},
        "built_from": {EPISODE: "h1"},
        "story_from": {EPISODE: "a1"},
    }
    state["meetings"] = {}
    state_file.write_text(json.dumps(state), encoding="utf-8")
    page = real.settings.site.out / "episodes" / name / "index.html"
    page.parent.mkdir(parents=True)
    page.write_text("the killed story", encoding="utf-8")
    (real.settings.site.out / SITE_MARKER).write_text("", encoding="utf-8")
    _spoil(real, EPISODE, "{half")
    real.publish(("episode", EPISODE, "h1"))
    assert real.run().site_built
    assert _online(real) == []


def _kill_with_the_other_beyond_repair(real) -> None:
    real.meeting(EPISODE)
    real.meeting(OTHER)
    real.publish(("episode", EPISODE, "h1"), ("episode", OTHER, "h2"))
    real.run()
    state = real.state()
    del state["meetings"][EPISODE]
    (real.work / STATE_NAME).write_text(json.dumps(state), encoding="utf-8")
    _spoil(real, EPISODE, "{half")
    real.publish(("episode", EPISODE, "h1"))


def _script_run(real, says: str) -> W.Report:
    """A city script's publish, and what its log says of the deploy after it."""
    logs = real.settings.site.out.parent / "logs"
    logs.mkdir(exist_ok=True)
    started = datetime.now() - timedelta(minutes=9 - len(list(logs.glob("*.log"))))
    log = logs / f"{started:%Y-%m-%d_%H%M}.log"
    log.write_text("publish started\n", encoding="utf-8")
    report = W.Report()
    W.locked_publish(report, real.steps(), real.settings, None)
    time.sleep(0.05)
    log.write_text(f"publish started\n{says}\n", encoding="utf-8")
    return report


def test_a_kill_is_built_again_until_a_script_s_deploy_worked(real):
    _kill_with_the_other_beyond_repair(real)
    for says in ("deploy exit code 1", "upload failed", "deploy exit code 0"):
        assert _script_run(real, says).site_built, says
        assert _online(real) == []
    report = _script_run(real, "site not built in this run; nothing deployed")
    assert not report.site_built  # nothing waits to be taken off any more
    # Its page went with that build, so the line must not say that it is still there.
    assert report.problems[0].startswith(f"{EPISODE}: its episode is not on the site: ")


def test_a_kill_after_a_deploy_that_worked_is_not_taken_for_deployed(real):
    _kill_with_the_other_beyond_repair(real)
    _script_run(real, "deploy exit code 0")
    real.publish(("episode", EPISODE, "h1"), ("episode", OTHER, "h2"))
    _script_run(real, "deploy exit code 0")
    real.publish(("episode", EPISODE, "h1"))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(real, "_build", lambda argv: 1)
        _script_run(real, "site not built in this run; nothing deployed")
    assert _online(real) == [_page(OTHER)]
    assert _script_run(real, "deploy exit code 0").site_built
    assert _online(real) == []


def test_a_deploy_of_an_older_build_does_not_close_a_newer_kill(real):
    _kill_with_the_other_beyond_repair(real)
    _script_run(real, "deploy exit code 1")
    real.publish(("episode", EPISODE, "h1"), ("episode", OTHER, "h2"))
    _script_run(real, "upload failed")
    real.publish(("episode", EPISODE, "h1"))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(real, "_build", lambda argv: 1)
        _script_run(real, "deploy exit code 0")  # another script put the older build online
    assert _script_run(real, "deploy exit code 0").site_built
    assert _online(real) == []


def test_a_run_that_no_deploy_follows_does_not_wait_for_one(real):
    _kill_with_the_other_beyond_repair(real)
    W.locked_publish(W.Report(), real.steps(), real.settings, None)
    assert _online(real) == []
    assert real.state()["withdrawing"] is False


# ----- the address of a page that was taken off --------------------------------------------------


def _rules(desk) -> list[str]:
    file = desk.settings.site.out / "_redirects"
    return file.read_text("utf-8").splitlines() if file.is_file() else []


def test_an_episode_killed_before_the_rules_existed_gets_one_at_the_next_update(real):
    """Nederland, Dec 2026: the episode is gone from the state's ``built``, the episodes folder
    and the last build; only ``names`` still has it."""
    for meeting in (EPISODE, OTHER):
        real.meeting(meeting)
    both = [("episode", EPISODE, "h1"), ("episode", OTHER, "h1")]
    real.publish(*both)
    real.run()
    assert _rules(real) == []
    real.publish(both[1])
    real.run()
    assert _online(real) == [_page(OTHER)]
    shutil.rmtree(real.settings.site.out)
    state = real.state()
    del state["pages"]  # the state of the version before
    (real.work / STATE_NAME).write_text(json.dumps(state), encoding="utf-8")

    want = [f"/episodes/{_page(EPISODE)}/transcript/ / 302", f"/episodes/{_page(EPISODE)}/ / 302"]
    for _ in range(2):  # and at every update after it
        assert real.run().failed == 0
        assert _rules(real) == want

    real.publish(*both)
    real.run()
    assert _online(real) == sorted([_page(EPISODE), _page(OTHER)])
    assert _rules(real) == []


def test_a_rule_survives_an_update_that_stopped_in_its_site_build(real):
    for meeting in (EPISODE, OTHER):
        real.meeting(meeting)
    real.publish(("episode", EPISODE, "h1"), ("episode", OTHER, "h1"))
    real.run()
    real.publish(("episode", OTHER, "h1"))
    build, real._build = real._build, lambda argv: 1
    assert real.run().failed
    real._build = build
    real.run()
    assert f"/episodes/{_page(EPISODE)}/ / 302" in _rules(real)


def test_a_board_and_a_month_that_leave_with_their_last_item_get_a_rule(real):
    for meeting in (EPISODE, OTHER):
        real.meeting(meeting)
    real.publish(("episode", EPISODE, "h1"), ("episode", OTHER, "h1"))
    real.spoiled = {"board": "Water Board", "meeting_date": "2026-09-08"}
    real.run()
    out = real.settings.site.out
    gone = ["/boards/water-board/", "/archive/2026-09/"]
    file = real.settings.site.episodes / f"{_page(OTHER)}.json"
    other = json.loads(file.read_text("utf-8"))
    file.write_text(
        json.dumps({**other, "board": "City Council", "meeting_date": "2026-10-20"}), "utf-8"
    )
    assert all((out / page.strip("/") / "index.html").is_file() for page in gone)

    real.publish(("episode", OTHER, "h1"))
    # The build is cut off after it cleared the folder: the kept record still has the pages.
    build, real._build = real._build, lambda argv: shutil.rmtree(out) or 1
    assert real.run().failed
    real._build = build
    real.run()
    rules = _rules(real)
    assert set(rules) >= {f"{page} / 302" for page in gone}
    assert rules[0].startswith("/episodes/")  # the killed page itself comes first
    sources = [rule.split()[0] for rule in rules]
    assert "/" not in sources
    assert not [page for page in sources if (out / page.strip("/") / "index.html").is_file()]


def test_the_items_that_left_last_come_first(tmp_path):
    state = W.State(tmp_path / STATE_NAME)
    state.data |= {"names": {"m": ["a"]}, "pages": ["/stories/b/", "/boards/x/", "/episodes/c/"]}
    site = _site(tmp_path)
    (site.out / "topics" / "trees").mkdir(parents=True)
    for page in ("index.html", "topics/trees/index.html"):
        (site.out / page).write_text("page", encoding="utf-8")
    W._keep_pages(site, state)
    assert W._past_pages(state) == [
        "/episodes/a/transcript/",
        "/episodes/a/",
        "/episodes/c/",
        "/stories/b/",
        "/topics/trees/",
        "/boards/x/",
    ]


# ----- episodes while the weekly run makes none ---------------------------------------------------


def test_an_episode_is_built_from_the_run_it_was_made_in(desk):
    """The meeting was redone without --audio: its story is from a later run than its episode."""
    desk.meeting(EPISODE)
    entry = desk.data["meetings"][EPISODE]
    later = desk.work / "redo" / "later"
    shutil.copytree(entry["folder"], later)
    entry.update(folder=str(later), episode_folder=entry["folder"], done=["article"])
    (desk.work / STATE_NAME).write_text(json.dumps(desk.data), encoding="utf-8")
    desk.publish(("episode", EPISODE, "h1"), ("article", EPISODE, "s1"))
    assert desk.run().failed == 0
    [argv] = desk.assembled
    assert argv[argv.index("--meeting") + 1] == entry["episode_folder"]
    assert "--article" not in argv  # the story reaches the page through its own file
    assert list((desk.settings.site.episodes / "stories").glob("*.json"))


def test_a_killed_episode_s_old_names_go_with_its_story(tmp_path):
    state, site = W.State(tmp_path / STATE_NAME), _site(tmp_path)
    state.data["names"] = {EPISODE: ["old-name", "shared", "now"], "other": ["shared"]}
    stories = site.episodes / "stories"
    stories.mkdir(parents=True)
    (stories / f"{W.slug(EPISODE)}.json").write_text('{"id": "now"}', encoding="utf-8")
    assert W._episode_stories(site, state) == {"old-name": "now"}
