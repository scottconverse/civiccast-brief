import json
import os
import subprocess
import sys
from datetime import date, datetime
from types import SimpleNamespace as NS

import httpx
import pytest

from civiccast_brief.citybuild import browser, platforms
from civiccast_brief.citybuild.fetch import FetchError
from civiccast_brief.sources import MeetingCorrection
from civiccast_brief.speech.windows_process import task_parent_pid
from civiccast_brief.weekly import __main__ as cli
from civiccast_brief.weekly.find import Listers


def _city(tmp_path):
    city = tmp_path / "city"
    city.mkdir()
    (city / "city.json").write_text(json.dumps({"slug": "longmont", "name": "Longmont"}))
    (city / "roster.json").write_text(json.dumps({"body": "City Council"}))
    (city / "sources.json").write_text(
        json.dumps(
            {
                "format": 1,
                "sources": [
                    {
                        "kind": "primegov",
                        "url": "https://longmont.primegov.com",
                        "bodies": ["City Council"],
                    }
                ],
            }
        )
    )
    return city


def _args(tmp_path, *extra):
    base = ["run", "--city", str(_city(tmp_path)), "--work", str(tmp_path / "w")]
    base += ["--db", str(tmp_path / "d.db"), "--first", "2026-11-04", "--last", "2026-11-10"]
    return cli.build_parser().parse_args([*base, *extra])


def test_the_window_is_read_and_a_meeting_that_cannot_run_is_listed(tmp_path, capsys):
    seen = []

    def primegov(url, first, last):
        seen.append((first.isoformat(), last.isoformat()))
        return [
            NS(
                title="City Council - CANCELLED",
                start=datetime(2026, 11, 10, 18),
                video_url=None,
                documents=[],
            )
        ]

    code = cli._run(_args(tmp_path), Listers(primegov=primegov))
    out = capsys.readouterr().out
    assert code == 0
    assert seen == [("2026-11-04", "2026-11-10")]
    assert "Longmont: 1 meeting(s) from 2026-11-04 to 2026-11-10" in out
    assert "2026-11-10 City Council - CANCELLED: not run: the meeting was cancelled" in out


def test_the_run_turns_on_the_claude_turns_for_its_children(tmp_path, monkeypatch):
    monkeypatch.setenv("CIVICCAST_CLAUDE_TURNS", "0")
    assert cli._run(_args(tmp_path), Listers(primegov=lambda *a: [])) == 0
    assert os.environ["CIVICCAST_CLAUDE_TURNS"] == "1"


def test_site_settings_must_be_given_together(tmp_path, capsys):
    code = cli._run(_args(tmp_path, "--episodes", str(tmp_path / "e")), Listers())
    assert code == 1
    assert "the site steps need all of" in capsys.readouterr().err


def test_a_city_without_sources_is_refused(tmp_path, capsys):
    args = _args(tmp_path)
    (args.city / "sources.json").unlink()
    assert cli._run(args, Listers()) == 1
    assert "has no sources.json" in capsys.readouterr().err


def test_the_portal_client_stays_open_while_the_week_runs(tmp_path, monkeypatch, capsys):
    # The documents step fetches packets during run_week, over the client the listers made.
    clients = []

    def listers(client):
        clients.append(client)
        return Listers(primegov=lambda url, first, last: [])

    open_during_run = []

    def run_week(settings, meetings, last, limit=None, **kwargs):
        open_during_run.append(not clients[0].is_closed)
        return NS(lines=[], failed=0)

    monkeypatch.setattr(cli, "real_listers", listers)
    monkeypatch.setattr(cli, "run_week", run_week)
    assert cli._run(_args(tmp_path)) == 0
    assert open_during_run == [True]
    assert clients[0].is_closed


