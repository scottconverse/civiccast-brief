"""Tests for ForkCommons Agent-Ready Standard v1.0 support in CivicCast Brief."""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.request
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from civiccast_brief import __main__ as cli_main
from civiccast_brief import __version__, agent_ready, setup_check
from civiccast_brief.review.store import ReviewStore
from civiccast_brief.review.web import make_desk_app
from civiccast_brief.site import build, seo
from civiccast_brief.site.model import City, PodcastInfo
from civiccast_brief.site.urls import Urls
from civiccast_brief.status.app import create_app as create_status_app
from civiccast_brief.status.collector import StatusConfig


class _FakeCollector:
    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def refresh(self) -> None:
        pass

    def snapshot(self) -> dict[str, object]:
        return {"machine": "test-pc", "cities": [], "problems": []}


def test_env_policy_defaults_and_fail_closed_typos() -> None:
    assert agent_ready.AgentPolicy().ai_training_allowed is False
    default_policy = agent_ready.load_policy_from_env({})
    assert default_policy.public_agents_enabled is True
    assert default_policy.ai_training_allowed is False
    assert default_policy.rate_limit_per_minute == 60
    assert (
        agent_ready.render_content_signal(default_policy)
        == "Content-Signal: ai-train=no, search=yes, ai-input=yes"
    )

    typo_policy = agent_ready.load_policy_from_env(
        {
            agent_ready.ENV_PUBLIC_AGENTS: "yesss",
            agent_ready.ENV_AI_TRAINING: "maybe",
            agent_ready.ENV_RATE_LIMIT: "not-a-number",
        }
    )
    assert typo_policy.public_agents_enabled is False
    assert typo_policy.ai_training_allowed is False
    assert typo_policy.rate_limit_per_minute == 60


def test_rate_limiter_429_and_bounded_keys() -> None:
    now = [100.0]
    limiter = agent_ready.SlidingWindowRateLimiter(
        limit_per_minute=2,
        window_seconds=60.0,
        max_keys=2,
        clock=lambda: now[0],
    )
    assert limiter.check("a")[0] is True
    assert limiter.check("a")[0] is True
    allowed, retry_after = limiter.check("a")
    assert allowed is False
    assert retry_after >= 1

    # Adding keys past max_keys keeps bucket size bounded.
    assert limiter.check("b")[0] is True
    assert limiter.check("c")[0] is True
    assert len(limiter._buckets) <= 2


def test_status_app_public_discovery_and_openapi(tmp_path: Path) -> None:
    cfg = StatusConfig(scratch=tmp_path / "scratch", backups=tmp_path / "backups")
    app = create_status_app(cfg, start_collector=False, collector=_FakeCollector())
    client = TestClient(app, base_url="http://127.0.0.1")

    h = client.get("/health")
    assert h.status_code == 200
    assert client.head("/health").status_code == 200
    assert h.json() == {
        "status": "ok",
        "product": "civiccast-brief",
        "component": "status",
        "version": __version__,
    }

    r = client.get("/robots.txt")
    assert r.status_code == 200
    assert client.head("/robots.txt").status_code == 200
    assert "Content-Signal: ai-train=no, search=yes, ai-input=yes" in r.text
    assert "Disallow: /api/status" in r.text

    llms = client.get("/llms.txt")
    assert llms.status_code == 200
    assert client.head("/llms.txt").status_code == 200
    assert "/api/public/openapi.json" in llms.text
    assert "- `/api/status`" not in llms.text

    info = client.get("/api/public/info")
    assert info.status_code == 200
    assert client.head("/api/public/info").status_code == 200
    assert info.json()["readiness_level"] == 2
    assert info.json()["policy"]["ai_training_allowed"] is False

    oa = client.get("/api/public/openapi.json")
    assert oa.status_code == 200
    assert client.head("/api/public/openapi.json").status_code == 200
    paths = oa.json()["paths"]
    assert set(paths.keys()) == {"/health", "/api/public/info"}
    for path_item in paths.values():
        assert set(path_item.keys()) == {"get"}


def test_status_app_rate_limit_and_disabled_policy(tmp_path: Path) -> None:
    cfg = StatusConfig(scratch=tmp_path / "scratch", backups=tmp_path / "backups")
    disabled = agent_ready.AgentPolicy(public_agents_enabled=False, ai_training_allowed=False)
    app = create_status_app(
        cfg,
        start_collector=False,
        collector=_FakeCollector(),
        agent_policy=disabled,
    )
    client = TestClient(app, base_url="http://127.0.0.1")
    assert client.get("/api/public/info").status_code == 403
    assert client.get("/api/public/openapi.json").status_code == 403
    assert "ai-input=no" in client.get("/robots.txt").text

    limited = agent_ready.AgentPolicy(rate_limit_per_minute=1)
    app2 = create_status_app(
        cfg,
        start_collector=False,
        collector=_FakeCollector(),
        agent_policy=limited,
    )
    c2 = TestClient(app2, base_url="http://127.0.0.1")
    assert c2.get("/api/public/info").status_code == 200
    resp = c2.get("/api/public/info")
    assert resp.status_code == 429
    assert int(resp.headers["Retry-After"]) >= 1


