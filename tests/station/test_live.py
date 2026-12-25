"""One press on the desk, all the way out: build, deploy, media removed, and the truth told."""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from civiccast_brief.file_lock import held
from civiccast_brief.review.store import ReviewStore
from civiccast_brief.station import app, deploy, live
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
        self.store = ReviewStore(self.db)
        self.item = self.add("council")

    def add(self, meeting_id: str):
        folder = self.work / meeting_id
        (folder / "audio").mkdir(parents=True)
        (folder / "recap.json").write_text("{}", encoding="utf-8")
        (folder / "transcript.json").write_text(
            json.dumps({"video_id": meeting_id}), encoding="utf-8"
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
        getattr(self.store, action)(item.id)
        self.store.want_on_site(item.id)

    def publish(self, target=TARGET) -> int:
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
                review=self._review, episode=self._episode, audio=lambda argv: 1, site=self._build
            ),
            poll_s=0.01,
            wrangler=options if isinstance(target, deploy.Cloudflare) else {},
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

    def _episode(self, argv) -> int:
        argv = list(argv)
        if argv[0] == "names":
            return 0
        item = json.loads(
            (Path(argv[argv.index("--item") + 1]) / "item.json").read_text(encoding="utf-8")
        )
        if item["meeting_id"] in self.broken:
            return 1
        made = {
            "id": f"2026-12-01-longmont-{item['meeting_id']}",
            "published": argv[argv.index("--published") + 1],
        }
        Path(argv[argv.index("--out") + 1]).write_text(json.dumps(made), encoding="utf-8")
        return 0

    def _build(self, argv) -> int:
        self.during_build()
        if "site" in self.broken:
            return 1
        self.site.out.mkdir(parents=True, exist_ok=True)
        (self.site.out / ".civiccast-site").write_text("ours", encoding="utf-8")
        pages = sorted(p.stem for p in self.site.episodes.glob("*.json"))
        (self.site.out / "index.html").write_text(json.dumps(pages), encoding="utf-8")
        return 0


@pytest.fixture
def city(tmp_path, monkeypatch):
    monkeypatch.setattr(W, "audio_ready", lambda audio: True)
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
    city.store.want_on_site(bad.id)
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


def test_a_weekly_run_that_is_still_writing_meetings_does_not_hold_it_up(city):
    _weekly_script(
        city, "weekly run exit code 0", "deploy exit code 0",
        started=datetime.now() - timedelta(days=7),
    )  # fmt: skip
    city.publish()
    # Log names hold whole minutes, so this week's run is put clear of last week's hand-over.
    log = city.logs / f"{datetime.now() + timedelta(minutes=2):%Y-%m-%d_%H%M}.log"
    log.write_text("weekly run started\n2026-12-20 City Council", encoding="utf-8")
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
        live, "put_live", lambda settings, target, say: seen.update(s=settings, t=target) or 0
    )
    code = app.main(
        ["publish", "cloudflare", "--city", str(city_dir), "--work", "w", "--db", "desk.db",
         "--episodes", "e", "--media", "m", "--site-out", "s",
         "--base-url", "https://longmont.example.org",
         "--media-base-url", "https://media.example.org/longmont",
         "--audio-engine", "gemini", "--audio-fallback-engine", "lfm3",
         "--project", "p", "--bucket", "b-1", "--prefix", "longmont/"]
    )  # fmt: skip
    assert code == 0
    assert seen["t"] == deploy.Cloudflare(
        "p", "b-1", "longmont/", "https://media.example.org/longmont", None
    )
    site = seen["s"].site
    assert (site.slug, site.audio_engine, site.audio_fallback_engine) == (
        "longmont", "gemini", "lfm3",
    )  # fmt: skip
