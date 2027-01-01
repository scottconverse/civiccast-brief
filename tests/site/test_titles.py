"""Every page has its own title, even when two episodes lead with the same headline."""

from __future__ import annotations

import json
import re
import shutil
from collections import Counter
from pathlib import Path

from site_support import BASE_URL, FIXTURES, NOW

from civiccast_brief.site.build import build_site


def _titles(out: Path) -> list[str]:
    return [
        re.search(r"<title>(.*?)</title>", page.read_text(encoding="utf-8"), re.DOTALL).group(1)
        for page in out.rglob("index.html")
    ]


def test_two_episodes_with_one_headline_get_different_titles(tmp_path: Path) -> None:
    episodes = tmp_path / "episodes"
    shutil.copytree(FIXTURES, episodes)
    council = episodes / "ep-2026-10-20-example-council.json"
    data = json.loads(council.read_text(encoding="utf-8"))
    data |= {"id": "2026-10-27-example-roundup", "meeting_title": "Weekly Roundup"}
    data |= {"meeting_date": "2026-10-27", "published": "2026-10-27T09:00:00-06:00"}
    (episodes / "ep-2026-10-27-example-roundup.json").write_text(json.dumps(data), "utf-8")
    out = tmp_path / "out"
    build_site(episodes, out, BASE_URL, now=NOW)
    titles = _titles(out)
    assert any("(Weekly Roundup, " in title for title in titles)
    assert [title for title, count in Counter(titles).items() if count > 1] == []


def test_a_roundup_and_a_story_with_one_headline_get_different_titles(tmp_path: Path) -> None:
    episodes = tmp_path / "episodes"
    shutil.copytree(FIXTURES, episodes)
    council = json.loads((FIXTURES / "ep-2026-10-20-example-council.json").read_text("utf-8"))
    article = dict(council["article"], headline="Council and the roundup lead with this")
    story = {
        "id": "2026-11-03-example-city-council",
        "city": "example",
        "approved": True,
        "approved_by": "editor desk, 2026-11-04T09:00:00-07:00",
        "board": "Planning Commission",
        "meeting_title": "Planning Commission",
        "meeting_date": "2026-11-03",
        "published": "2026-11-04T09:00:00-07:00",
        "recap": council["recap"],
        "video_url": council["video_url"],
        "article": article,
    }
    (episodes / "stories").mkdir()
    (episodes / "stories" / f"{story['id']}.json").write_text(json.dumps(story), "utf-8")
    roundup = council | {"id": "2026-10-27-example-roundup", "article": article}
    roundup |= {"meeting_title": "Weekly Roundup", "meeting_date": "2026-10-27"}
    roundup |= {"published": "2026-10-27T09:00:00-06:00"}
    (episodes / "ep-2026-10-27-example-roundup.json").write_text(json.dumps(roundup), "utf-8")
    out = tmp_path / "out"
    build_site(episodes, out, BASE_URL, now=NOW)
    titles = _titles(out)
    assert any(
        "Council and the roundup lead with this (Weekly Roundup, " in title for title in titles
    )
    assert [title for title, count in Counter(titles).items() if count > 1] == []
