# CivicCast Brief Agent API & Discovery Guide

CivicCast Brief implements the [ForkCommons Agent-Ready Standard v1.0](https://github.com/forkcommons/.github/blob/main/docs/AGENT-READY-STANDARD.md).

- **Tagged release `v1.2.0`:** Level 1 (`install-manifest.json` describes verified `v1.2.0` downloads and checksums).
- **Unreleased `main`:** Level 2 runtime discovery endpoints, `doctor --json`, and generated city `llms.txt` / `Content-Signal` headers.

## Default Operator Policy

| Control | Default | Environment Variable | Invalid/Typo Behavior |
| :--- | :--- | :--- | :--- |
| Public live-agent read access (`ai-input`) | **ON** (`true`) | `CIVICCAST_BRIEF_PUBLIC_AGENTS_ENABLED` | Fails closed to `false` (warning logged) |
| AI model training crawlers (`ai-train`) | **OFF** (`false`) | `CIVICCAST_BRIEF_AI_TRAINING_ALLOWED` | Fails closed to `false` (warning logged) |
| Discovery rate limit (per client IP/min) | `60` (`1..=600`) | `CIVICCAST_BRIEF_AGENT_RATE_LIMIT_PER_MINUTE` | Falls back to `60` (warning logged) |

CivicCast Brief intentionally exposes **no delegated operator agent tokens or MCP write surface**. The editor desk remains strictly human-only.

## Runtime Discovery Endpoints

Both the read-only **Status Dashboard** (`python -m civiccast_brief status`) and the **Editor Desk** expose:

| Method & Path | Purpose | Status Dashboard | Editor Desk |
| :--- | :--- | :--- | :--- |
| `GET /health` | JSON liveness probe (`status`, `product`, `component`, `version`) | Public | Public |
| `GET /robots.txt` | Crawler rules + `Content-Signal` header matching policy | Public | Public (disallows all editor paths) |
| `GET /llms.txt` | Plain-Markdown overview, endpoints, and human-only gates | Public | Public |
| `GET /api/public/info` | Structured JSON policy and endpoint summary | Public (`403` when disabled) | Public (`403` when disabled) |
| `GET /api/public/openapi.json` | Filtered OpenAPI 3.1 schema containing **only public GET routes** | `/health`, `/api/status`, `/api/public/info` | `/health`, `/api/public/info` |
| `GET /api/status` | Read-only mission-control snapshot | Public | N/A |

Exceeding the per-minute sliding-window rate limit returns HTTP `429 Too Many Requests` with a `Retry-After` header.

## Non-Mutating Diagnostic CLI (`doctor`)

```bash
python -m civiccast_brief doctor --json
python -m civiccast_brief doctor --json --skip-network
python -m civiccast_brief doctor --json --city cities/example
```

- **Read-only / non-mutating:** Does not create or modify any files or databases.
- **No secrets emitted:** Credential probes report boolean presence only.
- **Exit code:** `0` when all `required` checks (and optional `--city` validation) pass; `1` otherwise.
- **Corrupt JSON handling:** Malformed or missing-field `city.json` or `sources.json` produces a clean failed check item rather than a crash.

## Generated Static City Sites

- `robots.txt` on generated city sites and the `civiccastbrief.org` home page emits `Content-Signal: ai-train=no, search=yes, ai-input=yes` (matching policy).
- Each generated city site now includes `/llms.txt` summarizing the city title, publisher, episode/story counts, public bodies covered, sitemap URL, RSS podcast feed URL, and search index JSON URL.

## Human-Only Gates

The following actions require a signed-in human editor on the local desk and are excluded from `/api/public/openapi.json`:

- Editorial publish, unpublish, hold, kill, redraft, and regenerate actions
- City, roster, source, voice, model, and schedule configuration
- Editor desk account sign-in and sign-up

## Verifying Locally

```bash
python tools/forkcommons-agent-check/agent_check.py verify-manifest install-manifest.json
python tools/forkcommons-agent-check/agent_check.py verify-live http://127.0.0.1:8770 --require-level 2 --public-openapi-path /api/public/openapi.json
```
