"""One press on the desk, all the way out: build, deploy, media removed, and the truth told."""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from civiccast_brief.file_lock import held
from civiccast_brief.review.store import ALWAYS, ReviewStore
from civiccast_brief.station import app, deploy, live
from civiccast_brief.weekly import on_site
from civiccast_brief.weekly import run as W

SECRET = "cfat_not_a_real_token_0123456789"
TARGET = deploy.Cloudflare(
    project="civiccast-brief-longmont",
    bucket="civiccast-brief-media",
    prefix="longmont/",
    media_url="https://media.example.org/longmont",
)
NAME = "2026-12-01-longmont-council"


class Wrangler:
    """Stands in for wrangler, R2 and Pages: what readers get is ``media`` and ``online``."""

    def __init__(self, site: Path) -> None:
        self.site = site
        self.media: dict[str, str] = {}
        self.online: set[str] = set()
        self.deployed: list[set[str]] = []
        self.fail: set[str] = set()
        self.log: list[str] = []

    def __call__(self, argv, env):
        argv = list(argv)[1:]
        verb = argv[2] if argv[0] == "r2" else argv[0]
        self.log.append(f"{verb} {argv[3] if argv[0] == 'r2' else ''}".strip())
        if verb in self.fail:
            return 1, f"{verb} refused, token {env.get('CLOUDFLARE_API_TOKEN')}"
        if verb == "put":
            self.media[argv[3]] = deploy.md5(Path(argv[argv.index("--file") + 1]))
        elif verb == "delete":
            assert self.online.isdisjoint({Path(argv[3]).stem}), "removed before the page was"
            self.media.pop(argv[3], None)
        else:
            self.online = set(json.loads((self.site / "index.html").read_text(encoding="utf-8")))
            self.deployed.append(self.online)
        return 0, "ok"

    def head(self, url: str) -> str | None:
        key = url.replace("https://media.example.org/", "civiccast-brief-media/")
        found = self.media.get(key)
        return f'"{found}"' if found else None


class City:
    """A desk with one published episode whose audio is made, on the live folder layout."""

    def __init__(self, tmp_path: Path) -> None:
        self.db = tmp_path / "desk.db"
        self.work = tmp_path / "runs" / "weekly"
        self.logs = tmp_path / "live" / "logs"
        self.site = W.Site(
            episodes=tmp_path / "live" / "episodes",
            media=tmp_path / "live" / "media",
            out=tmp_path / "live" / "site",
            base_url="https://longmont.example.org",
            media_base_url="https://media.example.org/longmont",
            slug="longmont",
        )
        self.settings = W.Settings(
            city=tmp_path / "cities" / "longmont", work=self.work, db=self.db, site=self.site
        )
        self.wrangler = Wrangler(self.site.out)
        self.said: list[str] = []
        self.broken: set[str] = set()
        self.during_build = lambda: None
        self.audio_starts: list[set[str]] = []
        #: Meeting id -> the episode name assemble gives it, when a redo changed it.
        self.names: dict[str, str] = {}
        self.store = ReviewStore(self.db)
        self.item = self.add("council")

    def add(self, meeting_id: str):
        folder = self.work / meeting_id
        (folder / "audio").mkdir(parents=True)
        (folder / "recap.json").write_text("{}", encoding="utf-8")
        (folder / "transcript.json").write_text(
            json.dumps(
                {"video_id": meeting_id, "source": {"video_url": f"https://v.test/{meeting_id}"}}
            ),
            encoding="utf-8",
        )
        (folder / "script.txt").write_text("[S1] hi\n", encoding="utf-8")
        (folder / "script.json").write_text(
            '[{"speaker": "S1", "text": "hi", "claim_ids": []}]', encoding="utf-8"
        )
        for file in W.AUDIO_FILES:
            (folder / "audio" / file).write_text(f"{meeting_id} {file}", encoding="utf-8")
        state = W.State(self.work / W.STATE_NAME)
        state.data["meetings"][meeting_id] = {"folder": str(folder), "done": ["episode"]}
        state.save()
        return self.store.add_item(
            meeting_id=meeting_id,
            title=meeting_id,
            meeting_date="2026-12-01",
            script="[S1] hi\n",
            checks_passed=True,
            auto_publish=True,
        )

    def press(self, action: str, item=None) -> None:
        item = item or self.item
        getattr(self.store, action)(item.id, site=ALWAYS)

    def publish(self, target=TARGET, **kw) -> int:
        options = {
            "command": self.wrangler,
            "head": self.wrangler.head,
            "token": SECRET,
            "tool": ["wrangler"],
        }
        return live.put_live(
            self.settings,
            target,
            self.said.append,
            steps=W.Steps(
                review=self._review, episode=self._episode, audio=self._audio, site=self._build
            ),
            poll_s=0.01,
            wrangler=options if isinstance(target, deploy.Cloudflare) else {},
            **kw,
        )

    def change(self, item=None):
        change = self.store.site_change((item or self.item).id)
        return change.wanted, change.state, change.reason

    def keys(self, meeting_id="council") -> set[str]:
        name = f"2026-12-01-longmont-{meeting_id}"
        return {f"civiccast-brief-media/longmont/{file}" for file in W.media_names(name)}

    def _review(self, argv) -> int:
        from civiccast_brief.review.cli import main

        return main(list(argv))

    def _audio(self, argv) -> int:
        """Makes the audio, and notes what readers could still open when it started."""
        self.audio_starts.append(set(self.wrangler.online))
        out = Path(argv[argv.index("--out") + 1])
        out.mkdir(parents=True, exist_ok=True)
        for file in W.AUDIO_FILES:
            (out / file).write_text("new", encoding="utf-8")
        return 0

    def _episode(self, argv) -> int:
        argv = list(argv)
        if argv[0] == "names":
            return 0
        item = json.loads(
            (
                Path(argv[argv.index("--article" if argv[0] == "story" else "--item") + 1])
                / "item.json"
            ).read_text(encoding="utf-8")
        )
        if item["meeting_id"] in self.broken:
            return 1
        made = {
            "id": self.names.get(item["meeting_id"], f"2026-12-01-longmont-{item['meeting_id']}"),
            "video_url": f"https://v.test/{item['meeting_id']}",
            "published": argv[argv.index("--published") + 1],
        }
        Path(argv[argv.index("--out") + 1]).write_text(json.dumps(made), encoding="utf-8")
        return 0

    def _build(self, argv) -> int:
        self.during_build()
        if "site" in self.broken:
            return 1
        shutil.rmtree(self.site.out, ignore_errors=True)
        self.site.out.mkdir(parents=True)
        (self.site.out / ".civiccast-site").write_text("ours", encoding="utf-8")
        pages = sorted(p.stem for p in self.site.episodes.glob("*.json"))
        for page in pages:
            (self.site.out / "episodes" / page).mkdir(parents=True)
            (self.site.out / "episodes" / page / "index.html").write_text(page, encoding="utf-8")
        (self.site.out / "index.html").write_text(json.dumps(pages), encoding="utf-8")
        return 0


