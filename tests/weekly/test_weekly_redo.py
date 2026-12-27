"""A redo: run one meeting again and replace the content of the items it already has."""

import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from test_weekly_run import COUNCIL, Fake, _settings

from civiccast_brief.review.store import ReviewStore
from civiccast_brief.weekly.find import Found
from civiccast_brief.weekly.run import STATE_NAME, run_week

LAST = date(2026, 12, 1)
MEETING = Found(
    COUNCIL,
    date(2026, 12, 1),
    "Lafayette City Council December 1, 2026",
    "p",
    "TaMlpIthfec",
)
ARTICLE = {
    "headline": "Council hears the budget",
    "sections": [{"paragraphs": [{"text": "The council met.", "cites": ["00:01"]}]}],
}


def _desk(tmp_path):
    return tmp_path / "desk.db"


def _add_episode(db, *, publish=True):
    with ReviewStore(db) as store:
        return store.add_item(
            meeting_id=MEETING.video,
            title="Old title",
            meeting_date="December 1, 2026",
            speakers={"S1": "unknown"},
            recap="old recap",
            script="old script",
            checks_passed=True,
            auto_publish=publish,
        )


def _add_article(db, *, publish=True):
    with ReviewStore(db) as store:
        return store.add_item(
            kind="article",
            meeting_id=MEETING.video,
            title="Old headline",
            meeting_date="December 1, 2026",
            article=ARTICLE,
            checks_passed=True,
            auto_publish=publish,
        )


def test_redo_replaces_an_existing_episodes_content_and_keeps_its_id(tmp_path):
    db = _desk(tmp_path)
    item = _add_episode(db)
    with ReviewStore(db) as store:
        replaced = store.replace_staged(
            MEETING.video,
            kind="episode",
            passed=True,
            report="PASS",
            speakers={"S1": "Mayor A"},
            recap="new recap",
            script="new script",
            auto_publish=True,
        )
    assert replaced.id == item.id
    assert replaced.recap == "new recap"
    assert replaced.script == "new script"
    assert replaced.speakers == {"S1": "Mayor A"}
    assert replaced.status == "published"
    assert replaced.published_hash == replaced.content_hash


def test_redo_replaces_an_existing_articles_content_and_keeps_its_id(tmp_path):
    db = _desk(tmp_path)
    item = _add_article(db)
    new_article = {**ARTICLE, "headline": "New headline"}
    with ReviewStore(db) as store:
        replaced = store.replace_staged(
            MEETING.video,
            kind="article",
            passed=True,
            report="PASS",
            article=new_article,
            auto_publish=True,
        )
    assert replaced.id == item.id
    assert replaced.article["headline"] == "New headline"
    assert replaced.status == "published"


def test_a_published_item_that_passes_its_recheck_is_published_again(tmp_path):
    db = _desk(tmp_path)
    item = _add_episode(db)
    with ReviewStore(db) as store:
        store.hold(item.id)
        replaced = store.replace_staged(
            MEETING.video, kind="episode", passed=True, report="PASS", recap="r", script="s"
        )
    assert replaced.status == "published"


def test_a_held_item_never_published_stays_held_when_the_redo_passes(tmp_path):
    db = _desk(tmp_path)
    item = _add_episode(db, publish=False)
    with ReviewStore(db) as store:
        store.hold(item.id)
        replaced = store.replace_staged(
            MEETING.video, kind="episode", passed=True, report="PASS", recap="r", script="s"
        )
    assert replaced.status == "held"


def test_a_held_item_that_was_published_is_published_when_the_redo_passes(tmp_path):
    db = _desk(tmp_path)
    item = _add_episode(db)  # published, then held by an editor
    with ReviewStore(db) as store:
        store.hold(item.id)
        replaced = store.replace_staged(
            MEETING.video, kind="episode", passed=True, report="PASS", recap="r", script="s"
        )
    assert replaced.status == "published"


