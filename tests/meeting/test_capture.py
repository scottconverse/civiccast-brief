import json
import subprocess
import sys
import types
from datetime import UTC, datetime
from pathlib import Path

import pytest

from civiccast_brief.article.writer import video_link
from civiccast_brief.citybuild import browser as chrome
from civiccast_brief.citybuild.fetch import FetchError
from civiccast_brief.meeting import capture as C
from civiccast_brief.meeting import direct, pipeline
from civiccast_brief.meeting.cli import main as meeting_main
from civiccast_brief.record import proc
from civiccast_brief.script.recap import load_recap


def test_video_id_must_look_like_a_youtube_id(tmp_path):
    with pytest.raises(C.CaptureError, match="not a YouTube video id"):
        C.capture_captions("bad id; rm -rf", tmp_path)


SRV3 = (
    b'<?xml version="1.0" encoding="utf-8" ?><timedtext format="3"><body>'
    b'<p t="0" d="1000" w="1"><s ac="0">&gt;&gt; hello</s></p>'
    b"</body></timedtext>"
)


class FakeRunner:
    """Stands in for ``proc.run``: records the argv and writes what yt-dlp would write."""

    def __init__(self, work, returncode=0, stderr="", write=True):
        self.work, self.returncode, self.stderr, self.write = work, returncode, stderr, write
        self.calls = []

    def __call__(self, argv, *, timeout_s, env, cwd=None):
        self.calls.append(list(argv))
        if self.write:
            (self.work / "abc123XYZ_-.en.srv3").write_bytes(SRV3)
            info = {
                "id": "abc123XYZ_-",
                "title": "City Council Regular Session - 20 October 2026",
                "channel_id": "UCbIqNnmnUXr1bWfNvYRyaAQ",
            }
            (self.work / "abc123XYZ_-.info.json").write_text(json.dumps(info), encoding="utf-8")
        return proc.ProcessResult(
            argv=tuple(argv), returncode=self.returncode, stdout=b"", stderr=self.stderr
        )


def test_captions_are_fetched_in_process_with_the_named_python(tmp_path):
    work = tmp_path / "raw"
    work.mkdir()
    runner = FakeRunner(work)
    result = C.capture_captions("abc123XYZ_-", work, python="python-test.exe", runner=runner)
    argv = runner.calls[0]
    assert argv[:3] == ["python-test.exe", "-m", "yt_dlp"]
    assert argv[-1] == "https://www.youtube.com/watch?v=abc123XYZ_-"
    assert "--skip-download" in argv
    assert result.caption_reused is False
    assert result.caption_file.name == "abc123XYZ_-.en.srv3"
    assert result.info["title"].startswith("City Council")
    assert result.info["channel_id"] == "UCbIqNnmnUXr1bWfNvYRyaAQ"
    assert result.segments == [{"start_ms": 0, "end_ms": 1000, "text": ">> hello"}]


def test_a_caption_file_already_there_is_reused_without_calling_youtube(tmp_path):
    (tmp_path / "abc123XYZ_-.en.srv3").write_bytes(SRV3)

    def no_call(*a, **k):
        pytest.fail("yt-dlp was called")

    result = C.capture_captions("abc123XYZ_-", tmp_path, runner=no_call)
    assert result.caption_reused is True
    assert result.segments[0]["text"] == ">> hello"


def test_a_failed_ytdlp_becomes_a_capture_error_with_the_bot_check(tmp_path):
    runner = FakeRunner(
        tmp_path, returncode=1, stderr="ERROR: Sign in to confirm you're not a bot", write=False
    )
    with pytest.raises(C.CaptureError, match="yt-dlp failed") as raised:
        C.capture_captions("abc123XYZ_-", tmp_path, python="py", runner=runner)
    assert "not a bot" in str(raised.value)


def test_a_live_event_that_has_not_started_is_not_a_failure(tmp_path):
    runner = FakeRunner(
        tmp_path,
        returncode=1,
        stderr="ERROR: [youtube] AhbV6EgmQJE: This live event will begin in a few moments",
        write=False,
    )

    class NoPanel:
        def transcript_panel(self, url):
            pytest.fail("the transcript panel was read for a stream that has not started")

    with pytest.raises(C.LiveNotStarted) as raised:
        C.capture_captions("abc123XYZ_-", tmp_path, python="py", runner=runner, browser=NoPanel())
    assert str(raised.value) == C.LIVE_NOT_STARTED_REASON
    assert "live event that has not started yet" in str(raised.value)


