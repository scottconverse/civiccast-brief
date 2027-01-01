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
