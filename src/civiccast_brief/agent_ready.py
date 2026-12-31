"""ForkCommons Agent-Ready Standard v1.0 helpers for CivicCast Brief.

Pure stdlib + FastAPI helpers providing:
- Fail-closed environment policy parsing (``public_agents_enabled`` default ON,
  ``ai_training_allowed`` default OFF)
- ``Content-Signal`` rendering for ``robots.txt``
- ``llms.txt`` rendering for the runtime status dashboard, editor desk, and city sites
- Strictly allowlisted public-only OpenAPI filtering (never exposes editor/admin/mutating routes)
- Bounded in-memory sliding-window rate limiting returning HTTP 429 + ``Retry-After``
"""

from __future__ import annotations

import logging
import math
import os
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response

logger = logging.getLogger(__name__)

ENV_PUBLIC_AGENTS: Final = "CIVICCAST_BRIEF_PUBLIC_AGENTS_ENABLED"
ENV_AI_TRAINING: Final = "CIVICCAST_BRIEF_AI_TRAINING_ALLOWED"
ENV_RATE_LIMIT: Final = "CIVICCAST_BRIEF_AGENT_RATE_LIMIT_PER_MINUTE"

DEFAULT_RATE_LIMIT_PER_MINUTE: Final = 60
MAX_RATE_LIMIT_PER_MINUTE: Final = 600
MAX_RATE_LIMIT_KEYS: Final = 4096

_TRUE_VALUES: Final = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES: Final = frozenset({"0", "false", "no", "off"})

HUMAN_ONLY_GATES: Final[tuple[str, ...]] = (
    "Editorial publish, unpublish, hold, kill, redraft, and regenerate actions",
    "City, roster, source, voice, model, and schedule configuration",
    "Editor desk account sign-in and sign-up",
)


@dataclass(frozen=True)
class AgentPolicy:
    """Effective runtime agent-access policy for CivicCast Brief."""

    public_agents_enabled: bool = True
    ai_training_allowed: bool = False
    rate_limit_per_minute: int = DEFAULT_RATE_LIMIT_PER_MINUTE


def parse_bool_env(
    environ: Mapping[str, str],
    key: str,
    *,
    default: bool,
    invalid_fallback: bool = False,
) -> bool:
    """Parse a boolean environment variable strictly.

    Missing or blank values return ``default``. Unrecognized/typo'd values log a
    warning and return ``invalid_fallback`` (fail-closed: ``False``).
    """
    raw = environ.get(key)
    if raw is None or not raw.strip():
        return default
    normalized = raw.strip().lower()
    if normalized in _TRUE_VALUES:
        return True
    if normalized in _FALSE_VALUES:
        return False
    logger.warning(
        "Invalid boolean for %s=%r; failing closed to %s.",
        key,
        raw,
        invalid_fallback,
    )
    return invalid_fallback


def parse_rate_limit_env(environ: Mapping[str, str], key: str = ENV_RATE_LIMIT) -> int:
    """Parse a positive integer rate limit per minute, bounded to ``1..=600``."""
    raw = environ.get(key)
    if raw is None or not raw.strip():
        return DEFAULT_RATE_LIMIT_PER_MINUTE
    try:
        value = int(raw.strip())
    except ValueError:
        logger.warning(
            "Invalid integer for %s=%r; falling back to %d.",
            key,
            raw,
            DEFAULT_RATE_LIMIT_PER_MINUTE,
        )
        return DEFAULT_RATE_LIMIT_PER_MINUTE
    if 1 <= value <= MAX_RATE_LIMIT_PER_MINUTE:
        return value
    logger.warning(
        "Out-of-range value for %s=%d (must be 1..=%d); falling back to %d.",
        key,
        value,
        MAX_RATE_LIMIT_PER_MINUTE,
        DEFAULT_RATE_LIMIT_PER_MINUTE,
    )
    return DEFAULT_RATE_LIMIT_PER_MINUTE


def load_policy_from_env(environ: Mapping[str, str] | None = None) -> AgentPolicy:
    """Load ``AgentPolicy`` from environment variables with fail-closed parsing."""
    env = os.environ if environ is None else environ
    return AgentPolicy(
        public_agents_enabled=parse_bool_env(
            env, ENV_PUBLIC_AGENTS, default=True, invalid_fallback=False
        ),
        ai_training_allowed=parse_bool_env(
            env, ENV_AI_TRAINING, default=False, invalid_fallback=False
        ),
        rate_limit_per_minute=parse_rate_limit_env(env, ENV_RATE_LIMIT),
    )


def sanitize_line(text: str) -> str:
    """Strip CR/LF and control characters so dynamic values cannot inject lines."""
    return "".join(ch if ch >= " " and ch != "\x7f" else " " for ch in text).strip()


def render_content_signal(policy: AgentPolicy) -> str:
    """Render the robots.txt Content-Signal directive matching the effective policy."""
    ai_train = "yes" if policy.ai_training_allowed else "no"
    ai_input = "yes" if policy.public_agents_enabled else "no"
    return f"Content-Signal: ai-train={ai_train}, search=yes, ai-input={ai_input}"


