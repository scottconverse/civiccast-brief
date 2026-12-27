"""Stories stand alone: a published story is on the site with or without an episode."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from site_support import BASE_URL, FIXTURES, NOW

from civiccast_brief.site.build import MAX_REDIRECTS, build_site
from civiccast_brief.site.model import load_site_input
from civiccast_brief.site.titles import shorten_roundup_title, split_meeting_label

STORY_ID = "2026-11-03-example-city-council"
HEADLINE = "Council passes the lone story with no audio"


def _episodes(tmp_path: Path, *, story_id: str = STORY_ID, video: str | None = None) -> Path:
    """The fixture episodes plus one story file made from the council episode's article."""
    episodes = tmp_path / "episodes"
    shutil.copytree(FIXTURES, episodes)
    source = json.loads((FIXTURES / "ep-2026-10-20-example-council.json").read_text("utf-8"))
    article = dict(source["article"], headline=HEADLINE)
    story = {
        "id": story_id,
        "city": "example",
        "approved": True,
        "approved_by": "editor desk, 2026-11-04T09:00:00-07:00",
        "board": "Planning Commission",
        "meeting_title": "Planning Commission",
        "meeting_date": "2026-11-03",
        "published": "2026-11-04T09:00:00-07:00",
        "recap": source["recap"],
        "video_url": video or source["video_url"],
        "article": article,
    }
    (episodes / "stories").mkdir()
    (episodes / "stories" / f"{story_id}.json").write_text(json.dumps(story), "utf-8")
    return episodes


def _read(out: Path, rel: str) -> str:
    return (out / rel).read_text(encoding="utf-8")


def test_a_story_with_no_episode_has_its_own_page_with_no_player(tmp_path: Path) -> None:
    out = tmp_path / "site"
    report = build_site(_episodes(tmp_path), out, BASE_URL, now=NOW)
    assert report.stories == 1
    page = _read(out, f"stories/{STORY_ID}/index.html")
    assert HEADLINE in page
    assert "<audio" not in page and "data-player" not in page and "Listen" not in page
    assert 'class="cite"' in page  # still cited to the video


def test_a_story_with_no_episode_is_on_the_front_page_lists_search_and_boards(
    tmp_path: Path,
) -> None:
    out = tmp_path / "site"
    build_site(_episodes(tmp_path), out, BASE_URL, now=NOW)
    home = _read(out, "index.html")
    # It is the newest meeting, so it leads, with its board label and no Listen pill.
    lead = home.split('class="lead"', 1)[1].split("</article>", 1)[0]
    assert HEADLINE in lead and f'href="/stories/{STORY_ID}/"' in lead
    assert "Listen" not in lead
    assert "Planning Commission" in lead  # the board kicker above the headline
    assert HEADLINE in _read(out, "boards/planning-commission/index.html")
    assert HEADLINE in _read(out, "archive/2026-11/index.html")
    index = json.loads(_read(out, "search-index.json"))
    record = next(r for r in index if r["id"] == STORY_ID)
    assert record["url"] == f"/stories/{STORY_ID}/" and record["audio"] is False
    assert f"{BASE_URL}/stories/{STORY_ID}/" in _read(out, "sitemap.xml")
    assert STORY_ID not in _read(out, "feed.xml")  # no audio, no podcast item
    assert "1 story" in home  # the Boards box counts it


def test_a_story_whose_meeting_gets_an_episode_redirects_to_the_episode_page(
    tmp_path: Path,
) -> None:
    episodes = _episodes(tmp_path, story_id="2026-10-20-example-council")
    episode_file = episodes / "ep-2026-10-20-example-council.json"
    data = json.loads(episode_file.read_text("utf-8"))
    data.pop("article")
    episode_file.write_text(json.dumps(data), "utf-8")
    out = tmp_path / "site"
    build_site(episodes, out, BASE_URL, now=NOW)
    page = _read(out, "episodes/2026-10-20-example-council/index.html")
    assert HEADLINE in page and "<audio" in page  # the story rides on the episode
    moved = _read(out, "stories/2026-10-20-example-council/index.html")
    assert 'http-equiv="refresh" content="0; url=/episodes/2026-10-20-example-council/"' in moved
    assert (
        "/stories/2026-10-20-example-council/ /episodes/2026-10-20-example-council/ 301"
        in _read(out, "_redirects")
    )
    assert f"{BASE_URL}/stories/2026-10-20-example-council/" not in _read(out, "sitemap.xml")
    assert load_site_input(episodes).stories == ()


def _rules(out: Path) -> list[str]:
    file = out / "_redirects"
    return file.read_text("utf-8").splitlines() if file.is_file() else []


