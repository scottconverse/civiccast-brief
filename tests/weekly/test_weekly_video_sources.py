"""The CivicClerk, eScribe and Vimeo video listings in the weekly run, from saved fixtures."""

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace as NS

import httpx
import pytest

from civiccast_brief.meeting import direct
from civiccast_brief.record.video.youtube.listing import VideoError, VideoListing
from civiccast_brief.sources import Source, make_source
from civiccast_brief.weekly.find import (
    Found,
    Listers,
    find_meetings,
    match_body,
)
from civiccast_brief.weekly.run import STATE_NAME, Settings, Steps, run_week

FIXTURES = Path(__file__).parent / "fixtures"
FIRST, LAST = date(2026, 10, 17), date(2026, 11, 16)
COUNCIL = "Town Council"
PLANNING = "Planning Commission"
BOCC = "Board of County Commissioners"
SCHOOL = "Board of Education"


def _listings(kind: str) -> list[VideoListing]:
    rows = json.loads((FIXTURES / "video_listings.json").read_text(encoding="utf-8"))[kind]
    return [VideoListing(**row) for row in rows]


def _source(kind: str, tenant: str, *bodies: str) -> Source:
    return Source(kind=kind, bodies=bodies, tenant=tenant)


def _lister(kind: str):
    def list_videos(tenant, first, last):
        assert (first, last) == (FIRST, LAST)
        assert tenant
        return _listings(kind)

    return list_videos


def test_civicclerk_events_become_meetings_with_their_media_and_captions():
    listers = Listers(civicclerk=_lister("civicclerk"))
    found, problems = find_meetings(
        [_source("civicclerk", "erieco", COUNCIL, PLANNING)], FIRST, LAST, listers
    )

    assert problems == []
    assert [(m.body, m.day, m.video) for m in found] == [
        (PLANNING, date(2026, 11, 9), "civicclerk-erieco-102"),
        (COUNCIL, date(2026, 11, 10), "civicclerk-erieco-101"),
    ]
    planning = found[0]
    assert planning.key == "civicclerk:erieco/civicclerk-erieco-102"
    assert planning.media_url.endswith("planning-2026-11-09.mp4")
    assert planning.captions_url.endswith("planning-2026-11-09.vtt")
    assert planning.reason == ""
    # A CivicClerk meeting with media and no captions is runnable: the run transcribes it.
    assert found[1].reason == ""
    # The Tree Advisory Board is another body's event on the same tenant.
    assert all("Tree" not in m.title for m in found)


def test_an_event_whose_category_names_the_body_is_the_sources():
    # "Regular Meeting" alone names no body; the CivicClerk category does.
    listing = VideoListing(
        video_id="9",
        title="Regular Meeting",
        published="2026-11-10T19:30:00Z",
        channel_id=COUNCIL,
        source_method="civicclerk",
        media_url="https://cdn.test/9.mp4",
        captions_url="https://cdn.test/9.vtt",
    )
    listers = Listers(civicclerk=lambda tenant, first, last: [listing])
    found, _ = find_meetings([_source("civicclerk", "erieco", COUNCIL)], FIRST, LAST, listers)
    assert [(m.body, m.video, m.reason) for m in found] == [(COUNCIL, "civicclerk-erieco-9", "")]


def test_escribe_meetings_take_the_calendar_day_and_the_players_captions():
    listers = Listers(escribe=_lister("escribe"))
    found, problems = find_meetings(
        [_source("escribe", "bouldercounty", BOCC)], FIRST, LAST, listers
    )

    assert problems == []
    assert [(m.body, m.day, m.video, m.reason) for m in found] == [
        (BOCC, date(2026, 11, 5), "escribe-bouldercounty-meeting-101", "")
    ]
    assert found[0].media_url.startswith("https://video.isilive.ca/bouldercounty/")
    assert found[0].captions_url == found[0].media_url + ".vtt"


def test_vimeo_meetings_take_the_day_their_title_names():
    listers = Listers(vimeo=_lister("vimeo"))
    found, problems = find_meetings([_source("vimeo", "svvsd", SCHOOL)], FIRST, LAST, listers)

    assert problems == []
    assert [(m.day, m.video, m.reason) for m in found] == [
        (date(2026, 10, 28), "vimeo-svvsd-222222222", ""),
        (date(2026, 11, 11), "vimeo-svvsd-111111111", ""),
    ]


def test_a_kind_with_no_lister_is_named_once():
    found, problems = find_meetings(
        [_source("civicclerk", "erieco", COUNCIL)], FIRST, LAST, Listers()
    )
    assert found == []
    assert problems == ["civicclerk:erieco: no reader for civicclerk sources"]


def test_civicclerk_documents_still_join_the_same_days_video():
    def documents(source, first, last):
        return [
            NS(
                body=PLANNING,
                day=date(2026, 11, 9),
                title="Regular Meeting",
                url="https://clerk.test/102/agenda",
                what="agenda",
            )
        ]

    listers = Listers(
        civicclerk=_lister("civicclerk"),
        documents=documents,
        read_documents=lambda docs: ({"format": 1, "documents": []}, ["agenda: 2 pages"]),
    )
    found, problems = find_meetings(
        [_source("civicclerk", "erieco", COUNCIL, PLANNING)], FIRST, LAST, listers
    )

    assert problems == []
    planning = next(m for m in found if m.body == PLANNING)
    assert planning.media_url and planning.documents is not None
    assert planning.documents() == ({"format": 1, "documents": []}, ["agenda: 2 pages"])