def test_a_premiere_that_has_not_started_is_not_a_failure(tmp_path):
    runner = FakeRunner(tmp_path, returncode=1, stderr="ERROR: Premieres in 2 hours", write=False)
    with pytest.raises(C.LiveNotStarted):
        C.capture_captions("abc123XYZ_-", tmp_path, python="py", runner=runner)


def test_a_real_caption_failure_is_still_a_capture_error(tmp_path):
    runner = FakeRunner(
        tmp_path,
        returncode=1,
        stderr="ERROR: unable to download video data: HTTP Error 403",
        write=False,
    )
    with pytest.raises(C.CaptureError) as raised:
        C.capture_captions("abc123XYZ_-", tmp_path, python="py", runner=runner)
    assert not isinstance(raised.value, C.LiveNotStarted)


# ----- A video posted too recently for YouTube's captions to exist ----------------------------


class NoCaptionsRunner:
    """yt-dlp succeeds but writes no caption file; only the info file lands, as in a fresh post."""

    def __init__(self, work, info):
        self.work, self.info = work, info

    def __call__(self, argv, *, timeout_s, env, cwd=None):
        (self.work / "abc123XYZ_-.info.json").write_text(json.dumps(self.info), encoding="utf-8")
        return proc.ProcessResult(argv=tuple(argv), returncode=0, stdout=b"", stderr="")


class NoPanel:
    def transcript_panel(self, url):
        raise C.panel.PanelError("the page has no Show transcript button")


def test_a_two_day_old_video_with_no_captions_is_not_yet(tmp_path):
    runner = NoCaptionsRunner(tmp_path, {"id": "abc123XYZ_-", "upload_date": "20261123"})
    with pytest.raises(C.CaptionsNotYet, match="not posted this video's captions yet") as raised:
        C.capture_captions(
            "abc123XYZ_-",
            tmp_path,
            python="py",
            runner=runner,
            browser=NoPanel(),
            now=datetime(2026, 11, 25, 12, tzinfo=UTC),
        )
    assert "posted 2026-11-23" in str(raised.value)


PUBLIC_RECORDING = {
    "id": "abc123XYZ_-",
    "title": "City Council - November 23, 2026",
    "upload_date": "20261123",
    "availability": "public",
    "live_status": "post_live",
    "duration": 30,
}


@pytest.mark.parametrize(
    "updates",
    [
        {"live_status": "is_upcoming"},
        {"live_status": "is_live"},
        {"availability": "private"},
        {"id": "other_video"},
        {"automatic_captions": {"en-orig": [{"ext": "vtt"}]}},
    ],
)
def test_recovery_requires_the_completed_public_recording_and_no_caption_track(tmp_path, updates):
    runner = NoCaptionsRunner(tmp_path, {**PUBLIC_RECORDING, **updates})
    with pytest.raises(C.CaptionsNotYet):
        C.capture_captions(
            PUBLIC_RECORDING["id"],
            tmp_path,
            python="py",
            runner=runner,
            browser=NoPanel(),
            now=datetime(2026, 11, 25, tzinfo=UTC),
            allow_local_transcription=True,
        )


