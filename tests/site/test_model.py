"""Input model: what loads, what is left out, and what is refused with a clear message."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest
from site_support import FIXTURES

from civiccast_brief.site.model import InputError, SiteInput, load_site_input
from civiccast_brief.site.timecode import clock, iso_duration, parse_seconds, timecode, vtt_time


def _episode(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(directory: Path, name: str, data: dict) -> None:
    (directory / name).write_text(json.dumps(data), encoding="utf-8")


def _left_out(directory: Path, name: str) -> tuple[SiteInput, str]:
    """The site without one bad episode file, and why that file was left out."""
    site = load_site_input(directory)
    assert site.episodes, "the other episodes stay"
    return site, dict(site.excluded)[f"episodes/{name}"]


def test_fixture_loads_approved_episodes_newest_first_and_excludes_unapproved() -> None:
    site = load_site_input(FIXTURES)
    assert [e.id for e in site.episodes] == [
        "2026-10-20-example-council",
        "2026-10-06-example-sample",
    ]
    assert site.excluded == (("2026-09-15-example-unapproved", "not approved"),)
    council = site.episodes[0]
    assert council.claims[1].seconds == 28 * 60
    assert council.chapters[1].start == 40
    assert council.transcript is not None
    assert council.transcript[1].speaker == "Mayor"
    assert council.transcript[0].speaker == "unknown"
    article = council.article
    assert article is not None
    assert council.display_headline == "Example City approves an annexation on a 6-1 vote"
    assert council.display_dek == article.dek
    assert [section.heading for section in article.sections] == [None, "Public comment"]
    assert [c.claim for c in article.sections[1].paragraphs[0].cites] == [3]
    assert article.votes[0].tally == "6-1"
    assert article.votes[1].tally is None
    assert article.topics == ("annexation", "traffic")
    sample = site.episodes[1]
    assert sample.sample is True
    assert sample.display_headline.startswith("SAMPLE: ")
    assert sample.transcript is None
    assert sample.claims == ()


def test_city_settings_are_read(episodes_dir: Path) -> None:
    site = load_site_input(episodes_dir)
    assert site.city.slug == "example"
    assert site.city.hosts == {"S1": "Pat", "S2": "Alex"}
    assert site.city.podcast.category == "Government"


def test_script_tags_must_name_a_speaker(episodes_dir: Path) -> None:
    path = episodes_dir / "ep-2026-10-06-example-sample.json"
    data = _episode(path)
    data["script"] = "[S1] Fine.\nNo tag on this line."
    _write(episodes_dir, path.name, data)
    site, why = _left_out(episodes_dir, path.name)
    assert "line 2 must start with a speaker tag" in why
    assert [e.id for e in site.episodes] == ["2026-10-20-example-council"]


def test_every_problem_is_reported_together(episodes_dir: Path) -> None:
    path = episodes_dir / "ep-2026-10-20-example-council.json"
    data = copy.deepcopy(_episode(path))
    data["published"] = "2026-10-21T09:00:00"  # no timezone
    data["meeting_date"] = "20 October 2026"
    data["audio"]["bytes"] = 0
    data["recap"]["claims"][1]["timestamp"] = "0:99:00"
    data["video_url"] = "javascript:alert(1)"
    _write(episodes_dir, path.name, data)
    _site, problems = _left_out(episodes_dir, path.name)
    assert "published must include a timezone offset" in problems
    assert "meeting_date must be a date" in problems
    assert "bytes must be greater than zero" in problems
    assert "minutes or seconds above 59" in problems
    assert "video_url must be an http or https address" in problems


def test_podcast_owner_email_is_required(episodes_dir: Path) -> None:
    city_path = episodes_dir / "city.json"
    city = json.loads(city_path.read_text(encoding="utf-8"))
    del city["podcast"]["owner_email"]
    city_path.write_text(json.dumps(city), encoding="utf-8")
    with pytest.raises(InputError, match="owner_email is required"):
        load_site_input(episodes_dir)


def test_missing_city_file_is_refused(tmp_path: Path) -> None:
    (tmp_path / "ep.json").write_text("{}", encoding="utf-8")
    with pytest.raises(InputError, match="city.json is required"):
        load_site_input(tmp_path)


def test_episode_must_match_the_city(episodes_dir: Path) -> None:
    path = episodes_dir / "ep-2026-10-06-example-sample.json"
    data = _episode(path)
    data["city"] = "elsewhere"
    _write(episodes_dir, path.name, data)
    assert "does not match city.json" in _left_out(episodes_dir, path.name)[1]


def test_the_second_file_of_one_episode_id_is_left_out(episodes_dir: Path) -> None:
    source = _episode(episodes_dir / "ep-2026-10-06-example-sample.json")
    _write(episodes_dir, "ep-copy-of-sample.json", source)
    site, why = _left_out(episodes_dir, "ep-copy-of-sample.json")
    assert "is also used by ep-2026-10-06-example-sample.json" in why
    assert len(site.episodes) == 2


def test_approval_needs_a_name(episodes_dir: Path) -> None:
    path = episodes_dir / "ep-2026-10-06-example-sample.json"
    data = _episode(path)
    del data["approved_by"]
    _write(episodes_dir, path.name, data)
    assert "approved_by is required" in _left_out(episodes_dir, path.name)[1]


def test_invalid_json_is_reported_with_its_file(episodes_dir: Path) -> None:
    (episodes_dir / "broken.json").write_text("{not json", encoding="utf-8")
    site, why = _left_out(episodes_dir, "broken.json")
    assert why.startswith("not valid JSON")
    assert len(site.episodes) == 2


def test_a_size_that_is_no_number_costs_that_episode_only(episodes_dir: Path) -> None:
    path = episodes_dir / "ep-2026-10-06-example-sample.json"
    data = _episode(path)
    data["audio"]["bytes"] = float("nan")
    _write(episodes_dir, path.name, data)
    assert _left_out(episodes_dir, path.name)[1].endswith("not JSON compliant: nan)")


def _set(data: dict, path: tuple, value: object) -> None:
    for key in path[:-1]:
        data = data[key]
    data[path[-1]] = value


CITE = ("article", "sections", 0, "paragraphs", 0, "cites", 0, "start_s")


@pytest.mark.parametrize(
    ("where", "value", "said"),
    [
        (("audio", "bytes"), 10**400, "bytes must be a number"),
        (("audio", "bytes"), 10**5000, "not valid JSON"),
        (CITE, float("nan"), "nan"),
        (CITE, float("inf"), "inf"),
        (("chapters", 0, "start"), float("nan"), "nan"),
        (("chapters", 0, "start"), 10**400, "is outside one day"),
        (("video_url",), "https://[bad", "video_url must be an http or https address"),
        (("transcript", 0, "text"), "bad \ud800", "surrogates not allowed"),
        (("headline",), "bad \ud800", "surrogates not allowed"),
        (("published",), "0001-01-01T00:00:00+14:00", "published must be"),
    ],
    ids=lambda value: "" if isinstance(value, int) else None,
)  # fmt: skip
def test_a_value_no_page_can_show_costs_that_episode_only(
    episodes_dir: Path, tmp_path: Path, where: tuple, value: object, said: str
) -> None:
    from civiccast_brief.site.build import build_site

    path = episodes_dir / "ep-2026-10-20-example-council.json"
    data = _episode(path)
    _set(data, where, value)
    limit = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(0)
    text = json.dumps(data)
    sys.set_int_max_str_digits(limit)
    path.write_text(text, encoding="utf-8")
    report = build_site(episodes_dir, tmp_path / "site", "https://x.example.org")
    assert said in dict(report.excluded)[f"episodes/{path.name}"]
    assert report.episodes == 1


def test_a_number_too_large_in_a_story_costs_the_story(episodes_dir: Path) -> None:
    path = episodes_dir / "ep-2026-10-20-example-council.json"
    data = _episode(path)
    _set(data, CITE, 10**400)
    _write(episodes_dir, path.name, data)
    site = load_site_input(episodes_dir)
    assert len(site.episodes) == 2
    assert path.name in dict(site.excluded)


@pytest.mark.parametrize("folder", ["", "stories"])
def test_a_file_nested_too_deep_is_left_out(episodes_dir: Path, folder: str) -> None:
    file = episodes_dir / folder / "ep-deep.json"
    file.parent.mkdir(exist_ok=True)
    file.write_text("[" * 200_000, encoding="utf-8")
    site = load_site_input(episodes_dir)
    assert len(site.episodes) == 2
    assert "RecursionError" in dict(site.excluded)[f"{folder or 'episodes'}/ep-deep.json"]


def test_an_error_nobody_foresaw_is_named_by_its_kind(episodes_dir: Path, monkeypatch) -> None:
    from civiccast_brief.site import model

    real = model._script

    def script(check, data):
        if check.where == "ep-2026-10-06-example-sample.json":
            raise TypeError("unhashable type: 'list'")
        return real(check, data)

    monkeypatch.setattr(model, "_script", script)
    why = _left_out(episodes_dir, "ep-2026-10-06-example-sample.json")[1]
    assert why == "the check of this file stopped with TypeError: unhashable type: 'list'"


@pytest.mark.parametrize("value", ["/\\server\\share", "//server/share"])
def test_an_address_a_browser_takes_for_another_site_is_refused(
    episodes_dir: Path, value: str
) -> None:
    path = episodes_dir / "ep-2026-10-20-example-council.json"
    data = _episode(path)
    data["video_url"] = value
    _write(episodes_dir, path.name, data)
    assert "video_url must be an http or https" in _left_out(episodes_dir, path.name)[1]


@pytest.mark.parametrize("name", ["ep-2026-10-06-example-sample.json", "stories/one.json"])
@pytest.mark.parametrize("fails", [2, 10_000])
def test_a_file_that_cannot_be_read_now_is_tried_again_and_then_stops_the_build(
    episodes_dir: Path, monkeypatch, name: str, fails: int
) -> None:
    """A lock is not bad content: leaving the file out would take a good page off the site."""
    from civiccast_brief.site import model

    path = episodes_dir / name
    if not path.is_file():
        path.parent.mkdir(exist_ok=True)
        path.write_text("{}", encoding="utf-8")
    real, tries = Path.read_text, []

    def read_text(self, *args, **kwargs):
        if self == path:
            tries.append(1)
            if len(tries) <= fails:
                raise PermissionError(13, "Permission denied", str(self))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    monkeypatch.setattr(model, "READ_WAIT_S", 0)
    if fails == 2:
        assert len(load_site_input(episodes_dir).episodes) == 2
        return
    with pytest.raises(InputError, match="cannot be read now, so nothing was built"):
        load_site_input(episodes_dir)


def test_a_site_with_no_usable_episode_or_story_is_refused_not_emptied(
    episodes_dir: Path, tmp_path: Path
) -> None:
    from civiccast_brief.site.cli import main

    out, left_out = tmp_path / "site", tmp_path / "left-out.json"
    argv = ["build", "--episodes", str(episodes_dir), "--out", str(out), "--base-url"]
    argv += ["https://x.example.org", "--left-out", str(left_out)]
    assert main(argv) == 0
    pages = sorted(out.glob("episodes/*/index.html"))
    for path in episodes_dir.glob("ep-*.json"):
        path.write_text("{not json", encoding="utf-8")
    assert main(argv) == 1
    assert pages and sorted(out.glob("episodes/*/index.html")) == pages
    assert len(json.loads(left_out.read_text("utf-8"))) == 3  # each file's reason is still told
    assert main([*argv, "--allow-empty"]) == 0
    assert not list(out.glob("episodes/*/index.html"))


def test_artwork_must_stay_inside_the_episodes_folder(episodes_dir: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"\x89PNG\r\n\x1a\n")
    city_path = episodes_dir / "city.json"
    city = json.loads(city_path.read_text(encoding="utf-8"))
    city["artwork"] = "../outside.png"
    city_path.write_text(json.dumps(city), encoding="utf-8")
    with pytest.raises(InputError, match="must stay inside|must point to a PNG"):
        load_site_input(episodes_dir)


@pytest.mark.parametrize(
    ("value", "seconds"),
    [("0:28:00", 1680.0), ("28:00", 1680.0), ("1:21:06.5", 4866.5), (12, 12.0), ("12.5", 12.5)],
)
def test_timecodes_parse(value: object, seconds: float) -> None:
    assert parse_seconds(value) == seconds


@pytest.mark.parametrize("value", ["1:99:00", "abc", True, -1, "1:2:3:4", "99:00:00:00"])
def test_bad_timecodes_are_refused(value: object) -> None:
    with pytest.raises(ValueError):
        parse_seconds(value)


def test_time_formats() -> None:
    assert clock(327.4) == "5:27"
    assert clock(3725) == "1:02:05"
    assert timecode(5 * 3600 + 34 * 60 + 45) == "5:34:45"
    assert vtt_time(3.14159) == "00:00:03.142"
    assert iso_duration(327.4) == "PT5M27S"
    assert iso_duration(3725) == "PT1H2M5S"


def test_episodes_published_together_list_the_newest_meeting_first(episodes_dir: Path) -> None:
    council = _episode(episodes_dir / "ep-2026-10-20-example-council.json")
    sample_path = episodes_dir / "ep-2026-10-06-example-sample.json"
    sample = _episode(sample_path)
    sample["published"] = council["published"]
    _write(episodes_dir, sample_path.name, sample)
    # The older meeting's file sorts first by name, so only the meeting date can put it second.
    site = load_site_input(episodes_dir)
    assert [e.id for e in site.episodes] == [
        "2026-10-20-example-council",
        "2026-10-06-example-sample",
    ]


def _council(episodes_dir: Path) -> tuple[Path, dict]:
    path = episodes_dir / "ep-2026-10-20-example-council.json"
    return path, _episode(path)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda a: a.update(sections=[]), "sections must be a list with at least one section"),
        (
            lambda a: a["sections"][0]["paragraphs"][0].update(cites=[]),
            "cites must list at least one claim",
        ),
        (
            lambda a: a["sections"][0]["paragraphs"][0]["cites"][0].update(claim=9),
            "is 9, but the recap has claims 0 to 3",
        ),
        (
            lambda a: a["sections"][0]["paragraphs"][0]["cites"][0].update(start_s=-1),
            "start_s must be a number of seconds, 0 or more",
        ),
        (lambda a: a["votes"][0].update(tally=5), "tally must be short text"),
        (lambda a: a.update(topics=["ok", 3]), "topics must be a list of words"),
        (lambda a: a.pop("headline"), "headline"),
    ],
)
def test_a_bad_article_is_left_out_with_the_field_named(
    episodes_dir: Path, change: object, message: str
) -> None:
    path, data = _council(episodes_dir)
    change(data["article"])  # type: ignore[operator]
    _write(episodes_dir, path.name, data)
    site = load_site_input(episodes_dir)
    why = dict(site.excluded)[path.name]
    assert "article" in why and message in why
    assert [e.article for e in site.episodes if e.id == data["id"]] == [None]


def test_article_must_be_an_object(episodes_dir: Path) -> None:
    path, data = _council(episodes_dir)
    data["article"] = "a story"
    _write(episodes_dir, path.name, data)
    assert dict(load_site_input(episodes_dir).excluded)[path.name] == "article must be an object"


def test_board_defaults_to_city_council(episodes_dir: Path) -> None:
    path, data = _council(episodes_dir)
    del data["board"]
    _write(episodes_dir, path.name, data)
    assert load_site_input(episodes_dir).episodes[0].board == "City Council"


def test_podcast_links_and_email_signup_are_checked(episodes_dir: Path) -> None:
    city_path = episodes_dir / "city.json"
    city = json.loads(city_path.read_text(encoding="utf-8"))
    city["apple_podcasts_url"] = "http://podcasts.apple.com/x"
    city["email_signup"] = True
    city.pop("signup_url", None)
    city_path.write_text(json.dumps(city), encoding="utf-8")
    with pytest.raises(InputError) as caught:
        load_site_input(episodes_dir)
    problems = " ".join(caught.value.problems)
    assert "apple_podcasts_url" in problems
    assert "email_signup needs signup_url" in problems