def render_robots_txt(
    policy: AgentPolicy,
    *,
    allow_paths: Sequence[str],
    disallow_paths: Sequence[str],
    sitemap_url: str | None = None,
) -> str:
    """Render ``/robots.txt`` with ``Content-Signal`` and explicit allow/disallow rules."""
    lines = [
        "User-agent: *",
        render_content_signal(policy),
    ]
    if policy.public_agents_enabled:
        for path in allow_paths:
            lines.append(f"Allow: {sanitize_line(path)}")
    else:
        lines.append("Disallow: /")
    for path in disallow_paths:
        lines.append(f"Disallow: {sanitize_line(path)}")
    if sitemap_url:
        lines.extend(["", f"Sitemap: {sanitize_line(sitemap_url)}"])
    return "\n".join(lines) + "\n"


def render_llms_txt(
    *,
    component: str,
    version: str,
    summary: str,
    public_routes: Sequence[tuple[str, str]],
    docs_url: str | None = None,
    repository_url: str | None = None,
    human_only_gates: Sequence[str] = HUMAN_ONLY_GATES,
    policy: AgentPolicy | None = None,
) -> str:
    """Render plain-Markdown ``/llms.txt`` describing public discovery and boundaries."""
    eff = policy or AgentPolicy()
    lines = [
        f"# {sanitize_line(component)}",
        "",
        f"> {sanitize_line(summary)}",
        "",
        f"- Version: {sanitize_line(version)}",
        "- License: Apache-2.0",
        f"- Public agent read access (ai-input): {'on' if eff.public_agents_enabled else 'off'}",
        f"- AI model training crawlers (ai-train): {'on' if eff.ai_training_allowed else 'off'}",
        "- Delegated operator agent tokens: none (editor desk is strictly human-only)",
        "",
        "## Public Endpoints",
        "",
    ]
    for path, desc in public_routes:
        lines.append(f"- `{sanitize_line(path)}`: {sanitize_line(desc)}")
    if human_only_gates:
        lines.extend(["", "## Human-Only Gates", ""])
        for gate in human_only_gates:
            lines.append(f"- {sanitize_line(gate)}")
    if docs_url or repository_url:
        lines.extend(["", "## Links", ""])
        if docs_url:
            lines.append(f"- Documentation: {sanitize_line(docs_url)}")
        if repository_url:
            lines.append(f"- Source code: {sanitize_line(repository_url)}")
    return "\n".join(lines) + "\n"


def build_public_openapi(
    app: FastAPI,
    *,
    title: str,
    version: str,
    allowed_get_paths: Sequence[str],
) -> dict[str, Any]:
    """Return a minimal OpenAPI 3.1 schema containing strictly allowlisted GET paths."""
    allowed = frozenset(allowed_get_paths)
    full_schema = app.openapi()
    public_paths: dict[str, Any] = {}
    for path, item in full_schema.get("paths", {}).items():
        if path not in allowed or not isinstance(item, dict):
            continue
        get_op = item.get("get")
        if not isinstance(get_op, dict):
            continue
        # Copy only safe public GET metadata; drop any security requirements.
        filtered_op = {
            k: v
            for k, v in get_op.items()
            if k in ("summary", "description", "operationId", "tags", "responses")
        }
        filtered_op.setdefault("responses", {"200": {"description": "Successful Response"}})
        public_paths[path] = {"get": filtered_op}
    return {
        "openapi": full_schema.get("openapi", "3.1.0"),
        "info": {
            "title": title,
            "version": version,
            "description": (
                "Public read-only discovery endpoints for CivicCast Brief. "
                "Editorial, configuration, and authentication routes are intentionally excluded."
            ),
        },
        "paths": public_paths,
    }


def public_info_payload(
    *,
    component: str,
    version: str,
    policy: AgentPolicy,
    public_routes: Sequence[str],
    human_only_gates: Sequence[str] = HUMAN_ONLY_GATES,
) -> dict[str, Any]:
    """Build the structured JSON payload served at ``/api/public/info``."""
    return {
        "product": "civiccast-brief",
        "component": component,
        "version": version,
        "agent_ready_standard": "1.0",
        "readiness_level": 2,
        "policy": {
            "public_agents_enabled": policy.public_agents_enabled,
            "ai_training_allowed": policy.ai_training_allowed,
            "delegated_agents_enabled": False,
            "rate_limit_per_minute": policy.rate_limit_per_minute,
        },
        "public_routes": list(public_routes),
        "human_only_gates": list(human_only_gates),
        "mcp_endpoint": None,
    }