def test_meeting_recovery_uses_local_speech_under_the_original_youtube_identity(
    tmp_path, monkeypatch
):
    video_id = PUBLIC_RECORDING["id"]
    watch = f"https://www.youtube.com/watch?v={video_id}"
    original_capture = C.capture_captions
    roster = tmp_path / "roster.json"
    roster.write_text(
        json.dumps(
            {
                "city": "Test",
                "body": "Council",
                "members": [
                    {"name": "Jane Smith", "first": "Jane", "last": "Smith", "role": "Mayor"}
                ],
            }
        ),
        encoding="utf-8",
    )
    audio_calls = []
    speech_calls = []

    def capture(video, raw, **kwargs):
        runner = NoCaptionsRunner(raw, PUBLIC_RECORDING)
        return original_capture(video, raw, browser=NoPanel(), runner=runner, **kwargs)

    def fetch_audio(video, audio_dir, *, python, expected_seconds):
        audio_calls.append((video, audio_dir, expected_seconds))
        return audio_dir / f"{video}.wav"

    def speech(argv, timeout):
        speech_calls.append(argv)
        assert str(tmp_path / "audio" / f"{video_id}.wav") in argv
        out_dir = Path(argv[argv.index("--output-dir") + 1])
        transcript = out_dir / "meeting.json"
        transcript.write_text(
            json.dumps(
                {
                    "engine": "openai-whisper",
                    "metadata": {
                        "model": "small",
                        "model_sha256": "a" * 64,
                        "audio_sha256": "b" * 64,
                    },
                    "segments": [{"start": 1.0, "end": 2.5, "text": "Call to order."}],
                }
            ),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(argv, 0, stdout=str(transcript).encode(), stderr=b"")

    monkeypatch.setattr(pipeline, "capture_captions", capture)
    monkeypatch.setattr(pipeline.diarize_mod, "fetch_audio", fetch_audio)
    monkeypatch.setattr(direct, "_run", speech)
    for reused in (False, True):
        summary = pipeline.run(
            video_id,
            tmp_path,
            roster_path=roster,
            ytdlp_python="py",
            transcribe_youtube=True,
            complete=lambda prompt: ("[]", {}),
        )
        assert summary["caption_kind"] == "local_speech_to_text"
        source = json.loads((tmp_path / "transcript.json").read_text(encoding="utf-8"))["source"]
        assert source["platform"] == "youtube"
        assert source["video_id"] == video_id and source["video_url"] == watch
        assert source["caption_file"] == f"youtube-local/{video_id}/transcript/meeting.json"
        assert source["caption_download_reused"] is reused
        assert source["speech_engine"] == "openai-whisper" and source["model"] == "small"
        assert source["model_sha256"] == "a" * 64 and source["audio_sha256"] == "b" * 64
        assert video_link(load_recap(tmp_path / "recap.json"), "0:00:22") == f"{watch}&t=22s"
        assert not list((tmp_path / "raw").glob(f"{video_id}*.vtt"))
    assert audio_calls == [(video_id, tmp_path / "audio", 30)] * 2
    assert len(speech_calls) == 1


def test_a_ten_day_old_video_with_no_captions_is_a_plain_error(tmp_path):
    runner = NoCaptionsRunner(tmp_path, {"id": "abc123XYZ_-", "upload_date": "20261115"})
    with pytest.raises(C.CaptureError) as raised:
        C.capture_captions(
            "abc123XYZ_-",
            tmp_path,
            python="py",
            runner=runner,
            browser=NoPanel(),
            now=datetime(2026, 11, 25, 12, tzinfo=UTC),
        )
    assert not isinstance(raised.value, C.CaptionsNotYet)
    assert "no Show transcript button" in str(raised.value)


def test_the_release_time_wins_over_the_upload_date(tmp_path):
    """A stream released two days ago but uploaded ten days ago is still "not yet"."""
    runner = NoCaptionsRunner(
        tmp_path,
        {
            "id": "abc123XYZ_-",
            "upload_date": "20261115",
            "release_timestamp": int(datetime(2026, 11, 23, 8, tzinfo=UTC).timestamp()),
        },
    )
    with pytest.raises(C.CaptionsNotYet, match="posted 2026-11-23"):
        C.capture_captions(
            "abc123XYZ_-",
            tmp_path,
            python="py",
            runner=runner,
            browser=NoPanel(),
            now=datetime(2026, 11, 25, 12, tzinfo=UTC),
        )


def test_no_info_file_means_the_missing_captions_stay_a_plain_error(tmp_path):
    with pytest.raises(C.CaptureError) as raised:
        C.capture_captions(
            "abc123XYZ_-",
            tmp_path,
            python="py",
            runner=FakeRunner(tmp_path, write=False),
            browser=NoPanel(),
            now=datetime(2026, 11, 25, 12, tzinfo=UTC),
        )
    assert not isinstance(raised.value, C.CaptionsNotYet)


# ----- The meeting command's exit code -------------------------------------------------------


def test_the_meeting_command_exits_3_for_a_stream_that_has_not_started(tmp_path, monkeypatch):
    from civiccast_brief.meeting import cli

    def not_started(*a, **k):
        raise C.LiveNotStarted(C.LIVE_NOT_STARTED_REASON)

    monkeypatch.setattr(cli, "run", not_started)
    code = cli.main(["run", "abc123XYZ_-", "--out", str(tmp_path)])
    assert code == cli.LIVE_NOT_STARTED_EXIT == 3


def test_the_meeting_command_exits_4_when_the_captions_are_not_posted_yet(
    tmp_path, monkeypatch, capsys
):
    from civiccast_brief.meeting import cli

    def not_yet(*a, **k):
        raise C.CaptionsNotYet(f"{C.CAPTIONS_NOT_YET_REASON} (posted 2026-11-23)")

    monkeypatch.setattr(cli, "run", not_yet)
    code = cli.main(["run", "abc123XYZ_-", "--out", str(tmp_path)])
    assert code == cli.CAPTIONS_NOT_YET_EXIT == 4
    assert "not run: YouTube has not posted this video's captions yet" in capsys.readouterr().err


def test_the_meeting_command_still_exits_1_for_a_caption_failure(tmp_path, monkeypatch):
    from civiccast_brief.meeting import cli

    def failed(*a, **k):
        raise C.CaptureError("caption fetch failed for abc: yt-dlp failed")

    monkeypatch.setattr(cli, "run", failed)
    code = cli.main(["run", "abc123XYZ_-", "--out", str(tmp_path)])
    assert code == 1


def test_direct_meeting_cli_keeps_watch_page_separate_from_media(tmp_path, monkeypatch):
    from civiccast_brief.meeting import cli

    observed = {}

    def run(*args, **kwargs):
        observed.update(kwargs)
        return {"status": "ok"}

    monkeypatch.setattr(cli, "run", run)
    media = "https://cdn.example.test/exp=123/playlist.m3u8"
    watch = "https://vimeo.com/1251412192"
    caps = "https://cdn.example.test/1251412192.vtt"
    assert (
        cli.main(
            [
                "run",
                "vimeo-svvsd-1251412192",
                "--out",
                str(tmp_path),
                "--media-url",
                media,
                "--captions-url",
                caps,
                "--video-url",
                watch,
            ]
        )
        == 0
    )
    assert observed["media_url"] == media
    assert observed["direct_video_url"] == watch
    assert observed["captions_url"] == caps


def test_ytdlp_that_writes_no_caption_file_is_a_plain_error(tmp_path):
    runner = FakeRunner(tmp_path, write=False)
    with pytest.raises(C.CaptureError, match="wrote no caption file"):
        C.capture_captions("abc123XYZ_-", tmp_path, python="py", runner=runner)


def test_a_missing_ytdlp_runtime_says_to_set_it_up(tmp_path, monkeypatch):
    monkeypatch.setenv("CIVICCAST_RECORD_RUNTIME_ROOT", str(tmp_path / "no-runtime"))
    with pytest.raises(C.CaptureError, match="yt-dlp is not set up yet"):
        C.ytdlp()


def test_origin_reads_the_manual_subtitle_flag_from_the_info_file(tmp_path):
    (tmp_path / "abc.info.json").write_text(
        json.dumps({"subtitles": {}, "automatic_captions": {"en": []}}), encoding="utf-8"
    )
    assert C.caption_origin(tmp_path, "abc") == {"kind": "youtube_auto_captions"}
    (tmp_path / "abc.info.json").write_text(json.dumps({"subtitles": {"en": []}}), encoding="utf-8")
    assert C.caption_origin(tmp_path, "abc") == {"kind": "uploaded"}
    assert C.caption_origin(tmp_path, "missing")["kind"] == "unknown"


class PublisherTrackRunner(FakeRunner):
    """The first request writes YouTube's en-orig file and a sidecar that lists an uploaded "en"."""

    def __call__(self, argv, *, timeout_s, env, cwd=None):
        self.calls.append(list(argv))
        track = argv[argv.index("--sub-langs") + 1]
        (self.work / f"abc123XYZ_-.{track}.srv3").write_bytes(SRV3)
        info = {"id": "abc123XYZ_-", "title": "t", "subtitles": {"en": [{"ext": "srv3"}]}}
        (self.work / "abc123XYZ_-.info.json").write_text(json.dumps(info), encoding="utf-8")
        return proc.ProcessResult(argv=tuple(argv), returncode=0, stdout=b"", stderr="")


def test_a_publisher_track_is_fetched_by_a_second_request(tmp_path):
    """Spec 8.3: en-orig first; the town's own "en" track by a second request, and it is used."""
    work = tmp_path / "raw"
    work.mkdir()
    runner = PublisherTrackRunner(work)
    result = C.capture_captions("abc123XYZ_-", work, python="python-test.exe", runner=runner)
    first, second = runner.calls
    assert first[first.index("--sub-langs") + 1] == "en-orig"
    assert second[second.index("--sub-langs") + 1] == "en"
    assert "--write-auto-subs" not in second
    assert result.caption_file.name == "abc123XYZ_-.en.srv3"


def test_youtube_captions_only_make_one_request(tmp_path):
    work = tmp_path / "raw"
    work.mkdir()
    runner = FakeRunner(work)
    C.capture_captions("abc123XYZ_-", work, python="python-test.exe", runner=runner)
    assert len(runner.calls) == 1


class PathsRunner:
    """Writes the caption where yt-dlp does: a relative ``-o`` name is joined onto ``--paths``."""

    def __call__(self, argv, *, timeout_s, env, cwd=None):
        from pathlib import Path

        out = Path(argv[argv.index("-o") + 1])
        if not out.is_absolute():
            out = Path(argv[argv.index("--paths") + 1]) / out
        folder = out.parent
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "abc123XYZ_-.en-orig.srv3").write_bytes(SRV3)
        info = {"id": "abc123XYZ_-", "title": "City Council Regular Session"}
        (folder / "abc123XYZ_-.info.json").write_text(json.dumps(info), encoding="utf-8")
        return proc.ProcessResult(argv=tuple(argv), returncode=0, stdout=b"", stderr="")