def test_a_page_the_site_no_longer_has_goes_to_the_story_or_the_home_page(tmp_path: Path) -> None:
    episodes = _episodes(tmp_path)
    out = tmp_path / "site"
    here = ["/episodes/2026-10-20-example-council/", f"/stories/{STORY_ID}/", "/boards/"]
    # The episode was killed; the story of the same meeting is still on the site.
    killed = [f"/episodes/{STORY_ID}/", f"/episodes/{STORY_ID}/transcript/"]
    past = [*killed, "/episodes/renamed/", "/episodes/no-story/", "/boards/old/", *here]
    renamed = {"renamed": STORY_ID, "no-story": "a-story-not-on-the-site"}
    build_site(episodes, out, BASE_URL, now=NOW, past_pages=past, story_of=renamed)
    assert _rules(out) == [
        f"/episodes/{STORY_ID}/ /stories/{STORY_ID}/ 302",
        f"/episodes/{STORY_ID}/transcript/ /stories/{STORY_ID}/ 302",
        f"/episodes/renamed/ /stories/{STORY_ID}/ 302",
        "/episodes/no-story/ / 302",
        "/boards/old/ / 302",
    ]
    assert (out / "stories" / STORY_ID / "index.html").is_file()
    build_site(episodes, out, BASE_URL, now=NOW, past_pages=here)
    assert _rules(out) == []


def test_an_episode_and_its_story_never_forward_to_each_other(tmp_path: Path) -> None:
    """The episode is killed and comes back: one build has only one of the two rules."""
    name = "2026-10-20-example-council"
    episodes = _episodes(tmp_path, story_id=name)
    out = tmp_path / "site"
    past = [f"/episodes/{name}/", f"/stories/{name}/"]
    file = episodes / f"ep-{name}.json"
    episode = file.read_text("utf-8")
    there = [f"/stories/{name}/ /episodes/{name}/ 301"]
    for text, rules in (
        (episode, there),
        ("", [f"/episodes/{name}/ /stories/{name}/ 302"]),
        (episode, there),
    ):
        file.write_text(text, "utf-8") if text else file.unlink()
        build_site(episodes, out, BASE_URL, now=NOW, past_pages=past)
        assert _rules(out) == rules


def test_a_past_page_of_a_site_under_a_path_goes_to_that_site_s_home(tmp_path: Path) -> None:
    out = tmp_path / "site"
    build_site(
        _episodes(tmp_path), out, "https://example.org/brief", now=NOW, past_pages=["/stories/old/"]
    )
    assert _rules(out) == ["/stories/old/ /brief/ 302"]


def test_the_newest_past_pages_stay_within_the_host_s_limit(tmp_path: Path) -> None:
    episodes = _episodes(tmp_path, story_id="2026-10-20-example-council")
    out = tmp_path / "site"
    past = [f"/stories/s{number}/" for number in range(MAX_REDIRECTS + 5)]
    build_site(episodes, out, BASE_URL, now=NOW, past_pages=past)
    rules = _rules(out)
    assert len(rules) == MAX_REDIRECTS
    assert rules[0] == "/stories/s0/ / 302"
    assert rules[-1] == f"/stories/s{MAX_REDIRECTS - 1}/ / 302"


def test_an_edit_published_on_the_desk_replaces_the_story_the_episode_was_built_with(
    tmp_path: Path,
) -> None:
    episodes = _episodes(tmp_path, story_id="2026-10-20-example-council")
    built_with = json.loads((episodes / "ep-2026-10-20-example-council.json").read_text("utf-8"))
    old_headline = built_with["article"]["headline"]
    assert old_headline != HEADLINE
    out = tmp_path / "site"
    build_site(episodes, out, BASE_URL, now=NOW)
    page = _read(out, "episodes/2026-10-20-example-council/index.html")
    assert HEADLINE in page and old_headline not in page
    assert HEADLINE in _read(out, "index.html")


def test_a_meeting_still_is_served_from_the_site_never_hot_linked(tmp_path: Path) -> None:
    jpeg = b"\xff\xd8\xff\xe0 still"
    episodes = _episodes(tmp_path, video="https://www.youtube.com/watch?v=Abc_123-xyZ")
    out = tmp_path / "site"
    build_site(episodes, out, BASE_URL, now=NOW, fetch_still=lambda vid: jpeg)
    home = _read(out, "index.html")
    assert '<img src="/assets/stills/Abc_123-xyZ.jpg"' in home
    assert (out / "assets/stills/Abc_123-xyZ.jpg").read_bytes() == jpeg
    assert "ytimg" not in home and "youtube.com/vi" not in home
    # Kept for the next build, which then needs no download.
    assert (episodes / "stills" / "Abc_123-xyZ.jpg").is_file()


