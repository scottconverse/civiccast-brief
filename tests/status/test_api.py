"""The FastAPI shell and its failure isolation."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import httpx
from fastapi.testclient import TestClient

from civiccast_brief.status.app import create_app
from civiccast_brief.status.audience import not_connected
from civiccast_brief.status.collector import StatusCollector, StatusConfig
from civiccast_brief.status.tasks import TASK_NAMES, parse_task_info


class StaticMachine:
    def collect(self, *, now: datetime | None = None) -> dict[str, Any]:
        moment = (now or datetime.now().astimezone()).astimezone()
        return {
            "available": True,
            "sampled_at": moment.isoformat(),
            "cpu": {"percent": 12.3},
            "ram": {"percent": 44.0, "used_gb": 7.0, "total_gb": 16.0},
            "gpu": {"available": False, "error": "test GPU"},
            "disk": {
                "c": {"available": True, "free_percent": 50.0, "free_gb": 100.0},
                "f": {"available": False},
            },
            "sparklines": {"cpu": [{"t": moment.isoformat(), "v": 12.3}]},
        }


class BrokenCollector:
    def refresh(self) -> None:
        return None

    def snapshot(self) -> dict[str, Any]:
        raise RuntimeError("snapshot failed")

    def start(self) -> None:
        return None

    def stop(self) -> None:
        return None


class NotStartedCollector:
    """Expose a collector snapshot without running its first refresh."""

    def __init__(self, collector: StatusCollector) -> None:
        self._collector = collector

    def refresh(self) -> dict[str, Any]:
        return self._collector.snapshot()

    def snapshot(self) -> dict[str, Any]:
        return self._collector.snapshot()

    def start(self) -> None:
        return None

    def stop(self) -> None:
        return None


def _get(client: Any, path: str) -> httpx.Response:
    return cast(httpx.Response, client.get(path))


def _base_config(tmp_path: Path) -> StatusConfig:
    return StatusConfig(
        scratch=tmp_path / "scratch",
        backups=tmp_path / "backups",
        history_path=tmp_path / "history.db",
        machine_name="fixture-box",
    )


def _collector(tmp_path: Path, *, task_data: dict[str, Any] | None = None) -> StatusCollector:
    config = _base_config(tmp_path)

    def read_tasks() -> dict[str, Any]:
        if task_data is not None:
            return task_data
        raise RuntimeError("Task Scheduler unavailable")

    def read_backups() -> dict[str, Any]:
        return {
            "available": True,
            "path": str(config.backups),
            "last_result": {
                "status": "OK",
                "at": "2026-12-20T23:01:00-07:00",
                "total_mb": 1.0,
                "reason": "",
                "raw": "OK 2026-12-20 23:01",
            },
            "age_hours": 1.0,
            "days_kept": 1,
            "retention_days": 30,
            "folders": [],
            "total_bytes": 1024,
            "total_gb": 0.0,
            "error": "",
        }

    return StatusCollector(
        config,
        site_probe=lambda url: {
            "available": True,
            "ok": True,
            "status_code": 200,
            "ms": 12.0,
            "url": url,
        },
        desk_probe=lambda url: {"ok": True, "status_code": 200, "ms": 1.0, "url": url},
        task_reader=read_tasks,
        backup_reader=read_backups,
        audience_reader=lambda sites: not_connected(),
        machine_collector=StaticMachine(),
        clock=lambda: datetime(2026, 12, 21, 12, 0, tzinfo=UTC),
    )


def test_api_before_first_refresh_is_not_ready_and_does_not_claim_no_problems(
    tmp_path: Path,
) -> None:
    config = _base_config(tmp_path)
    collector = _collector(tmp_path)
    direct = collector.snapshot()

    assert direct["ready"] is False
    assert direct["problems_available"] is False
    assert direct["problems"] == []
    assert direct["overall"] == {"level": "amber", "reason": "Collecting status data"}
    assert direct["next_run"] is None
    assert direct["next_run_note"] is None
    assert len(cast(list[dict[str, Any]], direct["cities"])) == 8
    assert all(city["next_run"] is None for city in cast(list[dict[str, Any]], direct["cities"]))

    app = create_app(
        config,
        start_collector=True,
        collector=NotStartedCollector(collector),
    )
    with TestClient(app, base_url="http://127.0.0.1:8770") as raw_client:
        response = _get(raw_client, "/api/status")

    assert response.status_code == 200
    data: dict[str, Any] = response.json()
    assert data["ready"] is False
    assert data["problems_available"] is False
    assert data["problems"] == []
    assert data["overall"] == {"level": "amber", "reason": "Collecting status data"}


def test_collector_disabled_tasks_have_no_next_run_and_note(tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    stale_next = (now + timedelta(days=1)).isoformat()
    raw_tasks = [
        {
            "name": name,
            "installed": True,
            "state": "Disabled",
            "last_result": 0,
            "next_run": stale_next,
        }
        for name in TASK_NAMES
    ]
    collector = _collector(tmp_path, task_data=parse_task_info(raw_tasks))

    data = collector.refresh(now=now)

    assert data["ready"] is True
    assert data["next_run"] is None
    assert data["next_run_note"] == "No enabled weekly runs"
    assert all(city["next_run"] is None for city in cast(list[dict[str, Any]], data["cities"]))
    timeline = cast(dict[str, Any], data["timeline"])
    assert timeline["future"] == []
    task_items = cast(list[dict[str, Any]], data["health"]["tasks"]["items"])
    assert len(task_items) == len(TASK_NAMES)
    assert all(item["state"] == "Disabled" and item["next_run"] is None for item in task_items)


def test_api_returns_200_when_a_collector_raises(tmp_path: Path) -> None:
    config = _base_config(tmp_path)
    app = create_app(config, start_collector=False, collector=_collector(tmp_path))

    with TestClient(app, base_url="http://127.0.0.1:8770") as raw_client:
        response = _get(raw_client, "/api/status")

    assert response.status_code == 200
    data: dict[str, Any] = response.json()
    assert data["ready"] is True
    assert data["health"]["tasks"]["available"] is False
    assert "RuntimeError" in data["health"]["tasks"]["message"]
    assert data["machine"]["available"] is True
    assert data["machine"]["cpu"]["percent"] == 12.3
    assert data["audience"]["state"] == "not_connected"
    assert data["problems_available"] is True
    problems = cast(list[dict[str, Any]], data["problems"])
    assert any(problem["message"] == "Scheduled task status unavailable" for problem in problems)
    assert len(cast(list[object], data["cities"])) == 8
    assert data["overall"]["level"] == "amber"


def test_api_returns_200_when_the_snapshot_itself_fails(tmp_path: Path) -> None:
    config = _base_config(tmp_path)
    app = create_app(config, start_collector=False, collector=BrokenCollector())

    with TestClient(app, base_url="http://127.0.0.1:8770") as raw_client:
        response = _get(raw_client, "/api/status")

    assert response.status_code == 200
    data: dict[str, Any] = response.json()
    assert data["overall"] == {"level": "amber", "reason": "Status API unavailable"}
    assert data["problems_available"] is False
    assert data["audience"]["state"] == "unavailable"
    assert data["error"] == "snapshot unavailable"


def test_page_static_assets_and_security_headers_are_local_and_complete(tmp_path: Path) -> None:
    config = _base_config(tmp_path)
    app = create_app(config, start_collector=False, collector=_collector(tmp_path))

    with TestClient(app, base_url="http://127.0.0.1:8770") as raw_client:
        page = _get(raw_client, "/")
        css = _get(raw_client, "/static/status.css")
        js = _get(raw_client, "/static/status.js")
        api = _get(raw_client, "/api/status")
        favicon = _get(raw_client, "/favicon.ico")

    assert page.status_code == 200
    assert favicon.status_code == 204
    for needle in ("Mission control", "Problems", "Cities", "Audience", "Backups"):
        assert needle in page.text
    assert "https://" not in page.text and "http://" not in page.text
    assert '<script src="/static/status.js" defer></script>' in page.text
    assert '<link rel="stylesheet" href="/static/status.css">' in page.text

    for response in (page, css, js, api):
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        policy = response.headers["content-security-policy"]
        assert "default-src 'none'" in policy
        assert "style-src 'self'" in policy
        assert "script-src 'self'" in policy
        assert "connect-src 'self'" in policy
        assert "frame-ancestors 'none'" in policy

    assert "POLL_MS = 30000" in js.text
    assert 'fetch("/api/status"' in js.text
    assert "innerHTML" not in js.text
    assert "Not connected - needs a read-only Cloudflare key (see docs)" in js.text

    render_problems = js.text[
        js.text.index("function renderProblems") : js.text.index("function cityRoundupStatus")
    ]
    assert render_problems.index("data.ready === false") < render_problems.index(
        "data.problems_available === false"
    )
    assert render_problems.index("data.problems_available === false") < render_problems.index(
        '"No problems"'
    )
    assert "Waiting for the first check…" in render_problems

    render_cities = js.text[
        js.text.index("function renderCities") : js.text.index("function eventColor")
    ]
    assert render_cities.index("if (data.ready === false)") < render_cities.index(
        '"folder missing"'
    )
    assert "Collecting…" in render_cities
    assert "city.folder_exists === false" in render_cities
    assert 'task.state === "Disabled"' in render_cities
    assert '"Task disabled"' in render_cities

    render_clock = js.text[
        js.text.index("function updateLiveClock") : js.text.index("function renderOverall")
    ]
    assert 'snapshot.next_run_note === "No enabled weekly runs"' in render_clock
    assert '"No scheduled run found"' in render_clock


def test_serve_sets_no_console_logging_config(monkeypatch: Any, tmp_path: Path) -> None:
    """Under pythonw.exe sys.stdout is None; uvicorn's default log config would crash."""
    import uvicorn

    from civiccast_brief.status.app import serve

    seen: dict[str, Any] = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: seen.update(kwargs))
    serve(StatusConfig(scratch=tmp_path, backups=tmp_path), host="127.0.0.1", port=8770)
    assert "log_config" in seen and seen["log_config"] is None