def test_recovery_selects_only_the_exact_id_and_skips_the_roundup(tmp_path, monkeypatch):
    video = "xOGKDVKfI1Q"
    meetings = [NS(key="youtube:unrelated01", reason=""), NS(key=f"youtube:{video}", reason="")]
    monkeypatch.setattr(cli, "find_meetings", lambda *args: (meetings, []))
    seen = []

    def run_week(settings, selected, last, *, limit, **kwargs):
        seen.append((settings.transcribe_youtube, selected, limit))
        return NS(lines=[], failed=0)

    monkeypatch.setattr(cli, "run_week", run_week)
    assert cli._run(_args(tmp_path, "--transcribe-youtube", video), Listers()) == 0
    assert seen == [(video, meetings[1:], 1)]


def test_corrected_meeting_reads_the_public_agenda_from_its_exact_docket():
    day = date(2026, 11, 18)
    name = "Downtown Development Authority - 18 Nov 2026"
    correction = MeetingCorrection("8xLtDBxDrUs", day, name, "nederlandco", 1958)
    agenda = platforms.civicweb_document_url(correction.tenant, 133238, name, ".html")
    meetings_url = platforms.civicweb_meetings_url(correction.tenant, day)
    documents_url = platforms.civicweb_documents_url(correction.tenant, correction.meeting_id)
    requests = []

    def get(request):
        url = str(request.url)
        requests.append(url)
        if url == meetings_url:
            return httpx.Response(
                200,
                json=[{"Id": 1958, "Name": name, "Published": True, "MeetingDate": str(day)}],
            )
        if url == documents_url:
            return httpx.Response(
                200,
                json=[
                    {"Id": 133237, "DocumentType": 1, "IsPublic": False},
                    {"Id": 133238, "DocumentType": 1, "IsPublic": True},
                ],
            )
        assert url == agenda
        return httpx.Response(200, text="Public DDA agenda", headers={"Content-Type": "text/plain"})

    with httpx.Client(transport=httpx.MockTransport(get)) as client:
        listers = cli.real_listers(client)
        listers.city = "Nederland"
        assert listers.correction_documents is not None
        data, _ = listers.correction_documents(correction, "Downtown Development Authority")

    assert requests == [meetings_url, documents_url, agenda]
    [document] = data["documents"]
    assert document["url"] == agenda
    assert document["pages"] == [{"page": 1, "text": "Public DDA agenda"}]


def test_publish_needs_the_site_settings(tmp_path, capsys):
    args = cli.build_parser().parse_args(
        ["publish", "--city", str(_city(tmp_path)), "--work", str(tmp_path / "w"),
         "--db", str(tmp_path / "d.db")]
    )  # fmt: skip
    assert cli._publish(args) == 1
    assert "publish needs the site settings" in capsys.readouterr().err


def test_the_pc_worker_folder_is_passed_on_and_refused_with_diarize(tmp_path, capsys, monkeypatch):
    seen = []
    report = NS(lines=[], failed=0)
    monkeypatch.setattr(cli, "run_week", lambda s, *a, **k: seen.append(s) or report)
    args = _args(tmp_path, "--worker", str(tmp_path / "pc"), "--diarize")
    assert cli._run(args, Listers(primegov=lambda *a: [])) == 1
    assert "--diarize needs the meeting's audio" in capsys.readouterr().err
    assert seen == []
    (tmp_path / "2").mkdir()
    again = _args(tmp_path / "2", "--worker", str(tmp_path / "pc"))
    cli._run(again, Listers(primegov=lambda *a: []))
    assert seen and seen[0].worker == tmp_path / "pc"


def _budget_passed(tmp_path, monkeypatch, *extra):
    seen = []
    report = NS(lines=[], failed=0)
    monkeypatch.setattr(cli, "run_week", lambda s, *a, **k: seen.append(k) or report)
    code = cli._run(_args(tmp_path, *extra), Listers(primegov=lambda *a: []))
    assert code == 0
    return seen[0]["time_budget_s"]


def test_the_time_budget_defaults_to_six_hours(tmp_path, monkeypatch):
    assert _budget_passed(tmp_path, monkeypatch) == 21600