@pytest.fixture
def city(tmp_path, monkeypatch):
    monkeypatch.setattr(
        W, "audio_ready", lambda audio: all((audio / file).is_file() for file in W.AUDIO_FILES)
    )
    for module in (W, live):
        monkeypatch.setattr(module, "is_site_output", lambda out: out.is_dir())
    city = City(tmp_path)
    yield city
    city.store.close()


# ----- Kill, Unpublish and Publish -----------------------------------------------------------


@pytest.mark.parametrize("action", ["kill", "hold"])
def test_a_withdrawn_episode_leaves_the_site_and_its_media_leaves_r2(city, action):
    other = city.add("council-study")  # its keys start with the same words
    assert city.publish() == 0
    assert city.wrangler.online == {NAME, f"{NAME}-study"}
    assert set(city.wrangler.media) == city.keys() | city.keys("council-study")

    city.press(action)
    assert city.publish() == 0
    assert city.change() == ("off", "done", "")
    assert city.wrangler.online == {f"{NAME}-study"}
    assert set(city.wrangler.media) == city.keys("council-study")
    assert sorted(p.name for p in city.site.media.iterdir()) == sorted(
        W.media_names(f"{NAME}-study")
    )
    assert (city.work / "council" / "audio" / "episode.mp3").is_file()  # the source audio stays
    assert city.store.get_item(other.id).status == "published"
    # One exact key at a time, and only after the site without the episode was deployed.
    deletes = [line for line in city.wrangler.log if line.startswith("delete")]
    assert deletes == [
        f"delete civiccast-brief-media/longmont/{file}" for file in W.media_names(NAME)
    ]
    assert city.wrangler.log[-4] == "pages"


def test_publishing_again_puts_the_page_and_the_media_back(city):
    city.publish()
    city.press("hold")
    city.publish()
    city.press("publish")
    assert city.publish() == 0
    assert city.change() == ("on", "done", "")
    assert city.wrangler.online == {NAME}
    assert set(city.wrangler.media) == city.keys()


def test_a_later_run_does_not_ask_for_the_same_removal_again(city):
    city.publish()
    city.press("kill")
    city.publish()
    city.wrangler.log.clear()
    city.publish()
    assert not [line for line in city.wrangler.log if line.startswith("delete")]