def test_editor_desk_public_discovery_keeps_editor_routes_private(tmp_path: Path) -> None:
    db_path = tmp_path / "desk.db"
    city_dir = tmp_path / "city"
    city_dir.mkdir()
    (city_dir / "city.json").write_text(
        json.dumps({"slug": "demo", "name": "Demo", "state": "Colorado"}),
        encoding="utf-8",
    )
    app = make_desk_app(
        ReviewStore(db_path),
        city_dir=city_dir,
    )
    client = TestClient(app, base_url="http://127.0.0.1", follow_redirects=False)

    assert client.get("/health").status_code == 200
    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    assert "Content-Signal: ai-train=no, search=yes, ai-input=yes" in robots.text
    assert "Disallow: /items/" in robots.text
    assert "Disallow: /settings" in robots.text
    assert "Disallow: /newsletter" in robots.text
    assert client.head("/health").status_code == 200

    assert client.get("/llms.txt").status_code == 200
    oa = client.get("/api/public/openapi.json")
    assert oa.status_code == 200
    paths = set(oa.json()["paths"].keys())
    assert paths == {"/health", "/api/public/info"}

    # Editor routes MUST remain strictly protected behind human sign-in.
    assert client.get("/").status_code in (302, 303, 307)
    assert client.get("/settings").status_code in (302, 303, 307)
    assert client.get("/sources").status_code in (302, 303, 307)
    assert client.post("/items/x/publish").status_code == 401


def test_site_seo_content_signal_and_city_llms_txt() -> None:
    urls = Urls.from_base("https://demo.civiccastbrief.org")
    city = City(
        slug="demo",
        name="Demo",
        site_title="Demo CivicCast Brief",
        tagline="Local meetings cited to the second.",
        publisher="Demo News",
        hosts={"pat": "Pat", "alex": "Alex"},
        podcast=PodcastInfo(
            name="Demo Brief",
            author="Demo News",
            owner_name="Demo News",
            owner_email="podcast@example.org",
            description="Local meetings.",
            category="News",
            language="en-US",
            explicit=False,
        ),
        official_site="https://demo.gov",
        contact_email="corrections@example.org",
        signup_url=None,
        about=("Demo CivicCast Brief",),
        artwork_source=None,
        share_image_source=None,
    )
    robots = seo.robots_txt(urls)
    assert "Content-Signal: ai-train=no, search=yes, ai-input=yes" in robots
    assert "Allow: /" in robots
    assert "Sitemap: https://demo.civiccastbrief.org/sitemap.xml" in robots

    # Even with public_agents_enabled=False (or typo env), city sites stay indexable for search.
    robots_off = seo.robots_txt(urls, policy=agent_ready.AgentPolicy(public_agents_enabled=False))
    assert "Content-Signal: ai-train=no, search=yes, ai-input=no" in robots_off
    assert "Allow: /" in robots_off
    assert "Disallow: /" not in robots_off

    text = seo.city_llms_txt(city, urls, ())
    assert "# Demo CivicCast Brief" in text
    assert "https://demo.civiccastbrief.org/sitemap.xml" in text
    assert "https://demo.civiccastbrief.org/feed.xml" in text
    assert "https://demo.civiccastbrief.org/search-index.json" in text
    assert build.ROBOTS_PATH == "/robots.txt"


def test_doctor_cli_json_and_corrupt_city(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from civiccast_brief.city import setup as setup_city

    def _all_ok(**_kwargs: object) -> list[setup_check.Check]:
        return [
            setup_check.Check("ffmpeg", "ffmpeg", "required", True, "Found.", ""),
            setup_check.Check("ytdlp", "yt-dlp", "required", True, "Found.", ""),
            # Include real unprobed claude_signin check (need="required", ok=None).
            setup_check.probe_claude_signin(enabled=False),
            setup_check.Check("gemini", "Gemini voice", "voice", True, "Key is set.", ""),
        ]

    monkeypatch.setattr(setup_check, "run_checks", _all_ok)
    city = tmp_path / "city"
    setup_city(
        city,
        slug="demo",
        name="Demo",
        state="CO",
        body="City Council",
        contact_email="corrections@example.org",
        podcast_email="podcast@example.org",
        platform="none",
    )
    code = cli_main.main(["doctor", "--json", "--skip-network", "--city", str(city)])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["product"] == "civiccast-brief"
    assert payload["version"] == __version__
    assert any(c["key"] == "city_folder" and c["ok"] is True for c in payload["checks"])
    assert any(
        c["key"] == "claude_signin" and c["need"] == "optional" and c["ok"] is None
        for c in payload["checks"]
    )

    # Corrupt city.json fails cleanly without crashing or mutating files.
    (city / "city.json").write_text("{not valid json", encoding="utf-8")
    code = cli_main.main(["doctor", "--json", "--skip-network", "--city", str(city)])
    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert any(c["key"] == "city_folder" and c["ok"] is False for c in payload["checks"])

    # Missing required fields in city.json also fail cleanly.
    (city / "city.json").write_text(json.dumps({"slug": "demo"}), encoding="utf-8")
    code = cli_main.main(["doctor", "--json", "--skip-network", "--city", str(city)])
    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False

    # Missing required host check causes exit 1.
    monkeypatch.setattr(
        setup_check,
        "run_checks",
        lambda **_kwargs: [
            setup_check.Check("ffmpeg", "ffmpeg", "required", False, "Missing.", "Install ffmpeg.")
        ],
    )
    code = cli_main.main(["doctor", "--json", "--skip-network"])
    assert code == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_windows_socket_50_loop_smoke(tmp_path: Path) -> None:
    cfg = StatusConfig(scratch=tmp_path / "scratch", backups=tmp_path / "backups")
    app = create_status_app(
        cfg,
        start_collector=False,
        collector=_FakeCollector(),
        agent_policy=agent_ready.AgentPolicy(rate_limit_per_minute=200),
    )
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", log_config=None)
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10.0
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        assert server.started
        for _ in range(50):
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as resp:
                assert resp.status == 200
                assert json.loads(resp.read().decode("utf-8"))["status"] == "ok"
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