def test_a_relative_work_folder_finds_the_captions_yt_dlp_wrote(tmp_path, monkeypatch):
    # The weekly run passes folders like runs/weekly/<meeting>/raw. yt-dlp put the files in
    # raw/runs/weekly/<meeting>/raw and the capture said there were no captions.
    from pathlib import Path

    monkeypatch.chdir(tmp_path)
    result = C.capture_captions(
        "abc123XYZ_-", Path("runs/m/raw"), python="py", runner=PathsRunner()
    )
    assert result.caption_file == tmp_path / "runs" / "m" / "raw" / "abc123XYZ_-.en-orig.srv3"
    assert result.segments == [{"start_ms": 0, "end_ms": 1000, "text": ">> hello"}]


# ----- The "Show transcript" panel (spec 8.4.2) -------------------------------------------------


class PanelBrowser:
    """The watch page's transcript panel, as Chrome reads it (Longmont P&Z, 21 Oct 2026)."""

    def __init__(self):
        self.asked = []

    def transcript_panel(self, url):
        self.asked.append(url)
        rows = [
            ["0:09", "pleasure of calling the meeting to order"],
            ["0:01", "Hello guys, good evening folks."],
            ["1:02:03", "  the public hearing\nis open  "],
            ["2:28:34", "And we are in adjournment."],
        ]
        return {"rows": rows, "length": 8926}