def test_media_an_episode_on_the_site_uses_is_never_removed(city):
    """Whatever the removal list says, a name the site is built with keeps its files."""
    city.publish()
    state = W.State(city.work / W.STATE_NAME, publishing=True)
    state.data["media_off"] = [NAME]
    state.save()
    assert city.publish() == 0
    assert set(city.wrangler.media) == city.keys()
    assert W.State(city.work / W.STATE_NAME).data["media_off"] == []


def _needs_audio(city, meeting_id: str):
    item = city.add(meeting_id)
    shutil.rmtree(city.work / meeting_id / "audio")
    city.store.publish(item.id, site=ALWAYS)
    return item


def test_a_killed_page_comes_down_before_any_audio_is_made(city):
    city.publish()
    new = _needs_audio(city, "newone")
    city.press("kill")
    settled = []
    make = city._audio
    city._audio = lambda argv: settled.append(city.change()) or make(argv)
    assert city.publish() == 0
    assert city.audio_starts == [set()]  # nothing of the killed page was left by then
    assert settled == [("off", "done", "")]
    assert city.change(new) == ("on", "done", "")
    assert city.wrangler.online == {f"{NAME[:-7]}newone"}


def test_a_removal_that_failed_makes_no_audio_and_is_tried_again(city):
    city.publish()
    _needs_audio(city, "newone")
    city.press("kill")
    city.wrangler.fail = {"pages"}
    assert city.publish() == 1
    assert city.audio_starts == []
    assert city.change()[:2] == ("off", "failed")
    city.wrangler.fail = set()
    assert city.publish() == 0
    assert city.change() == ("off", "done", "")


def test_a_renamed_episode_leaves_no_old_page_or_media(city):
    city.publish()
    city.names["council"] = "2026-12-02-longmont-council"
    state = W.State(city.work / W.STATE_NAME, publishing=True)
    state.data["built_from"]["council"] = "older text"
    state.save()
    assert city.publish() == 0
    assert city.wrangler.online == {"2026-12-02-longmont-council"}
    assert not city.keys() & set(city.wrangler.media)
    city.press("kill")
    assert city.publish() == 0
    assert city.wrangler.online == set() and city.wrangler.media == {}


def test_a_renamed_episode_s_old_name_stays_when_another_meeting_uses_it(city):
    city.publish()
    other = city.add("other")
    city.names = {"council": "2026-12-02-longmont-council", "other": NAME}
    state = W.State(city.work / W.STATE_NAME, publishing=True)
    state.data["built_from"]["council"] = "older text"
    state.save()
    assert city.publish() == 0
    assert city.wrangler.online == {"2026-12-02-longmont-council", NAME}
    assert city.keys() <= set(city.wrangler.media)
    city.press("kill")
    assert city.publish() == 0
    assert city.wrangler.online == {NAME}
    assert city.change() == ("off", "done", "")
    assert city.store.get_item(other.id).status == "published"


def test_a_page_left_by_an_older_rename_goes_with_the_kill(city):
    """Before names were kept, a renamed episode's old page stayed and nothing knew it."""
    city.publish()
    old = city.site.episodes / "2026-11-30-longmont-council.json"
    old.write_text(
        json.dumps({"id": old.stem, "video_url": "https://v.test/council"}), encoding="utf-8"
    )
    city.press("kill")
    assert city.publish() == 0
    assert city.change() == ("off", "done", "")
    assert city.wrangler.online == set()


def test_off_the_site_is_never_said_while_a_page_of_the_meeting_is_built(city):
    city.publish()
    build = city._build

    def leaves_a_page(argv) -> int:
        code = build(argv)
        page = city.site.out / "episodes" / NAME
        page.mkdir(parents=True, exist_ok=True)
        (page / "index.html").write_text("still here", encoding="utf-8")
        return code

    city._build = leaves_a_page
    city.press("kill")
    assert city.publish() == 1
    assert city.change() == ("off", "failed", f"the site still has its page episodes/{NAME}")


def test_a_media_copy_that_fails_leaves_no_page_behind(city, monkeypatch):
    copy = shutil.copyfile

    def refuses(source, target, **kw):
        if str(target).endswith(".vtt"):
            raise PermissionError("file in use")
        return copy(source, target, **kw)

    monkeypatch.setattr(W.shutil, "copyfile", refuses)
    assert city.publish() == 1
    assert city.wrangler.online == set()


def test_the_local_copy_goes_before_the_r2_one_so_nothing_can_upload_it_again(city):
    city.publish()
    city.press("kill")
    city.wrangler.fail = {"delete"}
    city.publish()
    assert list(city.site.media.iterdir()) == []
    city.wrangler.fail = set()
    city.wrangler.log.clear()
    assert city.publish() == 0
    assert not [line for line in city.wrangler.log if line.startswith("put")]
    assert city.wrangler.media == {}