def _run_found(tmp_path, meeting_found, body):
    city = tmp_path / "city"
    city.mkdir()
    (city / "roster.json").write_text(json.dumps({"body": body}), encoding="utf-8")
    calls = []

    def meeting(argv):
        calls.append(list(argv))
        return 1  # the run stops here; only the command line is looked at

    def unused(argv):
        raise AssertionError(argv)

    steps = Steps(
        meeting=meeting,
        script=unused,
        episode=unused,
        article=unused,
        review=unused,
        audio=unused,
        site=unused,
    )
    settings = Settings(city=city, work=tmp_path / "work", db=tmp_path / "desk.db", site=None)
    run_week(settings, [meeting_found], LAST, steps)
    (argv,) = calls
    return argv


def test_the_meeting_command_gets_the_media_the_captions_and_the_known_day(tmp_path):
    meeting_found = Found(
        PLANNING,
        date(2026, 11, 9),
        "Planning Commission Meeting",
        "civicclerk:erieco",
        "civicclerk-erieco-102",
        media_url="https://cpmedia.azureedge.net/erieco/planning-2026-11-09.mp4",
        captions_url="https://cpmedia.azureedge.net/erieco/planning-2026-11-09.vtt",
    )

    argv = _run_found(tmp_path, meeting_found, PLANNING)

    assert argv[-2:] == ["--", "civicclerk-erieco-102"]
    assert argv[argv.index("--media-url") + 1] == meeting_found.media_url
    assert argv[argv.index("--captions-url") + 1] == meeting_found.captions_url
    assert argv[argv.index("--title") + 1] == meeting_found.title
    assert argv[argv.index("--meeting-date") + 1] == "November 9, 2026"
    assert "--granicus" not in argv and "--cablecast" not in argv


def test_a_direct_capture_reads_the_sources_public_vtt(tmp_path, monkeypatch):
    vtt = (FIXTURES / "captions.vtt").read_text(encoding="utf-8")
    monkeypatch.setattr(direct, "_fetch", lambda url: vtt)

    captured = direct.capture("https://cdn.test/9.mp4", "https://cdn.test/9.vtt", tmp_path / "raw")

    assert captured.caption_reused is False
    assert [item["start_ms"] for item in captured.items] == [1000, 5000]
    assert "Town Council is called to order" in captured.items[0]["text"]
    again = direct.capture("https://cdn.test/9.mp4", "https://cdn.test/9.vtt", tmp_path / "raw")
    assert again.caption_reused is True


def test_the_meeting_command_leaves_out_captions_it_does_not_have(tmp_path):
    # The run transcribes the media's audio, so no --captions-url is passed.
    meeting_found = Found(
        COUNCIL,
        date(2026, 11, 10),
        "Town Council Meeting",
        "civicclerk:erieco",
        "civicclerk-erieco-101",
        media_url="https://cpmedia.azureedge.net/erieco/council-2026-11-10.mp4",
    )

    argv = _run_found(tmp_path, meeting_found, COUNCIL)

    assert argv[argv.index("--media-url") + 1] == meeting_found.media_url
    assert "--captions-url" not in argv
    assert meeting_found.reason == ""


def test_a_direct_capture_without_captions_transcribes_the_media(tmp_path, monkeypatch):
    captured = direct.DirectCapture(
        tmp_path / "raw" / "transcript.json", False, [], transcribed=True
    )
    monkeypatch.setattr(direct, "transcribe", lambda *a, **k: captured)

    assert direct.capture("https://cdn.test/9.mp4", None, tmp_path / "raw") is captured


def test_a_vimeo_source_is_made_from_its_account_name_or_address():
    from_address = make_source(
        "vimeo", {"tenant": "https://vimeo.com/svvsd", "bodies": "Board of Education"}
    )
    assert from_address.id == "vimeo:svvsd"
    assert from_address.address == "https://vimeo.com/svvsd"
    assert from_address.to_json()["tenant"] == "svvsd"
    assert make_source("vimeo", {"tenant": "svvsd", "bodies": "Board"}) == Source(
        kind="vimeo", bodies=("Board",), tenant="svvsd"
    )


def test_match_body_is_used_for_the_listing_titles():
    assert match_body("2026-11-11 Board of Education Regular Meeting", [SCHOOL]) == SCHOOL


def _vimeo_found(fresh_links) -> Found:
    return Found(
        SCHOOL,
        date(2026, 11, 11),
        "Board of Education Meeting",
        "vimeo:svvsd",
        "vimeo-svvsd-1",
        media_url="https://cdn.test/listed.mp4",
        captions_url="https://cdn.test/listed.vtt",
        fresh_links=fresh_links,
    )


def _links(argv) -> tuple[str, str]:
    return argv[argv.index("--media-url") + 1], argv[argv.index("--captions-url") + 1]