def test_a_failing_redo_waits_in_review_and_is_not_published(tmp_path):
    db = _desk(tmp_path)
    item = _add_episode(db)
    with ReviewStore(db) as store:
        replaced = store.replace_staged(
            MEETING.video, kind="episode", passed=False, report="FAIL", recap="r", script="s"
        )
    assert replaced.id == item.id
    assert replaced.status == "review"
    assert replaced.published_hash is None


def test_a_redo_of_an_unknown_video_id_errors(tmp_path):
    fake = Fake()
    settings = replace(_settings(tmp_path), redo=("zzzzzzzzzzz",))
    report = run_week(settings, [MEETING], LAST, fake.steps())
    assert report.failed == 1
    assert any("redo zzzzzzzzzzz" in line for line in report.lines)
    assert not fake.calls


def test_a_redo_runs_a_done_meeting_and_leaves_other_meetings_state_alone(tmp_path):
    fake = Fake()
    settings = _settings(tmp_path)
    settings.work.mkdir()
    other_key = "youtube:OTHEROTHER1"
    old_folder = settings.work / "2026-12-01-city-council-tamlpithfec"
    old_folder.mkdir()
    (old_folder / "recap.json").write_text("old run", encoding="utf-8")
    state = {
        "meetings": {
            "youtube:TaMlpIthfec": {
                "status": "done",
                "folder": str(old_folder),
                "done": ["documents", "roster", "recap", "script", "episode", "article"],
            },
            other_key: {"status": "done", "folder": "elsewhere", "done": ["recap"]},
        },
        "roundups": {},
    }
    (settings.work / STATE_NAME).write_text(json.dumps(state), encoding="utf-8")
    settings = replace(settings, redo=("TaMlpIthfec",))

    report = run_week(settings, [MEETING], LAST, fake.steps())

    assert report.failed == 0, report.lines
    assert any(line.startswith("redo TaMlpIthfec: replaced") for line in report.lines)
    saved = json.loads((settings.work / STATE_NAME).read_text(encoding="utf-8"))
    assert saved["meetings"][other_key] == state["meetings"][other_key]
    assert saved["meetings"]["youtube:TaMlpIthfec"]["status"] == "done"
    assert saved["meetings"]["youtube:TaMlpIthfec"]["done"] == [
        "roster",
        "recap",
        "article",
        "script",
        "episode",
    ]
    # The earlier run folder is left as it was; the state names the redo's own folder.
    assert (old_folder / "recap.json").read_text(encoding="utf-8") == "old run"
    folder = Path(saved["meetings"]["youtube:TaMlpIthfec"]["folder"])
    assert folder.parent == settings.work / "redo"
    assert (folder / "recap.json").is_file()


def test_a_redo_stages_with_the_redo_flag_even_when_items_are_on_the_desk(tmp_path):
    fake = Fake()
    settings = _settings(tmp_path)
    _add_episode(_desk(tmp_path))
    _add_article(_desk(tmp_path))
    settings = replace(settings, redo=(MEETING.video,))

    report = run_week(settings, [MEETING], LAST, fake.steps())

    assert report.failed == 0, report.lines
    stages = [argv for step, argv in fake.calls if argv[0] == "stage"]
    assert len(stages) == 2
    assert all("--redo" in argv for argv in stages)