def test_a_copy_of_a_live_city_changes_nothing_and_says_why(city):
    city.press("kill")
    script = Path("C:/old/weekly-longmont.ps1")
    asked = []

    def disabled(argv):
        asked.append(argv)
        action = "pwsh.exe -File C:\\old\\weekly-longmont.ps1"
        return 0, json.dumps({"tasks": [{"enabled": False, "action": action}]}), ""

    assert city.publish(live_script=script, task_runner=disabled) == 1
    assert asked and city.wrangler.log == [] and not city.site.out.exists()
    wanted, state, reason = city.change()
    assert (wanted, state) == ("off", "failed")
    assert "no enabled scheduled task" in reason

    def enabled(argv):
        code, out, err = disabled(argv)
        return code, out.replace("false", "true"), err

    assert city.publish(live_script=script, task_runner=enabled) == 0


# ----- what the site holds now ----------------------------------------------------------------


def _held_by_site(city) -> dict[str, str] | None:
    return on_site.read(W.State(city.work / W.STATE_NAME).data, city.logs).items


def _weekly_hand_over(city) -> None:
    """The weekly run's own site step: it builds, and its script deploys later."""
    steps = W.Steps(review=city._review, episode=city._episode, audio=city._audio, site=city._build)
    W.locked_publish(W.Report(), steps, city.settings)


def test_each_deploy_that_worked_is_what_the_site_holds(city):
    assert _held_by_site(city) is None
    city.publish()
    text = city.item.content_hash
    assert _held_by_site(city) == {"episode:council": text}
    city.press("kill")
    city.wrangler.fail = {"pages"}
    city.publish()
    assert _held_by_site(city) == {"episode:council": text}
    city.wrangler.fail = set()
    city.publish()
    assert _held_by_site(city) == {}


def test_a_weekly_script_counts_only_once_its_log_says_it_deployed(city):
    city.publish()
    first = _held_by_site(city)
    city.press("hold")
    log = _log(city, 3, "weekly run exit code 0")
    _weekly_hand_over(city)
    assert _held_by_site(city) == first
    log.write_text("weekly run exit code 0\ndeploy exit code 1\n", encoding="utf-8")
    assert _held_by_site(city) == first
    log.write_text("weekly run exit code 0\ndeploy exit code 0\n", encoding="utf-8")
    assert _held_by_site(city) == {}
    # The next hand-over fails to deploy: what the last good one put online still counts.
    city.press("publish")
    _weekly_hand_over(city)
    _log(city, 0.05, "weekly run exit code 0", "deploy exit code 1")
    assert _held_by_site(city) == {}


def test_a_windows_error_is_said_in_plain_words_and_kept_in_the_output(city, monkeypatch):
    city.publish()
    city.press("kill")

    def in_use(*args):
        raise PermissionError(13, "The process cannot access the file", "C:/x/index.html")

    monkeypatch.setattr(live, "_deploy", in_use)
    city.publish()
    assert "another program may be using it" in city.change()[2]
    assert "Errno" not in city.change()[2]
    assert any("[Errno 13]" in line for line in city.said)


# ----- meetings that share a day --------------------------------------------------------------

BASE = "2026-11-11-longmont-board-of-education"


@pytest.fixture
def two_meetings(city):
    """One board, one day: a Regular Meeting and a Study Session, both published."""
    other = city.add("zstudy")
    state = W.State(city.work / W.STATE_NAME)
    for meeting, title in (("council", "Regular Meeting"), ("zstudy", "Study Session")):
        _recap(city, meeting)
        state.data["meetings"][meeting]["title"] = title
    state.save()
    assemble = city._episode

    def named(argv) -> int:
        argv = list(argv)
        if argv[0] == "names":
            return 0
        item = json.loads((Path(argv[argv.index("--item") + 1]) / "item.json").read_text("utf-8"))
        slug = argv[argv.index("--slug") + 1] if "--slug" in argv else BASE
        city.names[item["meeting_id"]] = slug
        return assemble(argv)

    city._episode = named
    assert city.publish() == 0
    assert _pages(city) == {BASE: "council", f"{BASE}-study-session": "zstudy"}
    return other


def _recap(city, meeting: str) -> None:
    recap = {"meeting_date": "November 11, 2026", "body": "Board of Education"}
    (city.work / meeting / "recap.json").write_text(
        json.dumps({**recap, "video_id": meeting}), encoding="utf-8"
    )


def _pages(city) -> dict[str, str]:
    """Page name -> the meeting whose video it shows."""
    files = city.site.episodes.glob("*.json")
    return {f.stem: json.loads(f.read_text("utf-8"))["video_url"].rsplit("/", 1)[1] for f in files}


def _edited(city, meeting: str) -> None:
    state = W.State(city.work / W.STATE_NAME, publishing=True)
    state.data["built_from"][meeting] = "older text"
    state.save()


