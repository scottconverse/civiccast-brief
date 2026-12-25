# Technical guide

This guide covers operator and developer essentials for CivicCast Brief 1.1.1. System boundaries are in [Architecture](architecture.md). Setup is in [Set up a city](set-up-a-city.md). Operations are in [Operations](../ops/README.md). Staging is in [Staging](staging.md). Release acceptance is in [release acceptance](release-1.0-acceptance.md). User guidance is in [User manual](user-manual.md). The public project page is [Website](https://scottconverse.github.io/civiccast-brief/). The project names eight Colorado cities at [Live sites](https://civiccastbrief.org) for Longmont, Boulder, Louisville, Lafayette, Lyons, Nederland, Superior and Erie, Colo.

The 1.0.0 release had annotated object `d1cdbcbd10ec72b7461b4f6becf057d6e5192f8e` which peeled to `9447328f4e2d94787fd5c8a5ba797a067125cdd9`. [Pinned source](https://github.com/scottconverse/civiccast-brief/commit/9447328f4e2d94787fd5c8a5ba797a067125cdd9) · [Windows release](https://github.com/scottconverse/civiccast-brief/releases/tag/v1.0.0)

The development and product CI commands use Python 3.12 and uv. The product matrix runs on Ubuntu and Windows with `uv sync`, `uv run ruff check`, `uv run ruff format --check` and `uv run pytest`.

Check the official source, meeting date, governing body and caption availability before intake. The ordinary run reads publisher captions when available. A configured source can use local speech-to-text. The exact YouTube override below opts one recording into local transcription if both caption paths fail.

Supported entry points include city setup and checks.

`python -m civiccast_brief city find --name "Your City" --state CO --website https://yourcity.gov/ --dry-run`

`python -m civiccast_brief city check --city cities/yourcity`

`python -m civiccast_brief city rosters --city cities/yourcity`

`python -m civiccast_brief setup cities/yourcity --slug yourcity --name "Your City" --state "Your State" --platform youtube --contact-email corrections@example.org --podcast-email podcast@example.org --roster-page https://yourcity.gov/council`

Use [Set up a city](set-up-a-city.md) for the desk Find page and model picks.

A bounded weekly run uses `--time-budget-hours` with default 6 and `0` for none. The run stops starting new meetings after the budget and leaves unreached meetings for the next run. On one PC weekly runs take turns for Claude.

`python -m civiccast_brief.weekly run --city cities/yourcity --work runs/weekly --db desk.db --first 2026-12-01 --last 2026-12-01 --transcribe-youtube ABCDEFGHIJK --review-only`

`python -m civiccast_brief.weekly run --city cities/yourcity --work runs/weekly --db desk.db --limit 1 --review-only`

## Redo a meeting

`--redo VIDEO_ID` (repeatable) runs that meeting again even when `weekly-state.json` marks it done, and replaces the content of the episode and article items it already has instead of skipping them. The item ids and the episode's page URL stay the same. The redo works in a new folder, `redo/<name>-<timestamp>` in the work folder. Only when it ends well does `weekly-state.json` point to it; the earlier run folder and its record stay as they were, also when the redo fails or is cut off. The run then follows the normal path: checks, auto-publish unless `--review-only`, the article, audio and the site build. A passing item is published again; a held item stays held unless it passes and had been published before. Other meetings' state is left alone.

`python -m civiccast_brief.weekly run --city cities/lafayette --work runs/weekly --db desk.db --first 2026-12-01 --last 2026-12-01 --redo TaMlpIthfec`

`python -m civiccast_brief.site live-check --cities cities.json`

## Document-only meetings (written briefs)

Off by default. With `--document-briefs`, a meeting the sources list with documents but no video (an agenda, packet or minutes) becomes a short written brief instead of "not run". A meeting whose documents hold readable minutes is a "From the minutes" brief (what the body decided, with each vote's tally as the minutes print it); one with only an agenda or packet is a "From the agenda" brief (what the body is scheduled to consider). The brief is written by the same report-local-news skill and the same checks as a meeting story, with these differences: there is no transcript, every paragraph must cite a document page, and an agenda-only brief that states an outcome (approved, passed, voted, denied, adopted and the like) fails its check. A failed brief stays in review with the exact reason; a meeting with no readable documents is logged and the run continues. The brief is staged as the ordinary `article` desk item (its id is the meeting's state key), auto-publishes when its checks pass unless `--review-only`, and reaches the site through the existing stories path, labelled with its source. It is not part of the audio roundup. `weekly-state.json` records it as `done` with `"brief": "agenda"` or `"minutes"`, so it is not written twice.

`python -m civiccast_brief.weekly run --city cities/lafayette --work runs/weekly --db desk.db --days 14 --document-briefs`

Resume and failure evidence lives in `weekly-state.json`, dated logs under `live/logs`, `verify-report.json`, `script-report.txt` and the matching desk item. Keep `weekly-state.json` in the work folder. For a local rebuild, supply your existing site and media paths to `civiccast_brief.weekly publish`. The `publish-city.ps1` wrapper also deploys, so use a staging copy for recovery tests. [Operations](../ops/README.md) · [Staging](staging.md) Compare local and public feed by episode link and inspect the episode page and audio enclosure. The story and episode have separate publication checks. Inspect both when comparing the restored output.