def test_no_still_means_a_topic_illustration_not_a_plain_block(tmp_path: Path) -> None:
    out = tmp_path / "site"
    build_site(_episodes(tmp_path), out, BASE_URL, now=NOW)
    home = _read(out, "index.html")
    # The lead meeting has no fetched still: it shows the illustration for its topic.
    assert '<a class="thumb lead-thumb" href=' in home
    assert "thumb block" not in home
    assert re.search(r'<img src="/assets/topics/[a-z-]+\.svg" alt="Illustration of [^"]+"', home)
    assert (out / "assets/topics/land-use.svg").is_file()


def test_front_page_has_the_bozeman_blocks_and_only_the_feeds_that_exist(
    tmp_path: Path,
) -> None:
    out = tmp_path / "site"
    build_site(_episodes(tmp_path), out, BASE_URL, now=NOW)
    home = _read(out, "index.html")
    assert "Thursday, November 5, 2026" in home  # top strip
    assert 'class="chip all"' in home and "All topics" in home
    assert "every public meeting, written up" in home
    assert 'id="filter-board"' in home and 'src="/assets/front.js?v=' in home
    assert "Earlier in" in home
    assert ">The Podcast<" in home and ">Boards<" in home
    assert 'class="btn solid" href="/feed.xml">RSS feed</a>' in home
    assert "Apple Podcasts" not in home and "Spotify" not in home
    assert "By email" not in home and 'class="signup"' not in home


def test_a_roundup_title_that_lists_every_date_is_shown_short() -> None:
    long = (
        "Longmont weekly roundup: September 22, 2026 and October 6, 2026 and "
        "October 20, 2026 and November 3, 2026"
    )
    assert shorten_roundup_title(long) == "Longmont weekly roundup, Sept. 22 – Nov. 3"
    assert shorten_roundup_title("Longmont council passes X") == "Longmont council passes X"


def test_an_already_built_roundup_is_loaded_with_the_short_title(tmp_path: Path) -> None:
    episodes = tmp_path / "episodes"
    shutil.copytree(FIXTURES, episodes)
    path = episodes / "ep-2026-10-20-example-council.json"
    data = json.loads(path.read_text("utf-8"))
    data["headline"] = "Example weekly roundup: October 6, 2026 and October 20, 2026"
    data.pop("article")
    path.write_text(json.dumps(data), "utf-8")
    loaded = load_site_input(episodes)
    headlines = [e.headline for e in loaded.episodes]
    assert "Example weekly roundup, Oct. 6 – Oct. 20" in headlines


def test_a_meeting_label_comes_off_the_sentence() -> None:
    assert split_meeting_label("[September 22, 2026 meeting] The vote passed.") == (
        "September 22, 2026",
        "The vote passed.",
    )
    assert split_meeting_label("No label.") == (None, "No label.")


def test_roundup_recap_lines_show_the_meeting_as_a_label(tmp_path: Path) -> None:
    episodes = tmp_path / "episodes"
    shutil.copytree(FIXTURES, episodes)
    path = episodes / "ep-2026-10-20-example-council.json"
    data = json.loads(path.read_text("utf-8"))
    data.pop("article")
    data["recap"]["claims"][0]["text"] = "[October 6, 2026 meeting] The annexation passed."
    path.write_text(json.dumps(data), "utf-8")
    out = tmp_path / "site"
    build_site(episodes, out, BASE_URL, now=NOW)
    page = _read(out, "episodes/2026-10-20-example-council/index.html")
    assert '<span class="meeting-tag">October 6, 2026 meeting</span> The annexation passed.' in page
    assert "[October 6, 2026 meeting]" not in page


def test_roundup_show_notes_in_the_feed_have_no_bracketed_meeting_prefix(tmp_path: Path) -> None:
    episodes = tmp_path / "episodes"
    shutil.copytree(FIXTURES, episodes)
    path = episodes / "ep-2026-10-20-example-council.json"
    data = json.loads(path.read_text("utf-8"))
    data["recap"]["claims"][0]["text"] = "[October 6, 2026 meeting] The annexation passed."
    path.write_text(json.dumps(data), "utf-8")
    out = tmp_path / "site"
    build_site(episodes, out, BASE_URL, now=NOW)
    feed = _read(out, "feed.xml")
    assert "[October 6, 2026 meeting]" not in feed
    assert "October 6, 2026 meeting: The annexation passed." in feed