@pytest.mark.parametrize("recap", ["missing", "unreadable"])
def test_a_meeting_never_takes_the_page_of_one_whose_run_cannot_be_read(city, two_meetings, recap):
    file = city.work / "council" / "recap.json"
    file.unlink() if recap == "missing" else file.write_text("{half", encoding="utf-8")
    _edited(city, "zstudy")
    city.publish()
    assert _pages(city) == {BASE: "council", f"{BASE}-study-session": "zstudy"}
    # Not built before either: the first page of a second meeting stays off the other's name.
    state = W.State(city.work / W.STATE_NAME, publishing=True)
    state.data["built"].pop("zstudy")
    state.save()
    (city.site.episodes / f"{BASE}-study-session.json").unlink()
    city.publish()
    assert _pages(city) == {BASE: "council", f"{BASE}-study-session": "zstudy"}


def test_a_meeting_keeps_its_page_name_while_the_other_is_off_the_desk(city, two_meetings):
    city.press("hold")
    city.publish()
    _edited(city, "zstudy")
    city.publish()
    assert _pages(city) == {f"{BASE}-study-session": "zstudy"}
    city.press("publish")
    city.publish()
    assert _pages(city) == {BASE: "council", f"{BASE}-study-session": "zstudy"}


@pytest.fixture
def two_videos(city):
    """Two videos of one meeting share one page; the page holds the one returned first."""
    other = city.add("second")
    city.names = {"council": NAME, "second": NAME}
    city.publish()
    shown = _pages(city)[NAME]
    return (other, "council") if shown == "second" else (city.item, "second")


def test_a_killed_video_s_shared_page_is_down_before_the_other_s_audio_is_made(city, two_videos):
    killed, stays = two_videos
    shutil.rmtree(city.work / stays / "audio")
    city.press("kill", killed)
    assert city.publish() == 0
    assert city.audio_starts == [set()]
    assert city.change(killed) == ("off", "done", "")
    assert _pages(city) == {NAME: stays}
    assert city.wrangler.online == {NAME} and city.keys() == set(city.wrangler.media)


def test_a_killed_video_s_shared_page_is_down_when_the_other_cannot_be_built(city, two_videos):
    killed, stays = two_videos
    shutil.rmtree(city.work / stays / "audio")
    city._audio = lambda argv: 1
    city.press("kill", killed)
    assert city.publish() == 1  # the other video's failure is said
    assert city.wrangler.online == set() and city.wrangler.media == {}
    assert city.change(killed) == ("off", "done", "")


def test_a_shared_page_that_still_shows_the_killed_video_is_never_called_off(
    city, two_videos, monkeypatch
):
    killed, stays = two_videos
    shutil.rmtree(city.work / stays / "audio")
    city._audio = lambda argv: 1
    monkeypatch.setattr(W, "_withdraw_page", lambda *args: None)
    city.press("kill", killed)
    city.publish()
    assert city.change(killed) == ("off", "failed", f"the site still has its page episodes/{NAME}")
    assert _held_by_site(city)[f"episode:{killed.meeting_id}"] == ""


# ----- failures are said, never hidden -------------------------------------------------------


def test_a_failed_deploy_leaves_the_media_and_says_the_page_is_still_up(city):
    city.publish()
    city.press("kill")
    city.wrangler.fail = {"pages"}
    assert city.publish() == 1
    wanted, state, reason = city.change()
    assert (wanted, state) == ("off", "failed")
    assert "Pages deploy failed" in reason
    assert SECRET not in reason and SECRET not in "\n".join(city.said)
    assert set(city.wrangler.media) == city.keys()
    assert city.wrangler.online == {NAME}

    city.wrangler.fail = set()
    assert city.publish() == 0  # the retry still knows which media to remove
    assert city.change() == ("off", "done", "")
    assert city.wrangler.media == {}


def test_a_failed_media_removal_says_the_page_is_down_but_the_audio_is_not(city):
    city.publish()
    city.press("kill")
    city.wrangler.fail = {"delete"}
    assert city.publish() == 1
    wanted, state, reason = city.change()
    assert (wanted, state) == ("off", "failed")
    assert reason.startswith("the page is down, but its audio is still online")
    assert SECRET not in reason
    city.wrangler.fail = set()
    assert city.publish() == 0
    assert city.change() == ("off", "done", "")
    assert city.wrangler.media == {}


def test_a_failed_build_deploys_nothing_and_says_so(city):
    city.publish()
    city.press("kill")
    city.wrangler.log.clear()
    city.broken = {"site"}
    assert city.publish() == 1
    assert city.wrangler.log == []
    assert city.change()[1:] == ("failed", "site build failed")