TASKS_OFF = [{"name": name, "installed": True, "state": "Disabled"} for name in TASK_NAMES]


def _panel_collector(tmp_path: Path, **readers: Any) -> StatusCollector:
    (tmp_path / "scratch").mkdir(exist_ok=True)
    collector = _collector(tmp_path, task_data=parse_task_info(TASKS_OFF))
    collector.panel_wait_seconds = 0.05
    for name, reader in readers.items():
        setattr(collector, name, reader)
    return collector


def test_a_slow_panel_does_not_hold_up_the_others_and_is_never_green(tmp_path: Path) -> None:
    release = threading.Event()
    reads: list[int] = []

    def slow_backups() -> dict[str, Any]:
        reads.append(1)
        assert release.wait(20)
        return {"available": True, "last_result": {"status": "OK"}, "age_hours": 1.0}

    collector = _panel_collector(tmp_path, _backup_reader=slow_backups)
    collector.panel_wait_seconds = 0.5
    first = collector.refresh()
    collector.refresh()

    assert first["ready"] is True and len(first["cities"]) == 8
    assert first["machine"]["cpu"]["percent"] == 12.3
    assert first["backups"]["available"] is False
    assert first["backups"]["error"] == "Still being read"
    messages = [problem["message"] for problem in first["problems"]]
    assert "Still being read: backups" in messages
    assert "Backup unavailable" not in messages
    assert first["overall"]["level"] != "green"
    assert reads == [1], "a read that is still going is not started again"

    release.set()
    collector.panel_wait_seconds = 20
    done = collector.refresh()
    assert done["backups"]["available"] is True
    assert not any("Still being read" in p["message"] for p in done["problems"])