def test_a_weekly_roundup_links_each_meeting_story_of_its_days(tmp_path: Path) -> None:
    episodes = _episodes(tmp_path)  # adds a story for 2026-11-03
    path = episodes / "ep-2026-10-20-example-council.json"
    data = json.loads(path.read_text("utf-8"))
    data["board"] = "Weekly roundup"
    data["meeting_title"] = "Weekly roundup"
    data["headline"] = "Example council member resigns"
    data["recap"]["claims"][0]["topic"] = "November 3, 2026: Resignation"
    data["recap"]["claims"][0]["text"] = "[November 3, 2026 meeting] A member resigned."
    path.write_text(json.dumps(data), "utf-8")
    out = tmp_path / "site"
    build_site(episodes, out, BASE_URL, now=NOW)

    page = _read(out, "episodes/2026-10-20-example-council/index.html")
    assert "This week's meetings" in page
    assert f"/stories/{STORY_ID}/" in page
    assert HEADLINE in page
    assert "This week's meetings" not in _read(out, f"stories/{STORY_ID}/index.html")


def test_one_bad_story_file_costs_that_story_and_never_the_site(tmp_path: Path, capsys) -> None:
    from civiccast_brief.site.cli import main

    episodes = _episodes(tmp_path)
    good = episodes / "stories" / f"{STORY_ID}.json"
    data = json.loads(good.read_text("utf-8"))
    data["recap"]["claims"][0]["text"] = "x" * 1001
    (episodes / "stories" / "bad.json").write_text(json.dumps({**data, "id": "bad"}), "utf-8")
    (episodes / "stories" / "broken.json").write_text("{", "utf-8")
    left_out = tmp_path / "left-out.json"
    argv = ["build", "--episodes", str(episodes), "--out", str(tmp_path / "site")]
    assert main([*argv, "--base-url", BASE_URL, "--left-out", str(left_out)]) == 0

    assert (tmp_path / "site" / "stories" / STORY_ID / "index.html").is_file()
    assert not (tmp_path / "site" / "stories" / "bad").exists()
    said = json.loads(left_out.read_text("utf-8"))
    assert {"stories/bad.json", "stories/broken.json"} <= set(said)
    assert f"stories/{STORY_ID}.json" not in said
    assert "is longer than 1000 characters" in said["stories/bad.json"]
    assert "left out stories/bad.json: " in capsys.readouterr().out


def test_one_bad_episode_file_costs_that_episode_and_its_story_stays(tmp_path: Path) -> None:
    from civiccast_brief.site.cli import main

    lost = "2026-10-20-example-council"
    episodes = _episodes(tmp_path, story_id=lost)
    page = episodes / f"ep-{lost}.json"
    data = json.loads(page.read_text("utf-8"))
    page.write_text(json.dumps({**data, "script": ""}), "utf-8")
    left_out, out = tmp_path / "left-out.json", tmp_path / "site"
    argv = ["build", "--episodes", str(episodes), "--out", str(out), "--base-url", BASE_URL]
    assert main([*argv, "--left-out", str(left_out)]) == 0

    said = json.loads(left_out.read_text("utf-8"))
    assert said[f"episodes/{page.name}"] == "script is required"
    assert not (out / "episodes" / lost).exists()
    assert (out / "episodes" / "2026-10-06-example-sample" / "index.html").is_file()
    assert (out / "stories" / lost / "index.html").is_file()


def test_a_story_with_its_own_claims_brings_them_to_its_episode(tmp_path: Path) -> None:
    episodes = _episodes(tmp_path, story_id="2026-10-20-example-council")
    path = episodes / "stories" / "2026-10-20-example-council.json"
    data = json.loads(path.read_text("utf-8"))
    for claim in data["recap"]["claims"]:
        claim["text"] = f"Redrafted: {claim['text']}"
    path.write_text(json.dumps(data), "utf-8")
    [episode] = [e for e in load_site_input(episodes).episodes if e.id == data["id"]]
    assert all(claim.text.startswith("Redrafted: ") for claim in episode.claims)


def test_one_bad_story_inside_an_episode_costs_that_story_only(tmp_path: Path) -> None:
    episodes = tmp_path / "episodes"
    shutil.copytree(FIXTURES, episodes)
    path = episodes / "ep-2026-10-20-example-council.json"
    data = json.loads(path.read_text("utf-8"))
    good = dict(data["article"])
    data["article"]["dek"] = "x" * 401
    path.write_text(json.dumps(data), "utf-8")
    site = load_site_input(episodes)
    [episode] = [e for e in site.episodes if e.id == data["id"]]
    assert episode.article is None
    assert dict(site.excluded)[path.name] == "article: dek is longer than 400 characters"

    # The story's own file is newer than the copy in the episode: with a good one nothing is lost.
    (episodes / "stories").mkdir()
    keys = ("id", "city", "meeting_date", "published", "recap", "meeting_title")
    story = {**{k: data[k] for k in keys}, "approved_by": "editor", "article": good}
    (episodes / "stories" / "v.json").write_text(json.dumps(story), "utf-8")
    site = load_site_input(episodes)
    [episode] = [e for e in site.episodes if e.id == data["id"]]
    assert episode.article is not None
    assert path.name not in dict(site.excluded)