def test_another_item_s_failure_does_not_keep_a_killed_one_online(city):
    city.publish()
    bad = city.add("broken")
    city.store.publish(bad.id, site=ALWAYS)
    city.broken = {"broken"}
    city.press("kill")
    assert city.publish() == 1  # the run says something failed
    assert city.change() == ("off", "done", "")
    assert city.wrangler.online == set()
    wanted, state, reason = city.change(bad)
    assert (wanted, state) == ("on", "failed")
    assert reason == "episode assemble failed"


def test_a_first_story_killed_before_it_ever_went_out_is_off_the_site(city):
    city.press("kill")
    assert city.publish() == 0
    assert city.change() == ("off", "done", "")
    assert city.wrangler.log == []


def test_a_crash_is_recorded_as_a_failure(city):
    def crash() -> None:
        raise RuntimeError("disk gone")

    city.publish()
    city.press("kill")
    city.during_build = crash
    with pytest.raises(RuntimeError):
        city.publish()
    assert city.change()[1:] == ("failed", "RuntimeError: disk gone")


def test_a_press_during_the_run_stays_open_for_the_next_one(city):
    city.publish()
    city.press("hold")
    city.during_build = lambda: city.press("publish")
    city.publish()
    assert city.change()[:2] == ("on", "waiting")
    city.during_build = lambda: None
    city.publish()
    assert city.change() == ("on", "done", "")
    assert set(city.wrangler.media) == city.keys()


def test_a_kill_before_the_deploy_keeps_the_story_off_the_site(city):
    """The update was started by its Publish, and the Kill comes while the site is built."""

    def kill_once() -> None:
        city.during_build = lambda: None
        city.press("kill")

    city.during_build = kill_once
    assert city.publish() == 0
    assert city.wrangler.deployed == [set()]  # the build that had it was never deployed
    assert city.wrangler.media == {}
    assert city.change() == ("off", "done", "")


def test_a_kill_while_audio_is_made_is_done_before_that_episode_goes_out(city):
    city.publish()
    new = _needs_audio(city, "newone")
    first = city.add("first")
    city.press("kill", first)
    make = city._audio

    def audio(argv) -> int:
        city.press("kill", new)
        return make(argv)

    city._audio = audio
    assert city.publish() == 0
    assert city.change(new) == ("off", "done", "")
    assert all(pages == {NAME} for pages in city.wrangler.deployed)
    assert set(city.wrangler.media) == city.keys()


# ----- the weekly run ------------------------------------------------------------------------


def _in_thread(city) -> tuple[threading.Thread, list[int]]:
    codes: list[int] = []
    thread = threading.Thread(target=lambda: codes.append(city.publish()), daemon=True)
    thread.start()
    return thread, codes


def _until(ready) -> None:
    deadline = time.monotonic() + 10
    while not ready() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert ready()


def test_it_waits_while_the_weekly_publish_step_holds_the_lock(city):
    with held(W.publish_lock(city.db), who="weekly", waiting="waiting"):
        thread, codes = _in_thread(city)
        _until(lambda: any("waiting for the weekly run" in line for line in city.said))
        assert city.wrangler.log == []
    thread.join(10)
    assert codes == [0]


def _weekly_script(city, *lines: str, started: datetime) -> Path:
    """The weekly script's Python part has ended; its log goes on while it uploads and deploys."""
    W.locked_publish(
        W.Report(), W.Steps(review=city._review, episode=city._episode, site=city._build),
        city.settings,
    )  # fmt: skip
    city.logs.mkdir(parents=True, exist_ok=True)
    log = city.logs / f"{started:%Y-%m-%d_%H%M}.log"
    log.write_text("\n".join(["weekly run started", *lines]), encoding="utf-8")
    return log


@pytest.mark.parametrize(
    "end", ["deploy exit code 0", "upload failed for longmont/x.mp3", "nothing deployed"]
)
def test_it_waits_for_the_weekly_script_s_own_upload_and_deploy(city, end):
    log = _weekly_script(city, "weekly run exit code 0", started=datetime.now())
    thread, codes = _in_thread(city)
    _until(lambda: any("still deploying" in line for line in city.said))
    assert city.wrangler.log == []
    with log.open("a", encoding="utf-8") as handle:
        handle.write(f"\n{end}\n")
    thread.join(10)
    assert codes == [0]


def test_a_weekly_script_that_died_does_not_block_for_ever(city):
    log = _weekly_script(city, "weekly run exit code 0", started=datetime.now())
    old = time.time() - live.SILENT.total_seconds() - 60
    os.utime(log, (old, old))
    assert city.publish() == 0