def test_the_meeting_command_gets_links_resolved_just_before_it(tmp_path):
    fresh = ("https://cdn.test/fresh.mp4", "https://cdn.test/fresh.vtt")

    argv = _run_found(tmp_path, _vimeo_found(lambda: fresh), SCHOOL)

    assert _links(argv) == fresh


def test_a_second_resolve_that_fails_keeps_the_listed_links_and_says_so(tmp_path):
    def broken():
        raise VideoError("the Vimeo player page could not be reached")

    argv = _run_found(tmp_path, _vimeo_found(broken), SCHOOL)

    assert _links(argv) == ("https://cdn.test/listed.mp4", "https://cdn.test/listed.vtt")
    state = json.loads((tmp_path / "work" / STATE_NAME).read_text(encoding="utf-8"))
    (entry,) = state["meetings"].values()
    assert entry["links"] == [
        "links not refreshed, the listed ones were used: the Vimeo player page could not be reached"
    ]


def test_a_second_resolve_without_captions_keeps_the_listed_captions(tmp_path):
    argv = _run_found(tmp_path, _vimeo_found(lambda: ("https://cdn.test/fresh.mp4", None)), SCHOOL)

    assert _links(argv) == ("https://cdn.test/fresh.mp4", "https://cdn.test/listed.vtt")


def test_a_meeting_whose_recap_is_done_is_not_resolved_again(tmp_path):
    asked = []

    def fresh():
        asked.append(1)
        return "https://cdn.test/fresh.mp4", None

    meeting_found = _vimeo_found(fresh)
    work = tmp_path / "work"
    work.mkdir()
    entry = {"done": ["recap"], "status": "failed"}
    (work / STATE_NAME).write_text(
        json.dumps({"format": 1, "meetings": {meeting_found.key: entry}, "roundups": {}}),
        encoding="utf-8",
    )
    city = tmp_path / "city"
    city.mkdir()

    def stop(argv):
        return 1

    steps = Steps(
        meeting=stop, script=stop, episode=stop, article=stop, review=stop, audio=stop, site=stop
    )
    run_week(Settings(city=city, work=work, db=tmp_path / "desk.db"), [meeting_found], LAST, steps)

    assert asked == []


@pytest.mark.parametrize("error", [ValueError("bad address"), httpx.InvalidURL("bad address")])
def test_an_unreadable_address_in_the_second_answer_keeps_the_listed_links(tmp_path, error):
    def broken():
        raise error

    argv = _run_found(tmp_path, _vimeo_found(broken), SCHOOL)

    assert _links(argv) == ("https://cdn.test/listed.mp4", "https://cdn.test/listed.vtt")


def test_a_meeting_whose_video_could_not_be_found_is_the_sources_problem():
    def listing(title: str, **more: str) -> VideoListing:
        day = "2026/11/05 09:00:00"
        return VideoListing(title, title, day, "bouldercounty", "escribe", **more)

    why = "its video could not be found: the eScribe player answered HTTP 500"
    videos = [
        listing(f"{BOCC} - Regular Meeting", problem=why),
        listing(PLANNING, media_url="https://cdn.test/9.mp4"),
        # Another body's meeting is not this source's, and neither is its problem.
        listing("Fair Board", problem=why),
    ]
    source = _source("escribe", "bouldercounty", BOCC, PLANNING)
    listers = Listers(escribe=lambda *_: videos)

    for _ in range(2):  # a problem is said once for each time the sources are read
        found, problems = find_meetings([source], FIRST, LAST, listers)
        assert [(m.body, m.reason) for m in found] == [(PLANNING, "")]
        assert problems == [f"{source.id}: {BOCC} - Regular Meeting on 2026-11-05: {why}"]


def test_the_live_readers_report_what_a_listing_could_not_read(monkeypatch):
    from civiccast_brief.weekly import listed
    from civiccast_brief.weekly.__main__ import real_listers

    def list_docs(source, first, last, fetcher, city, problems):
        problems.append("its Archive Center answered HTTP 503")
        return []

    monkeypatch.setattr(listed, "list_docs", list_docs)
    source = Source(kind="civicplus", bodies=(COUNCIL,), site="www.example.gov")
    with httpx.Client() as client:
        listers = real_listers(client)
        _, problems = find_meetings([source], FIRST, LAST, listers)
    assert problems == [], "the source itself was read"
    assert listers.partial == [f"{source.id}: its Archive Center answered HTTP 503"]


def test_a_granicus_page_that_is_not_the_list_is_a_partial_problem(monkeypatch):
    from civiccast_brief.meeting import granicus
    from civiccast_brief.weekly.__main__ import real_listers

    monkeypatch.setattr(granicus, "_fetch", lambda url: "<html>Down for maintenance.</html>")
    source = Source(kind="granicus", bodies=(COUNCIL,), host="x.granicus.com", view_id=2)
    with httpx.Client() as client:
        listers = real_listers(client)
        assert find_meetings([source], FIRST, LAST, listers) == ([], [])
    assert len(listers.partial) == 1 and "no meeting could be read" in listers.partial[0]
