"""The meeting count on the home page, and the read-only live check.

Both read a podcast feed. These tests inject the fetcher, so no test uses the network.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from civiccast_brief.site import live_check
from civiccast_brief.site.cli import build_parser
from civiccast_brief.site.home import build_home

BASE = "https://civiccastbrief.org"
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def _feed(items: list[tuple[str, str]]) -> str:
    body = "".join(
        f"<item><title>{title}</title>"
        f'<guid isPermaLink="true">{guid}</guid>'
        f"<pubDate>Wed, 04 Nov 2026 09:00:00 +0000</pubDate></item>"
        for title, guid in items
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0"><channel><title>CivicCast Brief</title>'
        f"{body}</channel></rss>"
    )


def _guid(slug: str, meeting_id: str) -> str:
    return f"https://{slug}.civiccastbrief.org/episodes/{meeting_id}/"


LONGMONT = {
    "name": "Longmont",
    "state": "Colorado",
    "url": "https://longmont.civiccastbrief.org/",
    "bodies": "City Council",
    "note": "9 meetings since Jan. 1",
    "live": True,
}

BOTH_MEETINGS = [
    ("Council approves the budget", _guid("longmont", "2026-09-22-longmont-city-council")),
    ("Board reviews a zoning map", _guid("longmont", "2026-10-06-longmont-planning-board")),
]


def _cities(tmp_path: Path, cities: list[dict[str, object]]) -> Path:
    path = tmp_path / "cities.json"
    path.write_text(json.dumps(cities), encoding="utf-8")
    return path


def _fetcher(feed: str):
    def fetch(url: str) -> str:
        assert url == "https://longmont.civiccastbrief.org/feed.xml", url
        return feed

    return fetch


def test_count_live_writes_the_counted_note(tmp_path: Path) -> None:
    out = tmp_path / "home"
    build_home(
        _cities(tmp_path, [LONGMONT]),
        out,
        BASE,
        count_live=True,
        fetch=_fetcher(_feed(BOTH_MEETINGS)),
    )
    html = (out / "index.html").read_text(encoding="utf-8")
    assert "City Council · 2 meetings since Sept. 22" in html
    assert "9 meetings since Jan. 1" not in html


def test_a_roundup_and_a_meetings_second_item_are_not_counted(tmp_path: Path) -> None:
    items = [
        *BOTH_MEETINGS,
        # The same meeting again (a story and its audio share one id): one meeting.
        ("Council approves the budget", _guid("longmont", "2026-09-22-longmont-city-council")),
        (
            "Longmont weekly roundup, Sept. 22 – Oct. 6",
            _guid("longmont", "2026-10-06-longmont-weekly-roundup"),
        ),
    ]
    out = tmp_path / "home"
    build_home(
        _cities(tmp_path, [LONGMONT]),
        out,
        BASE,
        count_live=True,
        fetch=_fetcher(_feed(items)),
    )
    html = (out / "index.html").read_text(encoding="utf-8")
    assert "2 meetings since Sept. 22" in html
    assert "3 meetings" not in html


def test_one_meeting_is_singular(tmp_path: Path) -> None:
    items = [("A meeting", _guid("longmont", "2026-11-02-longmont-city-council"))]
    out = tmp_path / "home"
    build_home(
        _cities(tmp_path, [LONGMONT]), out, BASE, count_live=True, fetch=_fetcher(_feed(items))
    )
    assert "1 meeting since Nov. 2" in (out / "index.html").read_text(encoding="utf-8")


def test_an_unreadable_feed_keeps_the_typed_note(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def fetch(url: str) -> str:
        raise OSError("connection refused")

    out = tmp_path / "home"
    report = build_home(_cities(tmp_path, [LONGMONT]), out, BASE, count_live=True, fetch=fetch)
    assert report.files_written > 0
    assert "9 meetings since Jan. 1" in (out / "index.html").read_text(encoding="utf-8")
    assert "kept the typed note" in capsys.readouterr().err


def test_a_feed_with_no_meetings_keeps_the_typed_note(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    roundup = [
        (
            "Longmont weekly roundup, Sept. 22 – Oct. 6",
            _guid("longmont", "2026-10-06-longmont-weekly-roundup"),
        )
    ]
    out = tmp_path / "home"
    build_home(
        _cities(tmp_path, [LONGMONT]),
        out,
        BASE,
        count_live=True,
        fetch=_fetcher(_feed(roundup)),
    )
    assert "9 meetings since Jan. 1" in (out / "index.html").read_text(encoding="utf-8")
    assert "kept the typed note" in capsys.readouterr().err


def test_without_the_flag_the_page_is_byte_identical_and_no_feed_is_read(tmp_path: Path) -> None:
    def fetch(url: str) -> str:
        raise AssertionError("the feed must not be read without --count-live")

    plain = tmp_path / "plain"
    build_home(_cities(tmp_path, [LONGMONT]), plain, BASE)
    same = tmp_path / "same"
    build_home(_cities(tmp_path, [LONGMONT]), same, BASE, count_live=False, fetch=fetch)
    assert (plain / "index.html").read_bytes() == (same / "index.html").read_bytes()
    assert (plain / "404.html").read_bytes() == (same / "404.html").read_bytes()


def test_the_command_line_takes_count_live(tmp_path: Path) -> None:
    args = build_parser().parse_args(["home", "--out", str(tmp_path / "home"), "--count-live"])
    assert args.count_live is True


# --- live-check ------------------------------------------------------------------------------


def _stamp(hours: float) -> str:
    """The log-name stamp of a run that started ``hours`` before NOW, in local time."""
    return (NOW - timedelta(hours=hours)).astimezone().strftime("%Y-%m-%d_%H%M")


def _city_folder(
    tmp_path: Path,
    *,
    log_name: str | None,
    log_text: str,
    age_hours: float,
    mtime_hours: float | None = None,
    local: list[tuple[str, str]] | None = None,
) -> Path:
    folder = tmp_path / "weekly-boulder"
    logs = folder / "live" / "logs"
    logs.mkdir(parents=True)
    if log_name is not None:
        log = logs / log_name
        log.write_text(log_text, encoding="utf-8")
        written = age_hours if mtime_hours is None else mtime_hours
        stamp = (NOW - timedelta(hours=written)).timestamp()
        os.utime(log, (stamp, stamp))
    site = folder / "live" / "site"
    site.mkdir(parents=True)
    if local is not None:
        (site / "feed.xml").write_text(_feed(local), encoding="utf-8")
    return folder


def _check(folder: Path, live: list[tuple[str, str]] | Exception) -> list[str] | None:
    def fetch(url: str) -> str:
        assert url == "https://boulder.civiccastbrief.org/feed.xml", url
        if isinstance(live, Exception):
            raise live
        return _feed(live)

    city = live_check.LiveCity(slug="boulder", name="Boulder", folder=folder)
    return live_check.check_city(city, fetch=fetch, now=NOW)


BUDGET = ("Boulder adopts the budget", _guid("boulder", "2026-11-03-boulder-city-council"))
ZONING = ("Board reviews zoning", _guid("boulder", "2026-11-10-boulder-planning-board"))


def test_a_deployed_run_with_matching_feeds_is_ok(tmp_path: Path) -> None:
    folder = _city_folder(
        tmp_path,
        log_name=f"{_stamp(37)}.log",
        log_text="deploy exit code 0\n",
        age_hours=37,
        local=[BUDGET],
    )
    assert _check(folder, [BUDGET]) == []


def test_an_old_log_with_no_deploy_is_a_problem(tmp_path: Path) -> None:
    folder = _city_folder(
        tmp_path,
        log_name=f"{_stamp(37)}.log",
        log_text="weekly run started\nweekly run exit code 0\n",
        age_hours=37,
        local=[BUDGET],
    )
    problems = _check(folder, [])
    assert problems is not None
    assert any("never reported a deploy" in problem for problem in problems)


def test_a_still_running_run_is_not_a_problem(tmp_path: Path) -> None:
    folder = _city_folder(
        tmp_path,
        log_name=f"{_stamp(3)}.log",
        log_text="weekly run started\n",
        age_hours=3,
        local=[BUDGET],
    )
    assert _check(folder, []) == []


def test_a_killed_run_is_seen_in_the_feed_difference(tmp_path: Path) -> None:
    folder = _city_folder(
        tmp_path,
        log_name=f"{_stamp(37)}.log",
        log_text="weekly run started\nweekly run exit code 0\n",
        age_hours=37,
        local=[BUDGET, ZONING],
    )
    problems = _check(folder, [BUDGET])
    assert problems is not None
    assert any("missing 1 item(s)" in problem for problem in problems)
    assert any("Board reviews zoning" in problem for problem in problems)


def test_a_later_hand_deploy_fixes_a_killed_run(tmp_path: Path) -> None:
    folder = _city_folder(
        tmp_path,
        log_name=f"{_stamp(37)}.log",
        log_text="weekly run started\nweekly run exit code 0\n",
        age_hours=37,
        local=[BUDGET],
    )
    assert _check(folder, [BUDGET]) == []


@pytest.mark.parametrize(
    ("log_text", "message"),
    [
        ("site not built in this run; nothing deployed\n", "nothing was deployed"),
        ("upload failed for boulder/a.mp3: 500\n", "upload failed"),
        ("deploy exit code 1\n", "deploy failed (exit code 1)"),
    ],
)
def test_the_log_says_what_went_wrong(tmp_path: Path, log_text: str, message: str) -> None:
    folder = _city_folder(
        tmp_path,
        log_name=f"publish-{_stamp(2)}.log",
        log_text=log_text,
        age_hours=2,
        local=[BUDGET],
    )
    problems = _check(folder, [BUDGET])
    assert problems is not None
    assert any(message in problem for problem in problems), problems


def test_an_unreadable_live_feed_is_a_problem(tmp_path: Path) -> None:
    folder = _city_folder(
        tmp_path,
        log_name=f"{_stamp(2)}.log",
        log_text="deploy exit code 0\n",
        age_hours=2,
        local=[BUDGET],
    )
    problems = _check(folder, OSError("no route to host"))
    assert problems is not None
    assert any("could not be read" in problem for problem in problems)


def _run(tmp_path: Path, cities: list[dict[str, str]], live: list[tuple[str, str]]):
    path = tmp_path / "live.json"
    path.write_text(json.dumps(cities), encoding="utf-8")
    return live_check.run(path, fetch=lambda url: _feed(live), now=NOW)


def test_a_city_with_no_log_is_skipped(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = _city_folder(
        tmp_path,
        log_name=None,
        log_text="",
        age_hours=0,
        local=[BUDGET],
    )
    code = _run(tmp_path, [{"slug": "boulder", "name": "Boulder", "folder": str(folder)}], [BUDGET])
    output = capsys.readouterr().out
    assert code == 0
    assert "Boulder: no weekly or publish log" in output
    assert "skipped" in output


def test_the_exit_code_is_one_when_a_city_has_a_problem(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _city_folder(
        tmp_path,
        log_name=f"{_stamp(37)}.log",
        log_text="weekly run started\n",
        age_hours=37,
        local=[BUDGET, ZONING],
    )
    code = _run(tmp_path, [{"slug": "boulder", "name": "Boulder", "folder": str(folder)}], [BUDGET])
    output = capsys.readouterr().out
    assert code == 1
    assert "Boulder: " in output
    assert "missing 1 item(s)" in output


# --- start time and what ends a run ----------------------------------------------------------


def test_the_start_comes_from_the_log_name_not_the_last_write(tmp_path: Path) -> None:
    folder = _city_folder(
        tmp_path,
        log_name=f"{_stamp(37)}.log",
        log_text="weekly run started\n",
        age_hours=2,  # last written 2 hours ago
        local=[BUDGET, ZONING],
    )
    problems = _check(folder, [BUDGET])
    assert problems is not None
    assert any("started 37 hours ago" in problem for problem in problems), problems


def test_the_newest_log_is_the_one_that_started_last(tmp_path: Path) -> None:
    folder = _city_folder(
        tmp_path,
        log_name=f"{_stamp(40)}.log",
        log_text="site not built in this run; nothing deployed\n",
        age_hours=0,  # rewritten just now
        local=[BUDGET],
    )
    logs = folder / "live" / "logs"
    newer = logs / f"{_stamp(30)}.log"
    newer.write_text("deploy exit code 0\n", encoding="utf-8")
    stamp = (NOW - timedelta(hours=20)).timestamp()
    os.utime(newer, (stamp, stamp))
    assert _check(folder, [BUDGET]) == []


def test_between_the_wrapper_exit_and_the_deploy_is_not_a_problem(tmp_path: Path) -> None:
    folder = _city_folder(
        tmp_path,
        log_name=f"{_stamp(5 / 60)}.log",
        log_text="weekly run started\nweekly run exit code 0\n",
        age_hours=5 / 60,
        local=[BUDGET, ZONING],
    )
    assert _check(folder, [BUDGET]) == []


def test_two_hours_past_the_wrapper_exit_a_feed_difference_is_a_problem(tmp_path: Path) -> None:
    folder = _city_folder(
        tmp_path,
        log_name=f"{_stamp(2)}.log",
        log_text="weekly run started\nweekly run exit code 0\n",
        age_hours=2,
        local=[BUDGET, ZONING],
    )
    problems = _check(folder, [BUDGET])
    assert problems is not None
    assert any("missing 1 item(s)" in problem for problem in problems), problems


def test_a_stitching_error_line_does_not_end_a_run(tmp_path: Path) -> None:
    folder = _city_folder(
        tmp_path,
        log_name=f"{_stamp(3)}.log",
        log_text=("weekly run started\nstitching boulder/a.mp3 failed with exit code 3221225794\n"),
        age_hours=3,
        local=[BUDGET, ZONING],
    )
    assert _check(folder, [BUDGET]) == []


def test_a_silent_log_with_no_end_line_is_still_running(tmp_path: Path) -> None:
    folder = _city_folder(
        tmp_path,
        log_name=f"{_stamp(3)}.log",
        log_text="weekly run started\n",
        age_hours=3,
        local=[BUDGET, ZONING],
    )
    assert _check(folder, [BUDGET]) == []