def test_zero_hours_means_no_budget(tmp_path, monkeypatch):
    assert _budget_passed(tmp_path, monkeypatch, "--time-budget-hours", "0") is None


def test_the_time_budget_is_given_in_seconds(tmp_path, monkeypatch):
    assert _budget_passed(tmp_path, monkeypatch, "--time-budget-hours", "2.5") == 9000


def test_a_negative_time_budget_is_refused(tmp_path):
    with pytest.raises(SystemExit):
        _args(tmp_path, "--time-budget-hours", "-1")


def test_the_task_parent_pid_is_a_process():
    pid = task_parent_pid()
    assert isinstance(pid, int) and pid > 0


@pytest.mark.skipif(sys.platform != "win32", reason="the launcher's process table is Windows")
def test_the_task_parent_pid_is_the_process_that_started_python():
    code = (
        "from civiccast_brief.speech.windows_process import task_parent_pid; "
        "print(task_parent_pid())"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": "src"},
        check=True,
    )
    assert int(done.stdout.strip()) == os.getpid()


def test_a_partial_source_problem_is_a_line_and_the_run_still_succeeds(
    tmp_path, monkeypatch, capsys
):
    from datetime import date

    from civiccast_brief.weekly import __main__ as cli
    from civiccast_brief.weekly.find import Listers
    from civiccast_brief.weekly.run import Report, Settings

    listers = Listers(partial=["civicplus:x: /Archive.aspx answered HTTP 403"])
    monkeypatch.setattr(cli, "find_meetings", lambda *_, **__: ([], []))
    monkeypatch.setattr(cli, "run_week", lambda *_, **__: Report())
    settings = Settings(city=tmp_path, work=tmp_path, db=tmp_path / "desk.db")
    day = date(2026, 11, 10)
    assert cli._week("Erie", [], day, day, listers, settings) == 0
    err = capsys.readouterr().err
    assert "partial source problem: civicplus:x: /Archive.aspx answered HTTP 403" in err


def test_roundups_and_podcasts_are_made_only_when_the_run_asks_for_them(
    tmp_path, monkeypatch, capsys
):
    seen = []

    def fake_run(settings, *_args, **_kwargs):
        seen.append((settings.roundups, settings.audio))
        return NS(lines=[], failed=0)

    monkeypatch.setattr(cli, "run_week", fake_run)
    listers = Listers(primegov=lambda *_: [])
    args = _args(tmp_path)
    assert cli._run(args, listers) == 0
    with_flag = ["run", "--city", str(args.city), "--work", str(args.work), "--db", str(args.db)]
    for flags in (["--audio"], ["--audio", "--roundups"]):
        assert cli._run(cli.build_parser().parse_args([*with_flag, *flags]), listers) == 0
    assert seen == [(False, False), (False, True), (True, True)]
    # A roundup's page is its episode's page.
    assert cli._run(cli.build_parser().parse_args([*with_flag, "--roundups"]), listers) == 1
    assert "error: --roundups needs --audio" in capsys.readouterr().err
    assert len(seen) == 3


# ---- A site that blocks the reader is a warning first (Louisville's Laserfiche, Dec 2026).

BLOCKED = f"https://longmont.primegov.com: {browser.BLOCKED}"
SOURCE = "primegov:longmont.primegov.com"


def _weeks(tmp_path, monkeypatch, capsys):
    """Runs the week of a given day with a source that answers, or fails as told."""
    args = _args(tmp_path)

    def run(day, error=""):
        def primegov(*_args):
            if error:
                raise FetchError(error)
            return []

        monkeypatch.setattr(cli, "_today", lambda: date.fromisoformat(day))
        code = cli._run(args, Listers(primegov=primegov))
        return code, capsys.readouterr().err

    return run, args.work / "weekly-state.json"


