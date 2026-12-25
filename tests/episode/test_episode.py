import json
import shutil
from pathlib import Path

import pytest

from civiccast_brief.episode import build as B
from civiccast_brief.episode.cli import main as episode_main
from civiccast_brief.review.export import export_published
from civiccast_brief.review.store import ReviewError, ReviewStore
from civiccast_brief.site.build import build_site

CITY = Path(__file__).parents[1] / "site" / "fixtures" / "episodes" / "city.json"


@pytest.fixture
def meeting(tmp_path):
    m = tmp_path / "meeting"
    m.mkdir()
    (m / "recap.json").write_text(
        json.dumps(
            {
                "city": "Longmont",
                "body": "City Council",
                "meeting_date": "October 20, 2026",
                "video_id": "VID00000001",
                "claims": [
                    {
                        "id": "c01",
                        "topic": "Consent agenda",
                        "text": "The consent agenda passed.",
                        "timestamp": "0:25:47",
                        "quote": "The consent agenda passes.",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (m / "transcript.json").write_text(
        json.dumps(
            {
                "video_id": "VID00000001",
                "title": "City Council Regular Session - October 20, 2026",
                "segments": [
                    {
                        "start": 5,
                        "end": 6,
                        "text": "Call to order.",
                        "turn_start": True,
                        "speaker": "unknown",
                        "voice": "voice 01",
                    },
                    {
                        "start": 1547,
                        "end": 1549,
                        "text": "The consent agenda passes.",
                        "turn_start": True,
                        "speaker": "Mayor Peck",
                        "voice": "voice 02",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    (m / "speakers.json").write_text(
        json.dumps(
            {"diarization": {"labels": {"SPEAKER_03": "voice 01", "SPEAKER_00": "voice 02"}}}
        ),
        encoding="utf-8",
    )
    (m / "script.json").write_text(
        json.dumps(
            [
                {"speaker": "S1", "text": "Welcome to CivicCast Brief.", "claim_ids": []},
                {"speaker": "CHAPTER", "text": "Consent agenda", "claim_ids": ["c01"]},
                {"speaker": "S2", "text": "The consent agenda passed.", "claim_ids": ["c01"]},
            ]
        ),
        encoding="utf-8",
    )
    audio = tmp_path / "audio"
    audio.mkdir()
    (audio / "episode.mp3").write_bytes(b"\xff\xfb" + b"\0" * 998)
    (audio / "chapters.json").write_text(
        json.dumps(
            {"version": "1.2.0", "chapters": [{"startTime": 3.5, "title": "Consent agenda"}]}
        )
    )
    return m, audio


def _approved_export(tmp_path, meeting_dir):
    db = tmp_path / "review.db"
    item_id = B.stage(db, meeting_dir, meeting_dir / "script.json")
    with ReviewStore(db) as store:
        item = store.get_item(item_id)
        assert item.status == "review"
        assert item.speakers == {"voice 01": "unknown", "voice 02": "unknown"}
        store.update_content(
            item_id,
            speakers={"voice 01": "Clerk", "voice 02": "unknown"},
            recap=item.recap,
            script=item.script,
        )
        store.publish(item_id)
    out = tmp_path / "export"
    result = export_published(db, out)
    assert len(result.exported) == 1
    return result.exported[0]


def _assemble(item_dir, meeting_dir, audio):
    return B.assemble(
        item_dir=item_dir,
        meeting_dir=meeting_dir,
        script_json=meeting_dir / "script.json",
        audio_dir=audio,
        media_base_url="https://media.example.com/longmont/",
        city_slug="example",
        published="2026-10-21T09:00:00-06:00",
    )


def test_staged_and_approved_meeting_builds_into_the_site(tmp_path, meeting, monkeypatch):
    meeting_dir, audio = meeting
    monkeypatch.setattr(B, "probe_duration", lambda path: 61.234)
    item_dir = _approved_export(tmp_path, meeting_dir)
    episode = _assemble(item_dir, meeting_dir, audio)

    assert episode["id"] == "2026-10-20-example-city-council"
    assert episode["audio"] == {
        "url": "https://media.example.com/longmont/2026-10-20-example-city-council.mp3",
        "duration_s": 61.23,
        "bytes": 1000,
        "type": "audio/mpeg",
    }
    assert episode["script"].splitlines()[1] == "[S2] The consent agenda passed."
    assert episode["chapters"] == [{"start": 3.5, "title": "Consent agenda"}]
    speakers = [line["speaker"] for line in episode["transcript"]]
    assert speakers == ["Clerk", "Mayor Peck"]  # producer named voice 01; roll-call name kept

    site_in = tmp_path / "site-in"
    site_in.mkdir()
    shutil.copy(CITY, site_in / "city.json")
    (site_in / f"{episode['id']}.json").write_text(json.dumps(episode), encoding="utf-8")
    report = build_site(site_in, tmp_path / "site", "https://example.test")
    assert report.episodes == 1


def test_the_meetings_own_media_address_is_saved_for_the_still(tmp_path, meeting, monkeypatch):
    """A CivicClerk, eScribe or Vimeo meeting keeps its media address: the site takes a frame
    from it, because its video link is not a YouTube id."""
    meeting_dir, audio = meeting
    monkeypatch.setattr(B, "probe_duration", lambda path: 61.0)
    transcript = json.loads((meeting_dir / "transcript.json").read_text())
    transcript["source"] = {
        "platform": "direct",
        "media_url": "https://cpmedia.azureedge.net/superiorco/meeting.mp4",
    }
    (meeting_dir / "transcript.json").write_text(json.dumps(transcript))
    item_dir = _approved_export(tmp_path, meeting_dir)

    episode = _assemble(item_dir, meeting_dir, audio)

    assert episode["media_url"] == "https://cpmedia.azureedge.net/superiorco/meeting.mp4"


def test_a_youtube_meeting_saves_no_media_address(tmp_path, meeting, monkeypatch):
    meeting_dir, audio = meeting
    monkeypatch.setattr(B, "probe_duration", lambda path: 61.0)
    item_dir = _approved_export(tmp_path, meeting_dir)
    assert _assemble(item_dir, meeting_dir, audio)["media_url"] is None


def test_assemble_refuses_a_script_changed_after_approval(tmp_path, meeting, monkeypatch):
    meeting_dir, audio = meeting
    monkeypatch.setattr(B, "probe_duration", lambda path: 1.0)
    item_dir = _approved_export(tmp_path, meeting_dir)
    script = json.loads((meeting_dir / "script.json").read_text())
    script[2]["text"] = "The consent agenda failed."
    (meeting_dir / "script.json").write_text(json.dumps(script))
    with pytest.raises(B.EpisodeError, match="approved script differs"):
        _assemble(item_dir, meeting_dir, audio)


def test_assemble_refuses_an_unapproved_folder(tmp_path, meeting):
    meeting_dir, audio = meeting
    item = tmp_path / "item"
    item.mkdir()
    (item / "item.json").write_text(json.dumps({"status": "draft"}))
    with pytest.raises(B.EpisodeError, match="not a published export"):
        _assemble(item, meeting_dir, audio)


def test_roundup_stages_and_assembles_without_a_transcript(tmp_path, meeting, monkeypatch):
    meeting_dir, audio = meeting
    monkeypatch.setattr(B, "probe_duration", lambda path: 10.0)
    recap = json.loads((meeting_dir / "recap.json").read_text())
    recap["video_id"] = "roundup"
    recap["meeting_date"] = "October 6, 2026 and October 20, 2026"
    # Seven bodies joined, as on 10 November 2026: past the site's 120-character board limit.
    recap["body"] = " and ".join(f"Longmont Advisory Board Number {n}" for n in range(7))
    (meeting_dir / "recap.json").write_text(json.dumps(recap))
    (meeting_dir / "transcript.json").unlink()
    (meeting_dir / "speakers.json").unlink()

    db = tmp_path / "review.db"
    item_id = B.stage(db, meeting_dir, meeting_dir / "script.json")
    with ReviewStore(db) as store:
        assert store.get_item(item_id).meeting_id == "roundup October 6, 2026 and October 20, 2026"
        store.publish(item_id)
    item_dir = export_published(db, tmp_path / "export").exported[0]
    episode = _assemble(item_dir, meeting_dir, audio)

    assert episode["id"] == "2026-10-20-example-weekly-roundup"
    # The dates are a range, not every date strung together.
    assert episode["headline"] == "Longmont weekly roundup, Oct. 6 – Oct. 20"
    assert episode["video_url"] is None and episode["transcript"] is None
    assert episode["board"] == "Weekly roundup"


def _roundup(tmp_path, meeting_dir):
    recap = json.loads((meeting_dir / "recap.json").read_text())
    recap["video_id"] = "roundup"
    recap["meeting_date"] = "October 6, 2026 and October 20, 2026"
    recap["claims"][0]["id"] = "m2-c01"
    recap["claims"][0]["text"] = "[October 20, 2026 meeting] The consent agenda passed."
    (meeting_dir / "recap.json").write_text(json.dumps(recap))
    (meeting_dir / "transcript.json").unlink()
    (meeting_dir / "speakers.json").unlink()
    db = tmp_path / "review.db"
    item_id = B.stage(db, meeting_dir, meeting_dir / "script.json")
    with ReviewStore(db) as store:
        store.publish(item_id)
    return export_published(db, tmp_path / "export").exported[0]


def test_roundup_uses_its_written_title_when_it_passes(tmp_path, meeting, monkeypatch):
    meeting_dir, audio = meeting
    monkeypatch.setattr(B, "probe_duration", lambda path: 10.0)
    item_dir = _roundup(tmp_path, meeting_dir)
    (meeting_dir / "title.json").write_text(
        json.dumps({"title": "Longmont council passes its consent agenda", "claim_ids": ["m2-c01"]})
    )
    assert _assemble(item_dir, meeting_dir, audio)["headline"] == (
        "Longmont council passes its consent agenda"
    )


def test_a_written_title_with_a_fact_the_claims_lack_keeps_the_dated_title(
    tmp_path, meeting, monkeypatch
):
    """A failing title is not a failed episode: the title step and the article stage both keep
    the fallback, and the episode still builds (Louisville, 26 November 2026)."""
    meeting_dir, audio = meeting
    monkeypatch.setattr(B, "probe_duration", lambda path: 10.0)
    item_dir = _roundup(tmp_path, meeting_dir)
    (meeting_dir / "title.json").write_text(
        json.dumps({"title": "Council passes consent agenda 7-0", "claim_ids": ["m2-c01"]})
    )
    assert _assemble(item_dir, meeting_dir, audio)["headline"] == (
        "Longmont weekly roundup, Oct. 6 – Oct. 20"
    )


def test_a_title_written_by_an_older_checker_does_not_fail_the_episode(
    tmp_path, meeting, monkeypatch
):
    """The live case: a title.json saved on 15 November failed the current news_headline check
    on 26 November and the roundup episode was never built. It now keeps the dated title."""
    meeting_dir, audio = meeting
    monkeypatch.setattr(B, "probe_duration", lambda path: 10.0)
    recap = json.loads((meeting_dir / "recap.json").read_text())
    recap["claims"].append(
        {
            "id": "m1-c09",
            "topic": "Road program",
            "text": "[October 6, 2026 meeting] The council approved a $5 million road contract.",
            "timestamp": "0:40:00",
            "quote": "The council approved a $5 million road contract.",
        }
    )
    (meeting_dir / "recap.json").write_text(json.dumps(recap))
    item_dir = _roundup(tmp_path, meeting_dir)
    (meeting_dir / "title.json").write_text(
        json.dumps({"title": "Council discusses the weather", "claim_ids": ["m2-c01"]})
    )
    assert _assemble(item_dir, meeting_dir, audio)["headline"] == (
        "Longmont weekly roundup, Oct. 6 – Oct. 20"
    )


def _story(passed_text="The consent agenda passed."):
    return {
        "headline": "Consent agenda passes",
        "dek": "",
        "sections": [{"heading": None, "paragraphs": [{"text": passed_text, "cites": ["c01"]}]}],
        "votes": [
            {"motion": "Consent agenda", "result": "passed", "tally": None, "claim_id": "c01"}
        ],
        "quotes": [{"claim_id": "c01", "speaker": "Mayor Peck"}],
    }


def _published_article(tmp_path, meeting_dir, story):
    from civiccast_brief.article.__main__ import main as article_main

    (meeting_dir / "article.json").write_text(json.dumps(story), encoding="utf-8")
    db = tmp_path / "articles.db"
    code = article_main(
        [
            "stage",
            "--db",
            str(db),
            "--recap",
            str(meeting_dir / "recap.json"),
            "--article",
            str(meeting_dir / "article.json"),
        ]
    )
    assert code == 0
    with ReviewStore(db) as store:
        [item] = store.list_items()
        # The story passed its check, so it was published with no press.
        assert item.kind == "article" and item.status == "published"
    [folder] = export_published(db, tmp_path / "article-export").exported
    return db, folder


def test_a_published_article_is_added_to_the_episode_in_the_site_format(
    tmp_path, meeting, monkeypatch
):
    meeting_dir, audio = meeting
    monkeypatch.setattr(B, "probe_duration", lambda path: 61.234)
    item_dir = _approved_export(tmp_path, meeting_dir)
    _, article_dir = _published_article(tmp_path, meeting_dir, _story())
    episode = B.assemble(
        item_dir=item_dir,
        meeting_dir=meeting_dir,
        script_json=meeting_dir / "script.json",
        audio_dir=audio,
        media_base_url="https://media.example.com/longmont/",
        city_slug="example",
        published="2026-10-21T09:00:00-06:00",
        article_dir=article_dir,
    )
    article = episode["article"]
    assert article["headline"] == "Consent agenda passes"
    assert article["sections"][0]["paragraphs"][0]["cites"] == [{"claim": 0, "start_s": 1547}]
    assert article["votes"] == [
        {"motion": "Consent agenda", "result": "passed", "tally": None, "start_s": 1547}
    ]
    # The quote is the claim's verbatim words. "Mayor Peck" is heard only in the captions and
    # no record in this meeting holds the name, so the printed title replaces the name.
    assert article["quotes"] == [
        {"text": "The consent agenda passes.", "speaker": "The mayor", "start_s": 1547}
    ]


def test_assembly_uses_checked_article_export_and_rejects_changed_bytes(
    tmp_path, meeting, monkeypatch
):
    meeting_dir, _ = meeting
    _, article_dir = _published_article(tmp_path, meeting_dir, _story())

    def repeat_check(*args, **kwargs):
        raise AssertionError("assembly must use the article checked on the desk")

    monkeypatch.setattr(B, "check_article", repeat_check)
    options = {
        "article_dir": article_dir,
        "meeting_dir": meeting_dir,
        "city_slug": "example",
        "published": "2026-10-21T09:00:00-06:00",
    }
    assert B.assemble_story(**options)["article"]["headline"] == "Consent agenda passes"
    path = article_dir / "article.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["headline"] = "Changed after export"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(B.EpisodeError, match="does not match its desk hash"):
        B.assemble_story(**options)


def _edited_to_fail_its_check(tmp_path, meeting_dir):
    """A story an editor changed on the desk, adding a number its cited claim does not have, then
    published by hand. Returns its export folder."""
    db, _ = _published_article(tmp_path, meeting_dir, _story())
    with ReviewStore(db) as store:
        [item] = store.list_items()
        store.update_content(item.id, article=_story("The consent agenda passed 7-0."))
        store.publish(item.id)
    [article_dir] = export_published(db, tmp_path / "article-export").exported
    return article_dir


def _change_item(article_dir, **changes):
    path = article_dir / "item.json"
    meta = json.loads(path.read_text(encoding="utf-8")) | changes
    path.write_text(json.dumps(meta), encoding="utf-8")


def test_a_story_an_editor_published_goes_out_even_when_it_fails_the_check(
    tmp_path, meeting, monkeypatch
):
    """Scott, Dec 2026: when a person presses Publish on a story that failed the automatic check,
    the person's Publish wins."""
    meeting_dir, audio = meeting
    monkeypatch.setattr(B, "probe_duration", lambda path: 61.234)
    item_dir = _approved_export(tmp_path, meeting_dir)
    article_dir = _edited_to_fail_its_check(tmp_path, meeting_dir)
    episode = B.assemble(
        item_dir=item_dir,
        meeting_dir=meeting_dir,
        script_json=meeting_dir / "script.json",
        audio_dir=audio,
        media_base_url="https://media.example.com/longmont/",
        city_slug="example",
        published="2026-10-21T09:00:00-06:00",
        article_dir=article_dir,
    )
    [section] = episode["article"]["sections"]
    assert section["paragraphs"][0]["text"] == "The consent agenda passed 7-0."


@pytest.mark.parametrize(
    "changes",
    [
        {"published_by": None},
        {"published_by": ""},
        {"published_by": "auto-publish (recheck passed)"},
        {"published_by": "producer screen (approved before the desk)"},
        {"content_hash": None},
    ],
)
def test_a_failing_story_with_no_person_or_no_hash_on_record_is_still_refused(
    tmp_path, meeting, changes
):
    meeting_dir, _ = meeting
    article_dir = _edited_to_fail_its_check(tmp_path, meeting_dir)
    _change_item(article_dir, **changes)
    with pytest.raises(B.EpisodeError, match="number 7 is not in the cited claims"):
        B.assemble_story(
            article_dir=article_dir,
            meeting_dir=meeting_dir,
            city_slug="example",
            published="2026-10-21T09:00:00-06:00",
        )


def test_a_person_s_publish_does_not_cover_text_changed_after_it(tmp_path, meeting):
    meeting_dir, _ = meeting
    article_dir = _edited_to_fail_its_check(tmp_path, meeting_dir)
    path = article_dir / "article.json"
    story = json.loads(path.read_text(encoding="utf-8")) | {"headline": "Changed after export"}
    path.write_text(json.dumps(story), encoding="utf-8")
    with pytest.raises(B.EpisodeError, match="does not match its desk hash"):
        B.assemble_story(
            article_dir=article_dir,
            meeting_dir=meeting_dir,
            city_slug="example",
            published="2026-10-21T09:00:00-06:00",
        )


def _passing_script(meeting_dir):
    """A script that passes the deterministic check, with the recap claims it needs."""
    recap = json.loads((meeting_dir / "recap.json").read_text(encoding="utf-8"))
    recap["claims"].append(
        {
            "id": "c02",
            "topic": "Live stream",
            "text": "The meeting video is on the city's YouTube channel.",
            "timestamp": "0:00:05",
            "quote": "Call to order.",
        }
    )
    (meeting_dir / "recap.json").write_text(json.dumps(recap), encoding="utf-8")
    lines = [
        {"speaker": "S1", "text": "CivicCast Brief, Longmont, October twentieth.", "claim_ids": []},
        {"speaker": "CHAPTER", "text": "Consent agenda", "claim_ids": ["c01"]},
        {"speaker": "S1", "text": "The consent agenda passed.", "claim_ids": ["c01"]},
        {
            "speaker": "S2",
            "text": "Watch the meeting video on the city's YouTube channel.",
            "claim_ids": ["c02"],
        },
    ]
    path = meeting_dir / "passing-script.json"
    path.write_text(json.dumps(lines), encoding="utf-8")
    return path


def test_stage_checks_the_script_and_publishes_it_at_once(tmp_path, meeting):
    meeting_dir, _ = meeting
    script = _passing_script(meeting_dir)
    db = tmp_path / "review.db"
    item_id = B.stage(db, meeting_dir, script)
    with ReviewStore(db) as store:
        item = store.get_item(item_id)
    assert item.checks_passed is True
    assert item.status == "published"
    assert item.body == "City Council"


def test_stage_rechecks_the_same_failed_script_with_the_recorded_roster(tmp_path, meeting):
    meeting_dir, _ = meeting
    script = _passing_script(meeting_dir)
    recap_path = meeting_dir / "recap.json"
    recap = json.loads(recap_path.read_text(encoding="utf-8"))
    recap["claims"][0]["text"] = "Morgan said the consent agenda passed."
    recap_path.write_text(json.dumps(recap), encoding="utf-8")
    lines = json.loads(script.read_text(encoding="utf-8"))
    lines[2]["text"] = "Morgan Torres said the consent agenda passed."
    script.write_text(json.dumps(lines), encoding="utf-8")
    db = tmp_path / "review.db"
    command = ["stage", "--db", str(db), "--meeting", str(meeting_dir), "--script", str(script)]
    assert episode_main([*command, "--require-published"]) == 1
    with ReviewStore(db) as store:
        [draft] = store.list_items()
    assert draft.status == "review" and draft.checks_passed is False
    assert "Torres" in draft.checks_note

    roster = "body-roster.json"
    (tmp_path / roster).write_text(
        json.dumps(
            {
                "city": "Longmont",
                "body": "City Council",
                "members": [
                    {"name": "Morgan Torres", "first": "Morgan", "last": "Torres", "role": "Member"}
                ],
            }
        ),
        encoding="utf-8",
    )
    (meeting_dir / "speakers.json").write_text(
        json.dumps({"roster": {"file": roster, "city": "Longmont", "body": "City Council"}}),
        encoding="utf-8",
    )
    assert episode_main([*command, "--recheck", "--require-published"]) == 0
    assert episode_main([*command, "--recheck", "--require-published"]) == 0
    with ReviewStore(db) as store:
        [published] = store.list_items()
        actions = [entry.action for entry in store.history(draft.id)]
    assert published.id == draft.id and published.content_hash == draft.content_hash
    assert published.checks_passed is True and published.status == "published"
    assert published.published_hash == draft.content_hash
    assert actions == ["published", "rechecked", "staged"]


def test_recheck_respects_an_editorial_hold(tmp_path, meeting):
    meeting_dir, _ = meeting
    db = tmp_path / "review.db"
    script = meeting_dir / "script.json"
    item_id = B.stage(db, meeting_dir, script)
    with ReviewStore(db) as store:
        store.hold(item_id)
    with pytest.raises(ReviewError, match="not a failed staged draft"):
        B.stage(db, meeting_dir, script, recheck=True)
    with ReviewStore(db) as store:
        assert store.get_item(item_id).status == "held"


def test_stage_review_only_keeps_a_passing_script_in_review(tmp_path, meeting):
    meeting_dir, _ = meeting
    script = _passing_script(meeting_dir)
    db = tmp_path / "review.db"
    item_id = B.stage(db, meeting_dir, script, auto_publish=False)
    with ReviewStore(db) as store:
        item = store.get_item(item_id)
    assert item.checks_passed is True
    assert item.status == "review"


def test_the_stage_command_with_review_only_holds_a_passing_script(tmp_path, meeting):
    meeting_dir, _ = meeting
    script = _passing_script(meeting_dir)
    db = tmp_path / "review.db"
    code = episode_main(
        [
            "stage",
            "--db",
            str(db),
            "--meeting",
            str(meeting_dir),
            "--script",
            str(script),
            "--review-only",
        ]
    )
    assert code == 0
    with ReviewStore(db) as store:
        [item] = store.list_items()
    assert item.checks_passed is True
    assert item.status == "review"


def test_a_saved_script_with_the_old_disclaimer_line_still_passes(tmp_path, meeting):
    meeting_dir, _ = meeting
    script = _passing_script(meeting_dir)
    lines = json.loads(script.read_text(encoding="utf-8"))
    lines.insert(
        1,
        {
            "speaker": "S2",
            "text": "This episode is AI-generated from the public meeting video; "
            "check the official record.",
            "claim_ids": [],
        },
    )
    script.write_text(json.dumps(lines), encoding="utf-8")
    db = tmp_path / "review.db"
    item_id = B.stage(db, meeting_dir, script)
    with ReviewStore(db) as store:
        item = store.get_item(item_id)
    assert item.checks_passed is True
    assert "AI-generated" not in item.script


def test_a_failing_script_is_held_in_review(tmp_path, meeting):
    meeting_dir, _ = meeting
    # The fixture's own script has no outro, so it fails the check.
    db2 = tmp_path / "review2.db"
    failing = B.stage(db2, meeting_dir, meeting_dir / "script.json")
    with ReviewStore(db2) as store:
        item = store.get_item(failing)
    assert item.checks_passed is False
    assert item.status == "review"


def test_a_story_citing_a_document_page_keeps_its_page_in_the_site_format(
    tmp_path, meeting, monkeypatch
):
    meeting_dir, audio = meeting
    monkeypatch.setattr(B, "probe_duration", lambda path: 61.234)
    url = "https://longmont.primegov.com/Public/CompiledDocument?meetingTemplateId=9&compileOutputType=1"
    (meeting_dir / "documents.json").write_text(
        json.dumps(
            {
                "format": 1,
                "documents": [
                    {
                        "kind": "minutes",
                        "url": url,
                        "sha256": "0" * 64,
                        "pages": [{"page": 3, "text": "Consent Agenda. Carried: 7 - 0"}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    story = _story("The consent agenda passed 7-0.")
    story["sections"][0]["paragraphs"][0]["pages"] = ["d1p3"]
    item_dir = _approved_export(tmp_path, meeting_dir)
    _, article_dir = _published_article(tmp_path, meeting_dir, story)
    episode = B.assemble(
        item_dir=item_dir,
        meeting_dir=meeting_dir,
        script_json=meeting_dir / "script.json",
        audio_dir=audio,
        media_base_url="https://media.example.com/longmont/",
        city_slug="example",
        published="2026-10-21T09:00:00-06:00",
        article_dir=article_dir,
    )
    paragraph = episode["article"]["sections"][0]["paragraphs"][0]
    assert paragraph["pages"] == [{"kind": "minutes", "url": url, "page": 3}]


def test_a_published_article_becomes_a_stand_alone_story_file_with_no_episode(tmp_path, meeting):
    meeting_dir, _ = meeting  # no episode is staged, approved or assembled
    _, article_dir = _published_article(tmp_path, meeting_dir, _story())
    story = B.assemble_story(
        article_dir=article_dir,
        meeting_dir=meeting_dir,
        city_slug="example",
        published="2026-10-21T09:00:00-06:00",
    )
    # Same id the meeting's episode gets, so the site can merge the two later.
    assert story["id"] == "2026-10-20-example-city-council"
    assert story["article"]["headline"] == "Consent agenda passes"
    assert "audio" not in story and "script" not in story
    assert story["video_url"].startswith("https://www.youtube.com/")

    site_in = tmp_path / "site-in"
    (site_in / "stories").mkdir(parents=True)
    shutil.copy(CITY, site_in / "city.json")
    (site_in / "stories" / f"{story['id']}.json").write_text(json.dumps(story), encoding="utf-8")
    report = build_site(site_in, tmp_path / "site", "https://example.test")
    assert (report.episodes, report.stories) == (0, 1)
    assert (tmp_path / "site" / "stories" / story["id"] / "index.html").is_file()


def test_an_episode_id_has_only_what_the_site_accepts():
    """The Urban Renewal Authority's body name has parentheses and starts with the city's name;
    its episode id was "2026-11-10-longmont-longmont-urban-renewal-authority-(lura)", which the
    site build refused, so the whole weekly deploy failed."""
    from civiccast_brief.script.recap import Recap

    recap = Recap(
        city="Longmont",
        body="Longmont Urban Renewal Authority (LURA)",
        meeting_date="November 10, 2026",
        video_id="VID00000002",
        claims=(),
    )
    assert B.episode_slug(recap, "longmont") == "2026-11-10-longmont-urban-renewal-authority-lura"
    council = Recap(
        city="Longmont",
        body="City Council",
        meeting_date="November 3, 2026",
        video_id="VID00000003",
        claims=(),
    )
    assert B.episode_slug(council, "longmont") == "2026-11-03-longmont-city-council"


def test_a_second_meeting_of_one_body_on_a_day_takes_its_session_kind():
    """Nov 11 2026: Longmont's Board of Education held a Regular Meeting and a Study Session.
    Both were Vimeo videos, so both ids came out "2026-11-11-longmont-board-of-education"."""
    body = "Board of Education"
    assert (
        B.meeting_suffix(
            "2026-11-11 Board of Education Study Session (Audio Only)",
            body,
            "vimeo-svvsd-1246360665",
            "longmont",
        )
        == "study-session"
    )
    assert (
        B.meeting_suffix(
            "2026-11-11 Board of Education Regular Meeting",
            body,
            "vimeo-svvsd-1246050052",
            "longmont",
        )
        == "regular-meeting"
    )
    # A title with no session kind left gives a short suffix from the video id.
    assert (
        B.meeting_suffix("2026-11-11 Board of Education", body, "vimeo-svvsd-1246360665")
        == "46360665"
    )
    # No title at all is the same fallback.
    assert B.meeting_suffix("", body, "vimeo-svvsd-1246360665") == "46360665"


#: The id the site refused on 2026-12-02: Boulder's second same-day meeting, 84 characters.
_BOULDER_LONG_ID = (
    "2026-12-02-boulder-environmental-advisory-board-12-2-26-eab-breakout-room-discussion"
)


def test_a_long_episode_id_is_shortened_to_what_the_site_accepts():
    """The second same-day meeting got a session-kind suffix and the id ran to 84 characters,
    so the site build refused the file and nothing deployed."""
    from civiccast_brief.site.model import SLUG_MAX_LENGTH, SLUG_RE

    assert len(_BOULDER_LONG_ID) == 84
    fitted = B.fit_episode_id(_BOULDER_LONG_ID, "VID00000003")
    assert len(fitted) <= SLUG_MAX_LENGTH
    assert SLUG_RE.match(fitted)
    # The start is kept and the video id's tail ends it, so the id still names the meeting.
    assert fitted.startswith("2026-12-02-boulder-environmental-advisory-board-")
    assert fitted.endswith("-00000003")
    # Its same-day sibling, the plain id, is short and stays byte-identical.
    sibling = "2026-12-02-boulder-environmental-advisory-board"
    assert B.fit_episode_id(sibling, "VID00000002") == sibling
    assert fitted != sibling


def test_an_id_exactly_at_the_limit_is_not_changed():
    from civiccast_brief.site.model import SLUG_MAX_LENGTH

    exact = "2026-11-03-" + "a" * (SLUG_MAX_LENGTH - 11)
    assert len(exact) == SLUG_MAX_LENGTH
    assert B.fit_episode_id(exact, "VID00000009") == exact


def test_fitting_an_id_twice_gives_the_same_id():
    once = B.fit_episode_id(_BOULDER_LONG_ID, "VID00000003")
    assert B.fit_episode_id(once, "VID00000003") == once


def test_a_long_body_name_gives_an_id_the_site_accepts():
    """A single meeting whose own body name runs past the limit is fitted on the way out of
    ``episode_slug``, so the assemble and story steps cannot write an id the site refuses."""
    from civiccast_brief.script.recap import Recap
    from civiccast_brief.site.model import SLUG_RE

    recap = Recap(
        city="Boulder",
        body="Boulder Environmental Advisory Board and Open Space Board of Trustees Members",
        meeting_date="December 2, 2026",
        video_id="VID00000004",
        claims=(),
    )
    raw = "2026-12-02-boulder-environmental-advisory-board-and-open-space-board-of-trustees-members"
    assert len(raw) > 80  # the body alone runs past the site's limit
    fitted = B.episode_slug(recap, "boulder")
    assert fitted == B.fit_episode_id(raw, "VID00000004")
    assert SLUG_RE.match(fitted)
    assert len(fitted) <= 80


def test_a_story_can_be_given_its_own_id(tmp_path, meeting):
    meeting_dir, _ = meeting
    _, article_dir = _published_article(tmp_path, meeting_dir, _story())
    story = B.assemble_story(
        article_dir=article_dir,
        meeting_dir=meeting_dir,
        city_slug="example",
        published="2026-10-21T09:00:00-06:00",
        slug="2026-10-20-example-city-council-regular-meeting",
    )
    assert story["id"] == "2026-10-20-example-city-council-regular-meeting"


def test_a_written_title_starts_with_a_capital(tmp_path, meeting, monkeypatch):
    """The 10 November 2026 roundup went live as 'city council advances ordinance ...'."""
    meeting_dir, audio = meeting
    monkeypatch.setattr(B, "probe_duration", lambda path: 10.0)
    item_dir = _roundup(tmp_path, meeting_dir)
    (meeting_dir / "title.json").write_text(
        json.dumps({"title": "council passes its consent agenda", "claim_ids": ["m2-c01"]})
    )
    assert _assemble(item_dir, meeting_dir, audio)["headline"] == (
        "Council passes its consent agenda"
    )


def test_a_dated_headline_does_not_name_the_city_twice(tmp_path):
    """Live on 13 November 2026: 'Longmont Longmont Housing Authority Advisory Board, ...'."""
    from types import SimpleNamespace as NS

    def headline(body):
        recap = NS(city="Longmont", body=body, meeting_date="November 10, 2026")
        return B._headline(recap, tmp_path, roundup=False)

    assert headline("Longmont Housing Authority Advisory Board") == (
        "Longmont Housing Authority Advisory Board, November 10, 2026"
    )
    assert headline("City Council") == "Longmont City Council, November 10, 2026"


def test_the_dated_headline_names_the_place_the_boards_channel_names(tmp_path):
    """Louisville, 17 November 2026: the school board's episode went out as "Boulder Board of
    Education" because the shared roster heads its city "Boulder"; the district's own channel
    names Boulder Valley."""
    from types import SimpleNamespace as NS

    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "dfQ44_yL_ac.info.json").write_text(
        json.dumps({"channel": "Boulder Valley School District Board of Education"}),
        encoding="utf-8",
    )
    (raw / "council.info.json").write_text(
        json.dumps({"channel": "Louisville City Council"}), encoding="utf-8"
    )
    board = NS(city="Boulder", body="Board of Education", meeting_date="November 17, 2026")
    assert B._headline(board, tmp_path, roundup=False) == (
        "Boulder Valley Board of Education, November 17, 2026"
    )
    # A city's own channel names only the header's city before the body: its headline as before.
    council = NS(city="Louisville", body="City Council", meeting_date="November 17, 2026")
    assert B._headline(council, tmp_path, roundup=False) == (
        "Louisville City Council, November 17, 2026"
    )


def test_a_script_with_no_facts_is_held_not_published(tmp_path, meeting):
    # Boulder, Nov 15 2026: a recap with no claims gave a 24-second welcome and sign-off that
    # published by itself.
    meeting_dir, _ = meeting
    recap = json.loads((meeting_dir / "recap.json").read_text(encoding="utf-8"))
    recap["claims"] = []
    (meeting_dir / "recap.json").write_text(json.dumps(recap), encoding="utf-8")
    (meeting_dir / "script.json").write_text(
        json.dumps(
            [
                {"speaker": "S1", "text": "Welcome to CivicCast Brief.", "claim_ids": []},
                {"speaker": "S2", "text": "That's all for this week.", "claim_ids": []},
            ]
        ),
        encoding="utf-8",
    )
    db = tmp_path / "review.db"
    item_id = B.stage(db, meeting_dir, meeting_dir / "script.json")
    with ReviewStore(db) as store:
        item = store.get_item(item_id)
    assert item.status == "review"
    assert item.checks_passed is False
    assert "states no fact" in item.checks_note


def test_a_built_file_gets_name_fixes_from_the_current_records_and_nothing_else(tmp_path, meeting):
    meeting, _ = meeting
    # The captions misheard the mayor; the roster was added after the episode was built.
    data = json.loads((meeting / "transcript.json").read_text(encoding="utf-8"))
    data["segments"][1]["text"] = "Mayor Peek, the consent agenda passes."
    (meeting / "transcript.json").write_text(json.dumps(data), encoding="utf-8")
    built = tmp_path / "ep.json"
    approved = {"id": "ep", "published": "2026-10-21T09:00:00-06:00", "name_fixes": []}
    built.write_text(json.dumps(approved), encoding="utf-8")
    assert B.refresh_name_fixes(built, meeting) is False  # no roster: nothing to fix

    roster = tmp_path / "roster.json"
    member = {"name": "Joan Peck", "first": "Joan", "last": "Peck", "role": "Mayor"}
    roster.write_text(
        json.dumps(
            {"city": "Longmont", "body": "City Council", "state": "CO", "members": [member]}
        ),
        encoding="utf-8",
    )
    speakers = json.loads((meeting / "speakers.json").read_text(encoding="utf-8"))
    speakers["roster"] = {"file": str(roster)}
    (meeting / "speakers.json").write_text(json.dumps(speakers), encoding="utf-8")

    assert B.refresh_name_fixes(built, meeting) is True
    after = json.loads(built.read_text(encoding="utf-8"))
    assert after["name_fixes"] == B.meeting_name_fixes(meeting)
    assert any(fix["to"].endswith("Joan Peck") for fix in after["name_fixes"])
    assert {k: v for k, v in after.items() if k != "name_fixes"} == {
        "id": "ep",
        "published": "2026-10-21T09:00:00-06:00",
    }
    assert B.refresh_name_fixes(built, meeting) is False


def _city_rosters(root: Path) -> None:
    council = {"city": "Longmont", "body": "City Council", "state": "CO", "members": []}
    council["members"] = [
        {"name": "Diane Crist", "first": "Diane", "last": "Crist", "role": "Ward 1"}
    ]
    library = {**council, "body": "Library Advisory Board", "members": []}
    (root / "cities" / "longmont" / "rosters").mkdir(parents=True)
    (root / "cities" / "longmont" / "roster.json").write_text(json.dumps(council), encoding="utf-8")
    board = root / "cities" / "longmont" / "rosters" / "library-advisory-board.json"
    board.write_text(json.dumps(library), encoding="utf-8")


def test_an_old_run_that_wrote_default_for_its_roster_uses_the_city_roster_of_its_body(
    tmp_path,
):
    # Runs before Nov 6, 2026 wrote "default" for the built-in Longmont council roster.
    _city_rosters(tmp_path)
    meeting = tmp_path / "runs" / "legacy" / "jhsFsEz0P5A"
    meeting.mkdir(parents=True)
    used = {"file": "default", "city": "Longmont", "body": "City Council"}
    (meeting / "speakers.json").write_text(json.dumps({"roster": used}), encoding="utf-8")
    found = B._roster_of(meeting)
    assert found is not None
    roster, path = found
    assert [m.name for m in roster.members] == ["Diane Crist"]
    assert Path(path) == tmp_path / "cities" / "longmont" / "roster.json"

    # A body with no roster file of its own gets none, not another body's.
    used["body"] = "Planning and Zoning Commission"
    (meeting / "speakers.json").write_text(json.dumps({"roster": used}), encoding="utf-8")
    assert B._roster_of(meeting) is None


def _golden_city(root: Path) -> tuple[Path, Path]:
    """A Golden city folder with a council roster and a planning commission roster."""
    city = root / "city"
    (city / "rosters").mkdir(parents=True)
    (city / "city.json").write_text(json.dumps({"name": "Golden"}), encoding="utf-8")
    council = {
        "city": "Golden",
        "body": "City Council",
        "state": "CO",
        "members": [{"name": "Diane Crist", "first": "Diane", "last": "Crist", "role": "Ward 1"}],
    }
    (city / "roster.json").write_text(json.dumps(council), encoding="utf-8")
    planning = {
        "city": "Golden",
        "body": "Planning Commission",
        "state": "CO",
        "members": [{"name": "Joan Peck", "first": "Joan", "last": "Peck", "role": "Commissioner"}],
    }
    planning_path = city / "rosters" / "planning-commission.json"
    planning_path.write_text(json.dumps(planning), encoding="utf-8")
    return city, planning_path


def test_a_body_roster_finds_the_city_folder_and_the_other_rosters(tmp_path):
    # #178: a body roster lives at <city>/rosters/<body>.json, so the city folder is its
    # parent's parent, not its own parent.
    _, planning_path = _golden_city(tmp_path)
    meeting = tmp_path / "meeting"
    meeting.mkdir()
    (meeting / "speakers.json").write_text(
        json.dumps({"roster": {"file": str(planning_path)}}), encoding="utf-8"
    )
    people = B._people_of(meeting, None)
    assert people.places == frozenset({"golden"})
    names = [person.name for person in people.persons]
    assert "Joan Peck" in names  # the meeting's own body roster
    assert "Diane Crist" in names  # the other roster (<city>/rosters was found)
    assert names.count("Joan Peck") == 1  # own roster is not added again as an "other"


def test_a_city_roster_still_finds_the_city_folder(tmp_path):
    city, _ = _golden_city(tmp_path)
    meeting = tmp_path / "meeting"
    meeting.mkdir()
    (meeting / "speakers.json").write_text(
        json.dumps({"roster": {"file": str(city / "roster.json")}}), encoding="utf-8"
    )
    people = B._people_of(meeting, None)
    assert people.places == frozenset({"golden"})
    names = [person.name for person in people.persons]
    assert "Diane Crist" in names
    assert "Joan Peck" in names  # the body roster beside it is still another roster
    assert names.count("Diane Crist") == 1
