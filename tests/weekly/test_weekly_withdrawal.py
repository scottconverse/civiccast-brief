"""A desk withdrawal must update the site even when it removes the only story."""

import json
import os
import shutil
from pathlib import Path
from xml.etree import ElementTree

from desk_signin import signed_in

from civiccast_brief.review.desk import stage_item
from civiccast_brief.review.store import ReviewStore
from civiccast_brief.review.web import make_desk_app
from civiccast_brief.weekly.run import STATE_NAME, Settings, Site, publish_site


def test_withdrawing_the_only_story_rebuilds_a_previously_published_site(tmp_path):
    db = tmp_path / "desk.db"
    city = tmp_path / "city"
    city.mkdir()
    city_fixture = Path(__file__).parents[1] / "site" / "fixtures" / "episodes" / "city.json"
    shutil.copyfile(city_fixture, city / "city.json")
    work = tmp_path / "work"
    meeting = work / "meeting"
    meeting.mkdir(parents=True)
    video_id = "example-council-meeting"
    headline = "Council approves planting plan"
    fact = "The council approved the planting plan."
    claim = {"id": "c01", "topic": "Trees", "text": fact, "timestamp": "0:00:05", "quote": fact}
    recap = {
        "city": "Example City",
        "body": "City Council",
        "meeting_date": "October 20, 2026",
        "video_id": video_id,
        "claims": [claim],
    }
    transcript = {
        "video_id": video_id,
        "segments": [
            {"start": 5, "end": 9, "text": fact, "turn_start": True, "speaker": "unknown"}
        ],
    }
    (meeting / "recap.json").write_text(json.dumps(recap), encoding="utf-8")
    (meeting / "transcript.json").write_text(json.dumps(transcript), encoding="utf-8")
    (work / STATE_NAME).write_text(
        json.dumps(
            {"meetings": {video_id: {"folder": str(meeting), "done": ["article"]}}, "roundups": {}}
        ),
        encoding="utf-8",
    )
    item = stage_item(
        db,
        kind="article",
        meeting_id=video_id,
        title="City Council",
        meeting_date="2026-10-20",
        body="City Council",
        checks_passed=True,
        auto_publish=False,
        article={
            "headline": headline,
            "sections": [{"heading": None, "paragraphs": [{"text": fact, "cites": ["c01"]}]}],
            "votes": [],
            "quotes": [],
        },
    )
    site = Site(
        tmp_path / "episodes",
        tmp_path / "media",
        tmp_path / "site",
        "https://example.test",
        "https://media.example.test",
        "example",
    )
    settings = Settings(city=city, work=work, db=db, site=site)
    index = site.out / "index.html"

    first = publish_site(settings)
    assert first.failed == 0
    assert not index.exists(), "A city with no publication history has no site to update."

    with ReviewStore(db) as store:
        client = signed_in(make_desk_app(store))
        action = f"/items/{item.id}"
        data = {"token": client.app.state.desk.token, "hash": item.content_hash}
        assert client.post(f"{action}/publish", data=data).status_code == 200
        published = publish_site(settings)
        assert published.failed == 0, published.lines
        assert headline in index.read_text(encoding="utf-8")
        [record] = json.loads((site.out / "search-index.json").read_text(encoding="utf-8"))
        story_page = site.out / record["url"].strip("/") / "index.html"
        assert headline in story_page.read_text(encoding="utf-8")
        previous_write = 1_700_000_000
        os.utime(index, (previous_write, previous_write))

        assert client.post(f"{action}/unpublish", data=data).status_code == 200
        assert store.get_item(item.id).status == "held"
        withdrawn = publish_site(settings)
        assert withdrawn.failed == 0, withdrawn.lines

    assert not list((site.episodes / "stories").glob("*.json"))
    assert index.stat().st_mtime > previous_write, withdrawn.lines
    assert "No meetings have been published yet." in index.read_text(encoding="utf-8")
    assert not story_page.exists()
    assert json.loads((site.out / "search-index.json").read_text(encoding="utf-8")) == []
    assert not ElementTree.parse(site.out / "feed.xml").findall("./channel/item")

    # The host may keep an old copy of each page that went with the story, so their addresses go to
    # the home page, also after a later build, until the story is published again.
    gone = [record["url"], "/topics/parks/", "/boards/city-council/", "/archive/2026-10/"]
    expected = "".join(f"{page} / 302\n" for page in gone)
    rules = site.out / "_redirects"
    assert rules.read_text(encoding="utf-8") == expected
    publish_site(settings)
    assert rules.read_text(encoding="utf-8") == expected
    with ReviewStore(db) as store:
        store.publish(item.id)
    publish_site(settings)
    assert story_page.exists()
    assert not rules.exists()
