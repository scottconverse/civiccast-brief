"""A meeting outside YouTube never gets a youtube.com link."""

from __future__ import annotations

from dataclasses import replace

from civiccast_brief.article.writer import video_link
from civiccast_brief.episode.build import _media_url, _video_url
from civiccast_brief.script.recap import Claim, Recap, recap_from_dict, recap_to_dict
from civiccast_brief.site.urls import timestamp_link

CIVICCLERK = Recap(
    city="Superior",
    body="Town Council",
    meeting_date="October 26, 2026",
    video_id="civicclerk-superiorco-43",
    claims=(
        Claim(
            id="c01",
            topic="Budget",
            text="The council approved the budget.",
            timestamp="1:09:42",
            quote="the motion passes",
        ),
    ),
    media_url="https://cpmedia.azureedge.net/superiorco/abc.mp4",
)


def test_a_civicclerk_cite_links_its_own_media() -> None:
    url = video_link(CIVICCLERK, "1:09:42")
    assert url == "https://cpmedia.azureedge.net/superiorco/abc.mp4#t=4182"
    assert "youtube.com" not in url


def test_a_civicclerk_id_without_media_makes_no_link() -> None:
    recap = Recap(
        city="Superior",
        body="Town Council",
        meeting_date="October 26, 2026",
        video_id="civicclerk-superiorco-43",
        claims=CIVICCLERK.claims,
    )
    assert video_link(recap, "0:01:00") == ""


def test_a_youtube_cite_is_unchanged() -> None:
    recap = Recap(
        city="Longmont",
        body="City Council",
        meeting_date="October 20, 2026",
        video_id="uHFuCfd5MVQ",
        claims=CIVICCLERK.claims,
    )
    assert video_link(recap, "1:02:03") == "https://www.youtube.com/watch?v=uHFuCfd5MVQ&t=3723s"


def test_an_episode_video_url_is_the_real_media_not_a_fake_youtube_id() -> None:
    data = {
        "video_id": "civicclerk-superiorco-43",
        "source": {"platform": "direct", "media_url": "https://cpmedia.example/abc.mp4"},
    }
    assert _video_url(data) == "https://cpmedia.example/abc.mp4"


def test_an_old_civicclerk_episode_gets_no_youtube_url() -> None:
    assert _video_url({"video_id": "civicclerk-superiorco-43"}) is None


def test_vimeo_public_links_use_the_watch_page_and_keep_direct_media_for_capture():
    media = "https://vod-adaptive-ak.vimeocdn.com/exp=123~acl=public/playlist.m3u8"
    watch = "https://vimeo.com/1251412192"
    meeting_id = "vimeo-svvsd-1251412192"
    data = {
        "video_id": meeting_id,
        "source": {"platform": "direct", "media_url": media, "video_url": watch},
    }
    assert _media_url(data) == media
    assert _video_url(data) == watch
    recap = replace(CIVICCLERK, video_id=meeting_id, media_url=media, video_url=watch)
    restored = recap_from_dict(recap_to_dict(recap))
    assert restored.video_url == watch
    assert video_link(restored, "0:01:42") == f"{watch}#t=1m42s"
    assert timestamp_link(_video_url(data), 102) == f"{watch}#t=1m42s"

    # Data from a previously saved run contains only the direct media address.
    del data["source"]["video_url"]
    assert _video_url(data) == watch
    assert video_link(replace(recap, video_url=None), "0:01:42") == f"{watch}#t=1m42s"