def _log(city, hours_ago: float, *lines: str, prefix: str = "") -> Path:
    city.logs.mkdir(parents=True, exist_ok=True)
    started = datetime.now() - timedelta(hours=hours_ago)
    log = city.logs / f"{prefix}{started:%Y-%m-%d_%H%M}.log"
    log.write_text("\n".join(["weekly run started", *lines]), encoding="utf-8")
    return log


def _ends(city, log: Path) -> None:
    """The desk waits for this script, holding no lock, and goes on when its log ends."""
    thread, codes = _in_thread(city)
    _until(lambda: any("still deploying" in line for line in city.said))
    assert city.wrangler.log == []
    with held(W.publish_lock(city.db), who="weekly", waiting="the desk holds the lock"):
        pass
    with log.open("a", encoding="utf-8") as handle:
        handle.write("\ndeploy exit code 0\n")
    thread.join(10)
    assert codes == [0]


def test_it_waits_for_a_script_whose_python_crashed_before_the_hand_over(city):
    _ends(city, _log(city, 3, "Traceback", "weekly run exit code 1"))


def test_a_newer_finished_log_does_not_hide_a_script_that_is_deploying(city):
    log = _log(city, 3, "weekly run exit code 0")
    _log(city, 1, "publish exit code 0", "deploy exit code 0", prefix="publish-")
    _ends(city, log)


def test_the_moment_between_the_lock_and_the_script_s_exit_line_is_covered(city, monkeypatch):
    monkeypatch.setattr(live, "HAND_OVER", timedelta(seconds=1))
    _weekly_script(city, started=datetime.now())
    began = time.monotonic()
    assert city.publish() == 0
    assert time.monotonic() - began >= 0.9


def test_a_weekly_run_that_is_still_writing_meetings_does_not_hold_it_up(city):
    city.publish()
    _log(city, 1, "2026-12-20 City Council")
    city.press("kill")
    assert city.publish() == 0
    assert city.change() == ("off", "done", "")


# ----- the folder target and the command line ------------------------------------------------


def test_a_folder_site_drops_the_page_then_the_media(city, tmp_path):
    web = live.Folder(tmp_path / "www", tmp_path / "www-media")
    assert city.publish(web) == 0
    assert (web.media_out / f"{NAME}.mp3").is_file()
    city.press("kill")
    assert city.publish(web) == 0
    assert [p.name for p in web.media_out.iterdir()] == [deploy.MANIFEST]
    assert json.loads((web.out / "index.html").read_text(encoding="utf-8")) == []
    assert city.change() == ("off", "done", "")


def test_the_command_line_reads_both_halves(monkeypatch, tmp_path):
    city_dir = tmp_path / "longmont"
    city_dir.mkdir()
    (city_dir / "city.json").write_text(
        json.dumps({"slug": "longmont", "name": "Longmont"}), encoding="utf-8"
    )
    seen = {}
    (city_dir / "roster.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        live,
        "put_live",
        lambda settings, target, say, **kw: seen.update(s=settings, t=target, **kw) or 0,
    )
    code = app.main(
        ["publish", "cloudflare", "--city", str(city_dir), "--work", "w", "--db", "desk.db",
         "--episodes", "e", "--media", "m", "--site-out", "s",
         "--base-url", "https://longmont.example.org",
         "--media-base-url", "https://media.example.org/longmont",
         "--audio-engine", "gemini", "--audio-fallback-engine", "lfm3",
         "--project", "p", "--bucket", "b-1", "--prefix", "longmont/",
         "--live-script", "C:/w/weekly-longmont.ps1"]
    )  # fmt: skip
    assert code == 0
    assert seen["live_script"] == Path("C:/w/weekly-longmont.ps1")
    assert seen["t"] == deploy.Cloudflare(
        "p", "b-1", "longmont/", "https://media.example.org/longmont", None
    )
    site = seen["s"].site
    assert (site.slug, site.audio_engine, site.audio_fallback_engine) == (
        "longmont", "gemini", "lfm3",
    )  # fmt: skip


def test_a_published_story_the_site_cannot_use_is_told_on_the_desk_with_why(city):
    real_episode, real_build = city._episode, city._build

    def episode(argv) -> int:
        if argv[0] != "story":
            return real_episode(argv)
        Path(argv[argv.index("--out") + 1]).write_text('{"id": "council"}', encoding="utf-8")
        return 0

    def build(argv) -> int:
        said = {"stories/council.json": "recap.claims[1]: text is too long"}
        Path(argv[argv.index("--left-out") + 1]).write_text(json.dumps(said), encoding="utf-8")
        return real_build(argv)

    city._episode, city._build = episode, build
    story = city.store.add_item(
        kind="article",
        meeting_id="council",
        title="Council story",
        meeting_date="2026-12-01",
        article={
            "headline": "Council story",
            "sections": [{"heading": "", "paragraphs": [{"text": "It met.", "cites": []}]}],
        },
        checks_passed=False,
    )
    city.press("publish", story)
    assert city.publish() == 1
    wanted, state, reason = city.change(story)
    assert (wanted, state) == ("on", "failed")
    assert reason == "its story is not on the site: recap.claims[1]: text is too long"