def test_when_ytdlp_gets_no_captions_the_transcript_panel_is_read(tmp_path):
    runner = FakeRunner(
        tmp_path, returncode=1, stderr="ERROR: Sign in to confirm you're not a bot", write=False
    )
    chrome = PanelBrowser()
    result = C.capture_captions("abc123XYZ_-", tmp_path, python="py", runner=runner, browser=chrome)
    assert chrome.asked == ["https://www.youtube.com/watch?v=abc123XYZ_-"]
    assert result.segments == [
        {"start_ms": 1000, "end_ms": 9000, "text": "Hello guys, good evening folks."},
        {"start_ms": 9000, "end_ms": 3723000, "text": "pleasure of calling the meeting to order"},
        {"start_ms": 3723000, "end_ms": 8914000, "text": "the public hearing is open"},
        {"start_ms": 8914000, "end_ms": 8926000, "text": "And we are in adjournment."},
    ]
    assert C.caption_origin(tmp_path, "abc123XYZ_-") == {"kind": "youtube_transcript_panel"}

    # The next run reads the kept panel file and asks neither yt-dlp nor Chrome.
    def no_call(*a, **k):
        pytest.fail("yt-dlp was called")

    again = C.capture_captions("abc123XYZ_-", tmp_path, runner=no_call, browser=None)
    assert again.caption_reused is True and again.segments == result.segments


def test_when_the_panel_fails_too_both_reasons_are_given(tmp_path):
    runner = FakeRunner(tmp_path, write=False)
    with pytest.raises(C.CaptureError) as raised:
        C.capture_captions("abc123XYZ_-", tmp_path, python="py", runner=runner)
    assert "wrote no caption file" in str(raised.value)
    assert "Show transcript panel: no Chrome in tests" in str(raised.value)


# ----- The weekly run transcribes an old video with no captions by itself -----------------------


class PlaywrightError(Exception):
    """Stands in for Playwright's own error; CI does not install Playwright."""


