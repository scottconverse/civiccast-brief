# Technical guide

This guide covers **CivicCast Brief 1.1.0**. Use the [user manual](user-manual.md) for the desk, [city setup](set-up-a-city.md) for sources, [newsletter guide](publisher-newsletter.md) for editions, and [architecture](architecture.md) for data flows. Downloads and final artifact checksums are provided with the [1.1.0 release](https://github.com/scottconverse/civiccast-brief/releases/tag/v1.1.0).

## Installed runtime and data

| Platform | Application/runtime | Operator data | Credentials | Weekly collection |
|---|---|---|---|---|
| Windows 11 x64 | `%LOCALAPPDATA%\CivicCastBrief\app` and its Python environment | `Documents\CivicCast Brief` for the installed Windows desk; preserve separately configured city folders too | Windows Credential Manager | Current-user Task Scheduler |
| macOS 15 arm64 | `/Applications/CivicCast Brief.app`; packaged CPython under `Contents/Resources/runtime` | `~/Library/Application Support/CivicCast Brief` | macOS Keychain | Per-user launchd agent |
| Ubuntu 24.04 amd64 | `/opt/civiccast-brief`; packaged CPython under `python` | `$XDG_DATA_HOME/civiccast-brief`, normally `~/.local/share/civiccast-brief` | Secret Service through `secret-tool` | systemd user timer |

The native `--data DIR` option selects another desk data root; it must precede `desk` or `schedule`. Do not point an acceptance or staging run at live operator data. Windows' existing `desk.cmd` retains its established Documents layout; the generic native module's Windows default does not move that existing desk.

In a hub, `desk.db` holds desk accounts and `cities/<slug>/` holds each city's `desk.db`, `city/` settings and `runs/weekly/`. Run products remain files so a failed stage can be inspected and resumed. Native package replacement should not replace this data. Back up the data tree and any separately configured output/media folders while writers and scheduled work are stopped.

## Writing and speech prerequisites

The package supplies the application, not an authenticated writing service. Verify installed commands with **This computer** and, on native packages, `doctor`.

- `ollama:<model>` calls the local Ollama API at `127.0.0.1:11434`. The built-in default route is `deepseek-v4.1-flash:1017-cloud`; it requires a working authorized Ollama installation/account and model route. Default requests use LOW thinking, a 131072-token context and a 32000-token output cap. A responding API or a listed model alone does not prove it can generate.
- `claude:<model>` calls the signed-in Claude CLI. City Council's built-in task selection is `claude:claude-opus-5-5`; other bodies default to the Ollama route. The ordinary weekly article path runs the vendored `report-local-news` skill through Claude CLI, whose default alias is `opus`.
- The standalone `article write` command also supports configured writers. Native feature acceptance used this normal command with an explicitly selected Ollama route; that is not proof the separate weekly Claude skill runs without a Claude account.
- Provider picks live in the city's `models.json`; voices in `voices.json`. Do not place service keys in those files. Read the OS credential-store setup for each provider. Native `credential set TARGET` prompts without echo; `credential delete TARGET` removes only that entry.
- `system` audio uses macOS `say` or Ubuntu `espeak-ng`, then the normal FFmpeg finishing path. Choose **System voice (macOS / Ubuntu)** in **Voices** for offline native speech. It is not a Windows speech engine or a writing model.
- Gemini needs the publisher's API credential; LFM3 needs its separate supported model/executable setup. Dia2/Chatterbox remote GPU setups remain optional. Installing Brief does not provision these services or their hardware.
- Whistle's native executable/model are pinned and checked on download. Optional speaker diarization separately needs its dependencies and cached model. Publisher captions, fresh local transcription and diarization are different evidence paths.

For a specifically selected smaller local Ollama model, process-scoped context/output bounds may reduce memory use. They do not establish sufficient factual quality. `CIVICCAST_LLM_THINKING=false` is restricted to explicit non-default local models; it cannot override DeepSeek 1017 LOW. Never treat a rejected or unsupported draft as published acceptance.

## Capture, check and publish

From a developer checkout, use Python 3.12 and `uv sync --frozen`. The examples below run inside that checkout. On installed Mac/Linux packages, use the packaged interpreter for module commands rather than the system Python.

```sh
uv run python -m civiccast_brief city find --name "Your City" --state CO --dry-run
uv run python -m civiccast_brief city check --city cities/yourcity
uv run python -m civiccast_brief.weekly run --city cities/yourcity --work runs/weekly --db desk.db --limit 1 --review-only
```

Capture must identify the official source, body, date and available caption/document evidence. Local transcription is a declared fallback when the source exposes media without captions; it does not silently manufacture captions. A direct meeting run needs the body's roster (`--roster`, or a configured `--city`). Keep authentic `documents.json` with the meeting products: normal story publication resolves page citations there. Preserve the source URL and page/recording offsets when moving evidence.

A weekly run defaults to a six-hour budget; `--time-budget-hours 0` removes that limit. It stops starting meetings when the budget is exhausted and leaves unreached ones for later. `weekly-state.json`, draft-window files and run logs identify what was prepared, held, failed or already processed. A successful deploy can still carry only older published items after a partial run; read the weekly summary and the actual run errors.

The review store gates article and episode separately. `review export` requires a published row, matching current/published content hashes and applicable provenance. Editing checked content requires new checks and approval. Publishing in the desk, exporting files, building a site and deploying a site are separate operations.

```sh
uv run python -m civiccast_brief.review export --db desk.db --out exported
uv run python -m civiccast_brief.weekly publish --help
uv run python -m civiccast_brief.site live-check --cities cities.json
```

Use your existing city/work/database/site/media paths for `weekly publish`. The Windows `ops/publish-city.ps1` wrapper also deploys; do not use it as a local-only test. [Staging](staging.md) describes isolated copies. After withdrawal, rebuild and deploy even when the last story was removed, then verify the old story URL, search and feeds. The home page should remain usable with no published stories; a never-published desk is not proof of a prior public deployment.

## The two schedules

The city scheduler calls `python -m civiccast_brief.review run-due --cities DIR`. It checks per-city due times, uses per-city locking, and catches up eligible missed work when the signed-in session runs. On Mac/Linux use the native `schedule install|status|remove` command. These are user-session jobs, not a promise of collection while the machine is powered off or the account is logged out.

The newsletter scheduler is the subscription Worker's `scheduled` handler. It fetches `/newsletter/issues.json` from the configured HTTPS city origin, admits due immutable editions, claims each confirmed recipient in D1 and calls its configured mail binding. The default Worker configuration triggers every 15 minutes; an edition can therefore arrive after its selected minute. It is not dispatched by the OS weekly-collection job. See [Email sign-up](email-signup.md) for deployment and consent.

The desk test sender is deliberately local: `NEWSLETTER_TEST_TO` must match the controlled recipient and `NEWSLETTER_SMTP_HOST` must be loopback. Subscriber transport credentials belong to the hosted Worker, not to the desktop's newsletter form. Treat a mail-provider acknowledgement, a delivery ledger and a received mailbox message as separate evidence.

## Recovery, backup and diagnostics

Close the desk and stop its user schedule before a consistent backup. Copy account/city databases, settings, work state, published inputs and required media together. Back up or re-provision OS credentials separately; copying a JSON settings file does not migrate Keychain or Secret Service entries. Restore to a staging path first and confirm account access, city configuration, retained published items and schedule ownership.

Investigate failures at their owning stage: unavailable source, absent credentials/model, failed grounding, malformed script, media tools, export integrity, transport or cache. Keep the actual failed report when asking for an editor repair. Reuse unchanged passed evidence; do not regenerate an accepted article just because a later media stage failed. An ambiguous newsletter send remains claimed for operator reconciliation to avoid duplicate mail.

Native feature validation used a disclosed encrypted file relay to an already authorized Windows DeepSeek writer, while capture, checks, system speech and local scheduled delivery ran on native OS runners. That relay is acceptance infrastructure, not a desktop feature or a shipped free-model account. Signed Mac runtime checks were separate. [Release acceptance boundaries](release-1.1-acceptance.md) distinguish that evidence from exact final release package checks.