class SlidingWindowRateLimiter:
    """Bounded in-memory per-client sliding-window rate limiter (monotonic clock)."""

    def __init__(
        self,
        *,
        limit_per_minute: int = DEFAULT_RATE_LIMIT_PER_MINUTE,
        window_seconds: float = 60.0,
        max_keys: int = MAX_RATE_LIMIT_KEYS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limit = max(1, limit_per_minute)
        self._window = max(1.0, window_seconds)
        self._max_keys = max(1, max_keys)
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def check(self, key: str) -> tuple[bool, int]:
        """Return ``(allowed, retry_after_seconds)``."""
        now = self._clock()
        cutoff = now - self._window
        with self._lock:
            if key not in self._buckets and len(self._buckets) >= self._max_keys:
                self._evict_stale(cutoff)
                if len(self._buckets) >= self._max_keys:
                    # Drop oldest bucket to keep memory strictly bounded.
                    oldest = next(iter(self._buckets))
                    del self._buckets[oldest]
            bucket = self._buckets.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self._limit:
                retry_after = max(1, math.ceil(self._window - (now - bucket[0])))
                return False, retry_after
            bucket.append(now)
            return True, 0

    def _evict_stale(self, cutoff: float) -> None:
        stale = [k for k, dq in self._buckets.items() if not dq or dq[-1] <= cutoff]
        for k in stale:
            del self._buckets[k]


def _client_key(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _rate_limit_response(retry_after: int) -> JSONResponse:
    return JSONResponse(
        {"error": "rate_limited", "detail": "Too many requests. Please slow down."},
        status_code=429,
        headers={"Retry-After": str(retry_after)},
    )


def _disabled_response() -> JSONResponse:
    return JSONResponse(
        {
            "error": "public_agents_disabled",
            "detail": "Public agent access is disabled by the operator.",
        },
        status_code=403,
    )


def mount_public_discovery(
    app: FastAPI,
    *,
    component: str,
    title: str | None = None,
    version: str,
    summary: str,
    allow_paths: Sequence[str],
    disallow_paths: Sequence[str],
    public_routes: Sequence[tuple[str, str]],
    allowed_openapi_get_paths: Sequence[str],
    policy: AgentPolicy | None = None,
    docs_url: str = "https://scottconverse.github.io/civiccast-brief/",
    repository_url: str = "https://github.com/scottconverse/civiccast-brief",
    human_only_gates: Sequence[str] = HUMAN_ONLY_GATES,
) -> tuple[AgentPolicy, SlidingWindowRateLimiter]:
    """Mount Level 0/1/2 read-only discovery routes onto a FastAPI app."""
    display_title = title or component
    eff_policy = policy if policy is not None else load_policy_from_env()
    limiter = SlidingWindowRateLimiter(limit_per_minute=eff_policy.rate_limit_per_minute)
    openapi_cache: dict[str, Any] = {}

    def _guard(request: Request) -> Response | None:
        allowed, retry_after = limiter.check(_client_key(request))
        if not allowed:
            return _rate_limit_response(retry_after)
        return None

    @app.get("/health", include_in_schema=True)
    @app.head("/health", include_in_schema=False)
    def health() -> JSONResponse:
        return JSONResponse(
            {
                "status": "ok",
                "product": "civiccast-brief",
                "component": component,
                "version": version,
            }
        )

    @app.api_route("/robots.txt", methods=["GET", "HEAD"], include_in_schema=False)
    def robots_txt() -> PlainTextResponse:
        return PlainTextResponse(
            render_robots_txt(
                eff_policy,
                allow_paths=allow_paths,
                disallow_paths=disallow_paths,
            )
        )

    @app.api_route("/llms.txt", methods=["GET", "HEAD"], include_in_schema=False)
    def llms_txt(request: Request) -> Response:
        if blocked := _guard(request):
            return blocked
        return PlainTextResponse(
            render_llms_txt(
                component=display_title,
                version=version,
                summary=summary,
                public_routes=public_routes,
                docs_url=docs_url,
                repository_url=repository_url,
                human_only_gates=human_only_gates,
                policy=eff_policy,
            ),
            media_type="text/markdown; charset=utf-8",
        )

    @app.get("/api/public/info", include_in_schema=True)
    @app.head("/api/public/info", include_in_schema=False)
    def public_info(request: Request) -> Response:
        if blocked := _guard(request):
            return blocked
        if not eff_policy.public_agents_enabled:
            return _disabled_response()
        return JSONResponse(
            public_info_payload(
                component=component,
                version=version,
                policy=eff_policy,
                public_routes=[path for path, _ in public_routes],
                human_only_gates=human_only_gates,
            )
        )

    @app.api_route("/api/public/openapi.json", methods=["GET", "HEAD"], include_in_schema=False)
    def public_openapi(request: Request) -> Response:
        if blocked := _guard(request):
            return blocked
        if not eff_policy.public_agents_enabled:
            return _disabled_response()
        if "schema" not in openapi_cache:
            openapi_cache["schema"] = build_public_openapi(
                app,
                title=f"{display_title} Public API",
                version=version,
                allowed_get_paths=allowed_openapi_get_paths,
            )
        return JSONResponse(openapi_cache["schema"])

    return eff_policy, limiter
