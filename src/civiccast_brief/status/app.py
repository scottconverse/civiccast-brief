"""FastAPI shell for the CivicCast Brief mission-control status dashboard."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Final, Protocol, cast

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, select_autoescape
from starlette.middleware.base import RequestResponseEndpoint

from civiccast_brief import __version__
from civiccast_brief.agent_ready import AgentPolicy, mount_public_discovery
from civiccast_brief.hosts import LOOPBACK_HOSTS, REFUSAL, host_allowed
from civiccast_brief.status.collector import StatusCollector, StatusConfig

BIND_HOST: Final = "127.0.0.1"
DEFAULT_PORT: Final = 8770
HERE: Final = Path(__file__).resolve().parent
TEMPLATE_DIR: Final = HERE / "templates"
STATIC_DIR: Final = HERE / "static"

_CSP: Final = (
    "default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'; "
    "img-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
    "form-action 'none'"
)
SECURITY_HEADERS: Final[dict[str, str]] = {
    "Content-Security-Policy": _CSP,
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
}

_TEMPLATES = Environment(
    loader=FileSystemLoader(str(TEMPLATE_DIR)),
    autoescape=select_autoescape(("html", "xml")),
)
_INDEX_TEMPLATE = _TEMPLATES.get_template("index.html")
logger = logging.getLogger(__name__)


class StatusSource(Protocol):
    """The collector methods the web shell needs; tests can supply a small double."""

    def refresh(self) -> object: ...

    def snapshot(self) -> object: ...

    def start(self) -> None: ...

    def stop(self) -> None: ...


def _fallback_snapshot(machine_name: str) -> dict[str, Any]:
    """A calm, complete shape when the collector cannot produce a snapshot."""
    current = datetime.now().astimezone().isoformat()
    return {
        "ready": True,
        "updated_at": current,
        "server_time": current,
        "updated_seconds_ago": 0.0,
        "machine_name": machine_name,
        "overall": {"level": "amber", "reason": "Status API unavailable"},
        "problems": [],
        "problems_available": False,
        "next_run": None,
        "next_run_note": None,
        "cities": [],
        "timeline": {"available": False, "past": [], "future": []},
        "machine": {"available": False, "error": "machine metrics unavailable"},
        "model_usage": {"available": False, "periods": {}, "share": {}, "by_day": []},
        "output": {
            "available": False,
            "weeks": [],
            "cities": [],
            "meetings_processed": 0,
            "audio_minutes": 0.0,
            "episodes_published": 0,
        },
        "audience": {
            "available": False,
            "connected": False,
            "state": "unavailable",
            "message": "Audience data unavailable",
            "sites": [],
            "totals": {},
        },
        "backups": {"available": False, "error": "backup data unavailable"},
        "health": {
            "desk": {"ok": False},
            "tasks": {"available": False, "items": []},
            "sites": {},
        },
        "error": "snapshot unavailable",
    }


def create_app(
    config: StatusConfig,
    *,
    start_collector: bool = True,
    collector: StatusSource | None = None,
    host: str = BIND_HOST,
    agent_policy: AgentPolicy | None = None,
) -> FastAPI:
    """Build the dashboard app.

    In production the collector refreshes in a background thread. Tests and local render
    checks can pass ``start_collector=False`` for one synchronous, isolated refresh.

    ``host`` is the address the page is served on. On this computer's own address only the names
    in ``hosts.py`` are answered. A page put on the network with ``--host`` answers to any name,
    because its owner opened it to that network and other computers reach it by names of their own.
    """
    status_collector = collector if collector is not None else StatusCollector(config)
    if not start_collector:
        try:
            status_collector.refresh()
        except Exception as exc:  # noqa: BLE001 - the API still answers with a calm fallback
            logger.warning("Initial status refresh failed: %s", type(exc).__name__)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        if start_collector:
            status_collector.start()
        try:
            yield
        finally:
            if start_collector:
                status_collector.stop()

    app = FastAPI(
        title="CivicCast Brief status",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.status_collector = status_collector
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="status-static")

    @app.middleware("http")
    async def guard(request: Request, call_next: RequestResponseEndpoint) -> Response:
        if host in LOOPBACK_HOSTS and not host_allowed(request.headers.get("host", "")):
            response: Response = PlainTextResponse(REFUSAL, status_code=400)
        else:
            response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        return response

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        return HTMLResponse(_INDEX_TEMPLATE.render())

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> Response:
        return Response(status_code=204)

    @app.get("/api/status", response_class=JSONResponse)
    def api_status() -> JSONResponse:
        try:
            raw_snapshot = status_collector.snapshot()
            if not isinstance(raw_snapshot, dict):
                raise TypeError("collector returned no snapshot")
            snapshot = cast(dict[str, Any], raw_snapshot)
        except Exception:  # noqa: BLE001 - the API must always answer 200
            snapshot = _fallback_snapshot(config.machine_name)
        try:
            return JSONResponse(snapshot)
        except (TypeError, ValueError):
            return JSONResponse(_fallback_snapshot(config.machine_name))

    mount_public_discovery(
        app,
        component="status",
        title="CivicCast Brief Status Dashboard",
        version=__version__,
        summary=(
            "Read-only mission-control status dashboard for CivicCast Brief. "
            "Reports machine, city run, backup, and audience health without mutating state."
        ),
        allow_paths=("/health", "/llms.txt", "/api/status", "/api/public/"),
        disallow_paths=(),
        public_routes=(
            ("/health", "Liveness check returning JSON status, component, and version."),
            ("/robots.txt", "Crawler rules and Content-Signal policy header."),
            ("/llms.txt", "Plain-Markdown overview of public endpoints and boundaries."),
            ("/api/public/info", "Structured runtime policy and discovery metadata."),
            ("/api/public/openapi.json", "Filtered OpenAPI schema for public GET routes only."),
            ("/api/status", "Read-only mission-control status snapshot."),
        ),
        allowed_openapi_get_paths=("/health", "/api/status", "/api/public/info"),
        policy=agent_policy,
    )

    return app


def serve(config: StatusConfig, *, host: str = BIND_HOST, port: int = DEFAULT_PORT) -> None:
    """Run the dashboard on the local machine until interrupted."""
    import uvicorn

    app = create_app(config, host=host)
    # No console logging config: under pythonw.exe (the logon task) sys.stdout is None and
    # uvicorn's default formatter would fail on stdout.isatty() before the server starts.
    uvicorn.run(app, host=host, port=port, log_level="warning", log_config=None)