def test_a_panel_that_stops_answering_keeps_its_last_value_and_is_reported_after_a_while(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from civiccast_brief.status import collector as collector_mod

    collector = _panel_collector(tmp_path)
    collector.panel_wait_seconds = 20
    good = collector.refresh()
    release = threading.Event()
    collector.panel_wait_seconds = 0.05
    collector._backup_reader = lambda: release.wait(20) and {}  # pyright: ignore

    held = collector.refresh()
    assert held["backups"] == good["backups"]
    assert not any("backups" in p["message"] for p in held["problems"])

    monkeypatch.setattr(collector_mod, "PANEL_STALE_SECONDS", 0.0)
    held = collector.refresh()
    [problem] = [p for p in held["problems"] if p["source"] == "status"]
    assert problem["severity"] == "amber"
    assert problem["message"].startswith("No new reading for a while: ")
    assert "backups" in problem["message"]
    release.set()


def test_slow_city_folders_show_as_still_being_read_with_no_false_problems(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from civiccast_brief.status import collector as collector_mod

    release = threading.Event()
    real = collector_mod.cities_collector.collect_cities

    def slow(*args: Any, **kwargs: Any) -> Any:
        assert release.wait(20)
        return real(*args, **kwargs)

    monkeypatch.setattr(collector_mod.cities_collector, "collect_cities", slow)
    collector = _panel_collector(tmp_path)
    collector.panel_wait_seconds = 0.5
    data = collector.refresh()
    assert data["backups"]["available"] is True
    assert [city["error"] for city in data["cities"]] == ["Still being read"] * 8
    assert "Still being read: cities" in [p["message"] for p in data["problems"]]
    assert not any(p["city"] for p in data["problems"])

    release.set()
    collector.panel_wait_seconds = 20
    data = collector.refresh()
    assert {city["error"] for city in data["cities"]} == {"run folder not found"}


def test_a_panel_that_is_read_a_moment_too_late_is_still_being_read(tmp_path: Path) -> None:
    """The snapshot holds what the wait gave; a value that comes during the rest of the refresh
    must not turn "still being read" into "unavailable"."""
    late = threading.Event()

    def backups() -> dict[str, Any]:
        assert late.wait(20)
        return {"available": True, "last_result": {"status": "OK"}, "age_hours": 1.0}

    collector = _panel_collector(tmp_path, _backup_reader=backups)
    collector.panel_wait_seconds = 0.5

    def audience(_: Any) -> dict[str, Any]:
        late.set()
        thread = collector._backups_panel._thread  # pyright: ignore[reportPrivateUsage]
        assert thread is not None
        thread.join(20)
        return not_connected()

    collector._audience_reader = audience  # pyright: ignore[reportPrivateUsage]
    data = collector.refresh()

    messages = [problem["message"] for problem in data["problems"]]
    assert data["backups"]["error"] == "Still being read"
    assert "Still being read: backups" in messages
    assert "Backup unavailable" not in messages
    assert collector._pause() == 5.0  # pyright: ignore[reportPrivateUsage]


def test_cities_read_a_moment_too_late_get_no_audience_numbers_yet(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from civiccast_brief.status import collector as collector_mod

    late = threading.Event()
    real = collector_mod.cities_collector.collect_cities

    def slow(*args: Any, **kwargs: Any) -> Any:
        assert late.wait(20)
        return real(*args, **kwargs)

    monkeypatch.setattr(collector_mod.cities_collector, "collect_cities", slow)
    collector = _panel_collector(tmp_path)
    collector.panel_wait_seconds = 0.5

    def desk(url: str) -> dict[str, Any]:
        late.set()
        thread = collector._cities_panel._thread  # pyright: ignore[reportPrivateUsage]
        assert thread is not None
        thread.join(20)
        return {"ok": True}

    asked: list[Any] = []
    collector.desk_probe = desk
    collector._audience_reader = asked.append  # pyright: ignore[reportPrivateUsage]
    data = collector.refresh()

    assert "Still being read: cities" in [p["message"] for p in data["problems"]]
    assert not any(p["city"] for p in data["problems"])
    assert asked == [], "the empty city list is not asked about, nor remembered for five minutes"
