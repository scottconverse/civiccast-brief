"""Parse the weekly and publish logs the production jobs already write."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from civiccast_brief.status.log_parser import parse_log_file, parse_log_lines
from civiccast_brief.status.summary import summarize_models


def test_real_weekly_log_lines_are_parsed() -> None:
    summary = parse_log_lines(
        [
            "2026-12-16T07:05:40 weekly run exit code 1",
            "2026-12-16T07:06:03 deploy exit code 0",
            "2026-12-16T07:05:40 roundup: failed: roundup article stage failed",
            "2026-12-16T07:05:41 CHECK RESULT: FAIL",
            "2026-12-16T07:05:42 14 exported, 9 skipped",
            "2026-12-16T07:05:43 minutes: not published yet (the clerk's portal lists none)",
        ]
    )

    assert summary.weekly_exit_code == 1
    assert summary.deploy_exit_code == 0
    assert summary.run_exit_code == 1
    assert summary.failed is True
    assert summary.roundup_status == "failed"
    assert summary.roundup_detail == "roundup article stage failed"
    assert summary.check_result == "FAIL"
    assert summary.exported == 14
    assert summary.skipped == 9
    assert summary.minutes_pending is True
    assert summary.started_at == datetime(2026, 12, 16, 7, 5, 40).astimezone()
    assert summary.finished_at == datetime(2026, 12, 16, 7, 6, 3).astimezone()
    assert [(event.kind, event.ok) for event in summary.events] == [
        ("run", False),
        ("deploy", True),
    ]


def test_roundup_done_and_deployment_url_are_read() -> None:
    summary = parse_log_lines(
        [
            "2026-12-16T07:05:40 roundup: done (3 meetings)",
            "2026-12-16T07:05:45 roundup: not made (1 meeting(s) done this week; it needs 2)",
            (
                "2026-12-16T07:06:03 Deployment complete! Take a peek over at "
                "https://abc.civiccast-brief-superior.pages.dev."
            ),
        ]
    )

    assert summary.roundup_status == "not_made"
    assert summary.roundup_meetings is None
    assert summary.deploy_url == "https://abc.civiccast-brief-superior.pages.dev"
    assert summary.finished_at == datetime(2026, 12, 16, 7, 6, 3).astimezone()


def test_roundup_done_sets_the_meeting_count() -> None:
    summary = parse_log_lines(["2026-12-16T07:05:40 roundup: done (3 meetings)"])
    assert summary.roundup_status == "done"
    assert summary.roundup_meetings == 3
    assert summary.roundup_detail == "roundup: done (3 meetings)"


def test_receipt_lines_become_provider_model_calls() -> None:
    summary = parse_log_lines(
        [
            (
                "2026-12-16T07:05:40 [receipt] task=roundup body='City Council' "
                "provider=ollama model=deepseek-v4.1-flash:1017-cloud secs=39.8 "
                "in=33899 out=16281 done_reason=stop"
            ),
            (
                "2026-12-16T07:05:41 model: ModelReceipt(provider='ollama', "
                "model='deepseek-v4.1-flash:1214-cloud', seconds=5.5, task='roundup', "
                "body='City Council', detail='in=10883 out=1110 effort=low')"
            ),
            (
                "2026-12-16T07:05:42 skill run 1 ok (5s, skill article, "
                "model deepseek-v4.1-flash:1214-cloud "
                "fallback_from=claude:claude-sonnet-4-5 reason=usage_limit)"
            ),
        ]
    )

    assert len(summary.model_calls) == 3
    first, second, fallback = summary.model_calls
    assert (first.provider, first.model, first.task) == (
        "ollama",
        "deepseek-v4.1-flash:1017-cloud",
        "roundup",
    )
    assert (first.seconds, first.tokens_in, first.tokens_out, first.fallback) == (
        39.8,
        33899,
        16281,
        False,
    )
    assert (second.provider, second.model, second.task) == (
        "ollama",
        "deepseek-v4.1-flash:1214-cloud",
        "roundup",
    )
    assert (second.seconds, second.tokens_in, second.tokens_out) == (5.5, 10883, 1110)
    assert (fallback.provider, fallback.model, fallback.task) == (
        "ollama",
        "deepseek-v4.1-flash:1214-cloud",
        "article",
    )
    assert fallback.seconds == 5.0
    assert fallback.tokens_in == 0 and fallback.tokens_out == 0
    assert fallback.fallback is True


def test_a_signed_out_fallback_is_read_like_any_other() -> None:
    summary = parse_log_lines(
        [
            (
                "2026-12-23T07:05:40 model: claude is signed out (run `claude auth login` to "
                "fix it); this step falls back to DeepSeek (deepseek-v4.1-flash:1214-cloud) "
                "reason=signed_out"
            ),
            (
                "2026-12-23T07:05:41 [receipt] task=recap body='City Council' provider=ollama "
                "model=deepseek-v4.1-flash:1214-cloud secs=12.0 "
                "fallback_from=claude:claude-opus-5-6 reason=signed_out"
            ),
            (
                "2026-12-23T07:05:42 skill run 1 ok (5s, skill article, "
                "model deepseek-v4.1-flash:1214-cloud "
                "fallback_from=claude:claude-opus-5-6 reason=signed_out)"
            ),
        ]
    )

    assert [(c.provider, c.model, c.task, c.fallback) for c in summary.model_calls] == [
        ("ollama", "deepseek-v4.1-flash:1214-cloud", "recap", True),
        ("ollama", "deepseek-v4.1-flash:1214-cloud", "article", True),
    ]


def test_powershell_utf8_bom_and_crlf_log_file(tmp_path: Path) -> None:
    path = tmp_path / "2026-12-16_0705.log"
    path.write_bytes(
        b"\xef\xbb\xbf2026-12-16T07:05:40 weekly run exit code 0\r\n"
        b"2026-12-16T07:05:41 roundup: failed: script repair failed\r\n"
    )

    summary = parse_log_file(path)

    assert summary.weekly_exit_code == 0
    assert summary.roundup_status == "failed"
    assert summary.roundup_detail == "script repair failed"
    assert summary.started_at is not None and summary.started_at.hour == 7


def test_check_blocks_accept_script_and_article_issues_after_the_result() -> None:
    script = parse_log_lines(
        [
            "CHECK RESULT: FAIL",
            "Script: 20 lines (18 speech, 2 chapter), 240 spoken words",
            "Deterministic: 1 error(s), 0 warning(s)",
            "",
            (
                "  line 19 [S2: Earlier claim] ERROR name: "
                "name 'Termination' is not in the cited claim(s)"
            ),
            "roundup: failed: script repair failed",
        ]
    )

    assert script.check_result == "FAIL"
    assert script.check_failures == ["name 'Termination' is not in the cited claim(s)"]
    assert script.check_evidence == (
        "line 19 [S2: Earlier claim] ERROR name: name 'Termination' is not in the cited claim(s)"
    )

    article = parse_log_lines(
        [
            "CHECK RESULT: FAIL",
            ("Article: 2 sections, 10 paragraphs, 400 words, 10 claims cited, 0 votes, 0 quotes"),
            "  headline name: name 'Speaker' is not in the cited claims",
            (
                "  lead news_lead: the headline, dek or first paragraph must state "
                "the meeting's biggest news (claim m1: earlier)"
            ),
            "exported: runs\\weekly\\exported\\item",
            "roundup: failed: roundup article stage failed",
        ]
    )

    assert article.check_failures == [
        "name 'Speaker' is not in the cited claims",
        (
            "the headline, dek or first paragraph must state the meeting's biggest news "
            "(claim m1: earlier)"
        ),
    ]
    assert article.check_evidence == "headline name: name 'Speaker' is not in the cited claims"


def test_a_later_pass_clears_an_earlier_failed_check_block() -> None:
    summary = parse_log_lines(
        [
            "CHECK RESULT: FAIL",
            "  headline name: name 'Still' is not in the cited claims",
            "CHECK RESULT: PASS",
            "roundup: failed: roundup article stage failed",
        ]
    )

    assert summary.check_failures == []
    assert summary.check_evidence == ""


def test_roundups_that_are_off_are_read_and_are_no_failure() -> None:
    summary = parse_log_lines(
        ["2026-12-26T07:05:40 roundup: off", "2026-12-26T07:05:46 weekly run exit code 0"]
    )
    assert summary.roundup_status == "off"
    assert not summary.failed


def test_commandcode_receipts_and_skill_lines_are_read_as_deepseek() -> None:
    summary = parse_log_lines(
        [
            (
                "2026-12-27T07:05:41 [receipt] task=recap body='Library Board' "
                "provider=commandcode model=deepseek/deepseek-v4.1-flash secs=8.0 "
                "in=10 out=5 fallback_from=ollama:deepseek-v4.1-flash:1214-cloud "
                "reason=usage_limit"
            ),
            (
                "2026-12-27T07:05:42 skill run 1 ok (5s, skill article, "
                "provider=commandcode model deepseek/deepseek-v4.1-flash "
                "fallback_from=ollama:deepseek-v4.1-flash:1214-cloud reason=usage_limit)"
            ),
        ]
    )

    assert [(c.provider, c.model, c.task, c.fallback) for c in summary.model_calls] == [
        ("commandcode", "deepseek/deepseek-v4.1-flash", "recap", True),
        ("commandcode", "deepseek/deepseek-v4.1-flash", "article", True),
    ]
    share = summarize_models(summary.model_calls, now=datetime(2026, 12, 27, 9, 0).astimezone())[
        "share"
    ]
    assert (share["claude"], share["deepseek"], share["fallback"]) == (0, 2, 2)


def test_a_skill_run_with_provider_ollama_and_no_fallback_is_counted() -> None:
    summary = parse_log_lines(
        [
            (
                "2026-12-27T07:05:40 skill run 1 ok (5s, skill article, "
                "provider=ollama model deepseek-v4.1-flash:1214-cloud)"
            )
        ]
    )

    assert [(c.provider, c.model, c.task, c.fallback) for c in summary.model_calls] == [
        ("ollama", "deepseek-v4.1-flash:1214-cloud", "article", False)
    ]


def test_only_calls_with_fallback_set_count_as_fallback() -> None:
    summary = parse_log_lines(
        [
            (
                "2026-12-27T07:05:40 [receipt] task=recap body='Library Board' "
                "provider=commandcode model=deepseek/deepseek-v4.1-flash secs=8.0 in=10 out=5"
            ),
            (
                "2026-12-27T07:05:41 [receipt] task=recap body='Library Board' "
                "provider=commandcode model=deepseek/deepseek-v4.1-flash secs=8.0 in=10 out=5 "
                "fallback_from=ollama:deepseek-v4.1-flash:1214-cloud reason=usage_limit"
            ),
            (
                "2026-12-27T07:05:42 skill run 1 ok (5s, skill article, "
                "provider=ollama model deepseek-v4.1-flash:1214-cloud)"
            ),
        ]
    )

    assert [c.fallback for c in summary.model_calls] == [False, True, False]
    result = summarize_models(summary.model_calls, now=datetime(2026, 12, 27, 9, 0).astimezone())
    assert result["share"]["fallback"] == 1
    assert result["share"]["deepseek"] == 3
    rows = {row["provider"]: row for row in result["periods"]["today"]["models"]}
    assert rows["commandcode"]["fallback_calls"] == 1
    assert rows["ollama"]["fallback_calls"] == 0


def test_opencode_receipts_and_skill_lines_are_read_as_deepseek() -> None:
    summary = parse_log_lines(
        [
            (
                "2026-12-27T07:05:41 [receipt] task=recap body='Library Board' "
                "provider=opencode model=deepseek-v4.1-flash secs=8.0 "
                "in=10 out=5 fallback_from=commandcode:deepseek/deepseek-v4.1-flash "
                "reason=usage_limit"
            ),
            (
                "2026-12-27T07:05:42 skill run 1 ok (5s, skill article, "
                "provider=opencode model deepseek-v4.1-flash "
                "fallback_from=commandcode:deepseek/deepseek-v4.1-flash reason=usage_limit)"
            ),
        ]
    )

    assert [(c.provider, c.model, c.task, c.fallback) for c in summary.model_calls] == [
        ("opencode", "deepseek-v4.1-flash", "recap", True),
        ("opencode", "deepseek-v4.1-flash", "article", True),
    ]
    share = summarize_models(summary.model_calls, now=datetime(2026, 12, 27, 9, 0).astimezone())[
        "share"
    ]
    assert (share["claude"], share["deepseek"], share["fallback"]) == (0, 2, 2)