def test_a_takedown_counts_as_done_only_after_a_deploy_that_worked(city):
    def withdrawing() -> bool:
        state = W.State(city.work / W.STATE_NAME, publishing=True)
        W._settle_withdrawal(city.site, state)
        return state.data["withdrawing"]

    city.press("publish")
    assert city.publish() == 0
    assert not withdrawing()
    city.press("kill")
    city.wrangler.fail = {"pages"}
    assert city.publish() == 1
    assert withdrawing()
    city.wrangler.fail = set()
    assert city.publish() == 0
    assert not withdrawing()


# ----- An episode whose script was made from the story ------------------------------------------


@pytest.fixture
def story(city):
    """The council's published story, which the script of its episode was made from."""
    item = city.store.add_item(
        kind="article",
        meeting_id="council",
        title="council",
        meeting_date="2026-12-01",
        article={"headline": "Trees", "sections": [{"paragraphs": [{"text": "a", "cites": []}]}]},
        checks_passed=True,
        auto_publish=True,
    )
    _made_from(city, item)
    return item


def _made_from(city, item) -> None:
    city.store.replace_staged(
        "council", kind="episode", passed=True, report="", script="[S1] hi\n",
        story_hash=item.content_hash,
    )  # fmt: skip


def _story_becomes(city, item, how: str) -> None:
    if how == "edited":
        article = {**item.article, "headline": "More trees"}
        city.store.update_content(item.id, article=article, republish=True, site=ALWAYS)
    elif how == "in review":
        city.store.update_content(item.id, article={**item.article, "headline": "More trees"})
    else:
        city.press(how, item)


def _council_page(city) -> bool:
    return (city.site.episodes / "2026-12-01-longmont-council.json").is_file()


def _no_alarm(city) -> None:
    from civiccast_brief.review import plain
    from civiccast_brief.weekly import on_site

    site = on_site.read(W.State(city.work / W.STATE_NAME).data, city.logs)
    for item_id, change in city.store.site_changes().items():
        line = plain.site_line(change, city.store.get_item(item_id), site, going="")
        assert line is None or line.state != "failed", line


def test_an_episode_leaves_the_site_with_its_killed_story(city, story):
    assert city.publish() == 0
    assert _council_page(city) and city.keys() <= set(city.wrangler.media)
    _story_becomes(city, story, "kill")
    assert city.publish() == 0
    assert not _council_page(city)
    assert not city.keys() & set(city.wrangler.media)
    city.press("publish")  # pressing Publish on the episode does not bring it back, or fail
    assert city.publish() == 0
    assert not _council_page(city)
    assert city.change()[:2] == ("on", "done")
    _no_alarm(city)


@pytest.mark.parametrize("how", ["hold", "in review", "edited"])
def test_an_episode_on_the_site_stays_when_its_story_waits_or_was_edited(city, story, how):
    assert city.publish() == 0
    _story_becomes(city, story, how)
    # A new script of the old story: it would be built and voiced without the gate.
    city.store.replace_staged(
        "council", kind="episode", passed=True, report="", script="[S1] hello\n",
        story_hash=story.content_hash,
    )  # fmt: skip
    city.press("publish")
    before = (city.site.episodes / "2026-12-01-longmont-council.json").read_bytes()
    city.said.clear()
    assert city.publish() == 0
    assert (city.site.episodes / "2026-12-01-longmont-council.json").read_bytes() == before
    assert city.audio_starts == []
    [said] = [line for line in city.said if line.startswith("council: its story")]
    assert ("--redo council --audio" in said) == (how == "edited")
    assert city.change()[1] == "done"
    _no_alarm(city)


@pytest.mark.parametrize("how", ["kill", "hold", "in review", "edited"])
def test_an_episode_whose_story_changed_first_is_neither_voiced_nor_built(city, story, how):
    shutil.rmtree(city.work / "council" / "audio")
    _story_becomes(city, story, how)
    city.press("publish")
    assert city.publish() == 0
    assert city.audio_starts == [] and not _council_page(city)
    _no_alarm(city)
    # Made again from the story there now, it goes on.
    if how == "edited":
        _made_from(city, city.store.get_item(story.id))
        assert city.publish() == 0
        assert _council_page(city)


def test_an_episode_made_from_a_recap_does_not_follow_the_story(city, story):
    city.store.replace_staged("council", kind="episode", passed=True, report="", script="[S1] hi\n")
    _story_becomes(city, story, "edited")
    assert city.publish() == 0
    assert _council_page(city)