def test_a_blocked_source_fails_the_run_only_in_its_third_week_in_a_row(
    tmp_path, monkeypatch, capsys
):
    run, state = _weeks(tmp_path, monkeypatch, capsys)

    code, err = run("2026-12-18", BLOCKED)
    assert code == 0
    assert f"partial source problem: {SOURCE}: {BLOCKED} (blocked 1 week in a row" in err
    # Another run in the same week is the same week.
    assert run("2026-12-20", BLOCKED)[0] == 0
    code, err = run("2026-12-21", BLOCKED)
    assert code == 0
    assert "(blocked 2 weeks in a row; the run fails from week 3)" in err
    # A new year's days belong to the week they are in.
    for day in ("2026-12-28", "2027-01-02"):
        code, err = run(day, BLOCKED)
        assert code == 1
        assert f"source problem: {SOURCE}: {BLOCKED}" in err.splitlines()
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert saved["blocked_sources"] == {SOURCE: {"weeks": 3, "week": "2026-W53"}}


def test_a_source_that_answers_starts_its_count_again(tmp_path, monkeypatch, capsys):
    run, state = _weeks(tmp_path, monkeypatch, capsys)
    run("2026-12-07", BLOCKED)
    run("2026-12-14", BLOCKED)
    assert run("2026-12-21")[0] == 0
    assert json.loads(state.read_text(encoding="utf-8"))["blocked_sources"] == {}
    code, err = run("2026-12-28", BLOCKED)
    assert code == 0
    assert "blocked 1 week in a row" in err


def test_another_source_problem_fails_at_once_and_a_state_without_the_count_loads(
    tmp_path, monkeypatch, capsys
):
    run, state = _weeks(tmp_path, monkeypatch, capsys)
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({"format": 1, "meetings": {}, "roundups": {}}), encoding="utf-8")
    code, err = run("2026-12-21", "https://longmont.primegov.com answered HTTP 500")
    assert code == 1
    assert f"source problem: {SOURCE}: https://longmont.primegov.com answered HTTP 500" in err
    assert run("2026-12-21", BLOCKED)[0] == 0


def test_a_skipped_week_starts_the_count_again(tmp_path, monkeypatch, capsys):
    run, _ = _weeks(tmp_path, monkeypatch, capsys)
    assert run("2026-12-07", BLOCKED)[0] == 0
    assert run("2026-12-14", BLOCKED)[0] == 0
    code, err = run("2026-12-28", BLOCKED)
    assert code == 0
    assert "blocked 1 week in a row" in err


def test_weeks_in_a_row_go_on_over_the_turn_of_the_year(tmp_path, monkeypatch, capsys):
    run, state = _weeks(tmp_path, monkeypatch, capsys)
    assert [run(day, BLOCKED)[0] for day in ("2026-12-21", "2026-12-28", "2027-01-04")] == [0, 0, 1]
    saved = json.loads(state.read_text(encoding="utf-8"))["blocked_sources"]
    assert saved == {SOURCE: {"weeks": 3, "week": "2027-W01"}}


@pytest.mark.parametrize(
    "damaged",
    [
        ["x"],
        "x",
        3,
        {SOURCE: ["x"]},
        {SOURCE: "x"},
        {SOURCE: 3},
        {SOURCE: {}},
        {SOURCE: {"weeks": 2}},
        {SOURCE: {"week": "2026-W51"}},
        {SOURCE: {"weeks": "2", "week": "2026-W51"}},
        {SOURCE: {"weeks": 2, "week": 51}},
    ],
)
def test_a_damaged_count_is_no_count(tmp_path, monkeypatch, capsys, damaged):
    run, state = _weeks(tmp_path, monkeypatch, capsys)
    state.parent.mkdir(parents=True)
    data = {"format": 1, "meetings": {}, "roundups": {}, "blocked_sources": damaged}
    state.write_text(json.dumps(data), encoding="utf-8")
    code, err = run("2026-12-21", BLOCKED)
    assert code == 0
    assert "blocked 1 week in a row" in err