def test_a_redo_without_audio_replaces_the_story_and_keeps_the_episodes_run(tmp_path):
    with_audio = _settings(tmp_path)
    article = _add_article(_desk(tmp_path))
    assert run_week(with_audio, [MEETING], LAST, Fake().steps()).failed == 0
    path = with_audio.work / STATE_NAME
    [first] = json.loads(path.read_text(encoding="utf-8"))["meetings"].values()
    episode = _add_episode(_desk(tmp_path))
    settings = replace(with_audio, audio=False, roundups=False, redo=(MEETING.video,))

    for _ in range(2):  # a second redo still knows where the episode was made
        fake = Fake()
        report = run_week(settings, [MEETING], LAST, fake.steps())
        assert report.failed == 0, report.lines
        assert fake.names() == [("meeting", "run"), ("article", "skill"), ("article", "stage")]
        said = f"redo {MEETING.video}: replaced item {article.id} (article): article published"
        assert said in report.lines
        [entry] = json.loads(path.read_text(encoding="utf-8"))["meetings"].values()
        assert "episode" not in entry["done"] and "script" not in entry["done"]
        assert entry["folder"] != first["folder"]
        assert entry["episode_folder"] == first["folder"]
        assert entry["script_json"] == first["script_json"]
    with ReviewStore(_desk(tmp_path)) as store:
        assert store.get_item(episode.id).script == "old script"


def _entry(settings):
    path = settings.work / STATE_NAME
    [entry] = json.loads(path.read_text(encoding="utf-8"))["meetings"].values()
    return entry


@pytest.mark.parametrize("why", ["script", "episode", "no facts", "held", "changed"])
def test_a_redo_that_makes_no_podcast_is_a_redo_of_the_story_alone(tmp_path, why):
    settings = _settings(tmp_path)
    db = _desk(tmp_path)
    article = _add_article(db)
    assert run_week(settings, [MEETING], LAST, Fake().steps()).failed == 0
    first = _entry(settings)
    episode = _add_episode(db)

    class Redo(Fake):
        def script(self, argv):
            # Cut off here, the state already says what is on the desk.
            assert _entry(settings)["episode_folder"] == first["folder"]
            assert _entry(settings)["status"] == "done"
            if why == "changed":
                with ReviewStore(db) as store:
                    store.hold(article.id)
            return super().script(argv)

    if why == "held":
        with ReviewStore(db) as store:
            store.hold(article.id)
    fail = {"script": {"write": 2, "repair": 1}, "episode": {"episode": 1}}.get(why)
    fake = Redo(fail=fail, claims=0 if why == "no facts" else 1)
    report = run_week(replace(settings, redo=(MEETING.video,)), [MEETING], LAST, fake.steps())

    assert ("article", "stage") in fake.names()
    assert report.failed == (0 if why == "held" else 1), report.lines
    assert any("no podcast" in line or "no new podcast" in line for line in report.lines)
    said = f"redo {MEETING.video}: replaced item {article.id} (article): article "
    assert any(line.startswith(said) for line in report.lines)
    entry = _entry(settings)
    assert (entry["status"], entry["error"]) == ("done", "")
    assert entry["folder"] != first["folder"]
    assert entry["episode_folder"] == first["folder"]
    assert entry["script_json"] == first["script_json"]
    assert "script" not in entry["done"] and "episode" not in entry["done"]
    with ReviewStore(db) as store:
        assert store.get_item(episode.id).script == "old script"
    # The next normal run leaves the meeting alone.
    later = Fake()
    assert run_week(settings, [MEETING], LAST, later.steps()).failed == 0
    assert later.calls == []


def test_a_redo_whose_new_episode_waits_on_the_desk_keeps_the_new_run(tmp_path):
    settings = _settings(tmp_path)
    db = _desk(tmp_path)
    _add_article(db)
    assert run_week(settings, [MEETING], LAST, Fake().steps()).failed == 0
    episode = _add_episode(db)

    class Refused(Fake):
        def episode(self, argv):
            super().episode(argv)
            with ReviewStore(db) as store:
                store.replace_staged(
                    MEETING.video, kind="episode", passed=False, report="FAIL", script="[S1] hi\n"
                )
            return 1

    redo = replace(settings, redo=(MEETING.video,))
    report = run_week(redo, [MEETING], LAST, Refused().steps())
    assert report.failed == 1
    entry = _entry(settings)
    assert "episode_folder" not in entry
    assert Path(entry["script_json"]).parent == Path(entry["folder"])
    assert any(f"replaced item {episode.id} (episode)" in line for line in report.lines)