@pytest.fixture
def playwright(monkeypatch):
    sync_api = types.ModuleType("playwright.sync_api")
    sync_api.Error = PlaywrightError
    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", sync_api)


class WatchPage:
    """A watch page with no Show transcript button; ``status``, ``video`` and ``tracks`` are what
    the page's own player says of the video."""

    def __init__(self, status, video, tracks):
        self.player = {"status": status, "video": video, "tracks": tracks}

    def new_page(self):
        return self

    def goto(self, *_args, **_kwargs):
        return None

    def locator(self, _selector):
        return self

    @property
    def first(self):
        return self

    def wait_for(self, **_kwargs):
        raise PlaywrightError("Timeout 15000ms exceeded")

    def evaluate(self, _js):
        return self.player


def _chrome(status="OK", video="abc123XYZ_-", tracks=0):
    reader = chrome.Chrome()
    reader._page = WatchPage(status, video, tracks)
    return reader


def _auto(tmp_path, browser, *, day=30, info=PUBLIC_RECORDING, runner=None):
    return C.capture_captions(
        PUBLIC_RECORDING["id"],
        tmp_path,
        python="py",
        runner=runner or NoCaptionsRunner(tmp_path, info),
        browser=browser,
        now=datetime(2026, 11, day, tzinfo=UTC),
        transcribe_uncaptioned=True,
    )


def test_a_week_old_video_with_no_captions_anywhere_is_transcribed(tmp_path, playwright):
    with pytest.raises(C.RecordedVideoWithoutCaptions):
        _auto(tmp_path, _chrome())  # posted November 23, exactly 7 days before


def test_a_newer_video_with_no_captions_still_waits(tmp_path, playwright):
    with pytest.raises(C.CaptionsNotYet):
        _auto(tmp_path, _chrome(), day=29)


@pytest.mark.parametrize(
    "player",
    [
        {"status": "LOGIN_REQUIRED"},  # YouTube's bot check
        {"status": None, "video": None},  # a consent or error page
        {"video": "other_video"},
        {"tracks": 1},  # the page lists captions the button did not show
    ],
)
def test_a_page_that_does_not_show_an_uncaptioned_video_is_a_failure(tmp_path, playwright, player):
    with pytest.raises(C.CaptureError) as raised:
        _auto(tmp_path, _chrome(**player))
    assert type(raised.value) is C.CaptureError


@pytest.mark.parametrize(
    "stderr", ["ERROR: Sign in to confirm you're not a bot", "ERROR: HTTP Error 429"]
)
def test_a_bot_check_or_a_rate_limit_starts_no_transcription(tmp_path, playwright, stderr):
    (tmp_path / "abc123XYZ_-.info.json").write_text(json.dumps(PUBLIC_RECORDING), encoding="utf-8")
    runner = FakeRunner(tmp_path, returncode=1, stderr=stderr, write=False)
    with pytest.raises(C.CaptureError) as raised:
        _auto(tmp_path, _chrome(), runner=runner)
    assert type(raised.value) is C.CaptureError


def test_a_panel_that_could_not_be_opened_starts_no_transcription(tmp_path):
    class Broken:
        def transcript_panel(self, url):
            raise FetchError(f"{url}: the transcript panel did not open in Chrome")

    with pytest.raises(C.CaptureError) as raised:
        _auto(tmp_path, Broken())
    assert type(raised.value) is C.CaptureError


def test_a_video_with_no_posting_date_starts_no_transcription(tmp_path, playwright):
    undated = {k: v for k, v in PUBLIC_RECORDING.items() if k != "upload_date"}
    with pytest.raises(C.CaptureError) as raised:
        _auto(tmp_path, _chrome(), info=undated)
    assert type(raised.value) is C.CaptureError


def test_the_meeting_command_passes_the_weekly_runs_flag_on(tmp_path, monkeypatch):
    seen = {}

    def capture(video, raw, **kwargs):
        seen.update(kwargs)
        raise C.CaptureError("stop here")

    monkeypatch.setattr(pipeline, "capture_captions", capture)
    roster = tmp_path / "roster.json"
    roster.write_text(json.dumps({"city": "T", "body": "Council", "members": []}), "utf-8")
    argv = ["run", "--out", str(tmp_path / "o"), "--roster", str(roster)]
    assert meeting_main([*argv, "--transcribe-uncaptioned", "--", "abc123XYZ_-"]) == 1
    assert seen["transcribe_uncaptioned"] is True
    assert seen["allow_local_transcription"] is False
