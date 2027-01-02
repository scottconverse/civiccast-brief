# Technical guide

This guide covers operator and developer essentials for CivicCast Brief 1.2.0. System boundaries are in [Architecture](architecture.md). Setup is in [Set up a city](set-up-a-city.md). Operations are in [Operations](../ops/README.md). Staging is in [Staging](staging.md). The run PC's status page is in [Status dashboard](status-dashboard.md). Email is in [Email sign-up](email-signup.md) and [Publisher newsletter](publisher-newsletter.md). The checks made for 1.0.0 are in [1.0 release acceptance](release-1.0-acceptance.md). User guidance is in [User manual](user-manual.md). The public project page is [Website](https://scottconverse.github.io/civiccast-brief/). The project names eight Colorado cities at [Live sites](https://civiccastbrief.org) for Longmont, Boulder, Louisville, Lafayette, Lyons, Nederland, Superior and Erie, Colo.

The 1.0.0 release had annotated object `d1cdbcbd10ec72b7461b4f6becf057d6e5192f8e` which peeled to `9447328f4e2d94787fd5c8a5ba797a067125cdd9`. [Pinned source](https://github.com/scottconverse/civiccast-brief/commit/9447328f4e2d94787fd5c8a5ba797a067125cdd9) · [Windows release](https://github.com/scottconverse/civiccast-brief/releases/tag/v1.0.0)

The development and product CI commands use Python 3.12 and uv. The product matrix runs on Ubuntu and Windows with `uv sync`, `uv run ruff check`, `uv run ruff format --check` and `uv run pytest`.

Check the official source, meeting date, governing body and caption availability before intake. The ordinary run reads publisher captions when available. A configured source can use local speech-to-text. A YouTube video posted 7 or more days ago that has no captions and no transcript is transcribed locally by the weekly run itself. The exact YouTube override below opts one recording into local transcription if both caption paths fail.

Supported entry points include city setup and checks.

`python -m civiccast_brief city find --name "Your City" --state CO --website https://yourcity.gov/ --dry-run`

`python -m civiccast_brief city check --city cities/yourcity`

`python -m civiccast_brief city rosters --city cities/yourcity`

`python -m civiccast_brief setup cities/yourcity --slug yourcity --name "Your City" --state "Your State" --platform youtube --contact-email corrections@example.org --podcast-email podcast@example.org --roster-page https://yourcity.gov/council`

Use [Set up a city](set-up-a-city.md) for the desk Find page and model picks.

A bounded weekly run uses `--time-budget-hours` with default 6 and `0` for none. The run stops starting new meetings after the budget and leaves unreached meetings for the next run. On one PC weekly runs take turns for Claude. Every model step tries a ladder: Ollama DeepSeek, then Command Code DeepSeek, then OpenCode Go DeepSeek, then Claude (Opus 5.6 for stories and City Council, Sonnet 5.6 for the rest). If a rung is out it goes to the next; a usage limit skips a rung for a while and a timeout skips it for 30 minutes. With `models.json`, a pick in the file is tried first, then the rest of the ladder. An explicit `--model` tries that model first, then the rest of the ladder.

`python -m civiccast_brief.weekly run --city cities/yourcity --work runs/weekly --db desk.db --first 2026-12-01 --last 2026-12-01 --transcribe-youtube ABCDEFGHIJK --review-only`

`python -m civiccast_brief.weekly run --city cities/yourcity --work runs/weekly --db desk.db --limit 1 --review-only`

## The check against the record

After the code checks, a separate model check reads every printed line of a story beside the meeting's captions, document pages and recorded votes. It reads every spoken line and chapter title of a script too: beside the finished story when the script was made from one, else beside the same meeting record. It uses the same model ladder for task `judge`: Ollama DeepSeek first, then Command Code DeepSeek, then OpenCode Go DeepSeek, then Claude (Opus 5.6 for City Council, Sonnet 5.6 for other bodies). It must copy the words that prove the line, and code looks for those words in the record it was shown. Whether they prove the line is the model's judgment; code does not check that. Findings are saved in `story-check.json` and `script-check.json` (`script-check-<key>.json` for each text of a story).

A story with a fault is written once more with the exact faults named. What still fails is cut, and what is left is read again. A fault in the headline, the line under it or the first paragraph holds the story. When the model does not answer, the item is "could not be checked", and a later run tries again. `script write`, `script check` and `script repair` exit 4 in that case. The code is in `article/ground.py` and the `script` package.

With `--story article.json`, `script write`, `check` and `repair` give the writer the finished story in place of the recap's claims (`script/story.py`), and the checks compare the script with that story. Code compares names, numbers and tallies; whether a line says more than the story, or something else, is the second reader's judgment. The first chapter must be the story's lead news. The script tells that one story at its length or shorter. A line that states no news from the story fails, except the intro, the sign-off, a question the next line answers and at most two short reactions. A line that gives someone's word without saying whose it is fails too. `repair` cuts such lines and adds none. A story that did not pass its checks is refused, and with `--db` also one the desk held or killed (a database that does not exist is an error); the text is then the desk's, an editor's changes included. Give `episode stage` the same `--story`. Without the option, and for a roundup, the recap's claims are the source.

## From a desk press to the site

Publish, Unpublish, Kill, and Save or Redraft on a published item queue a site update that starts about 30 seconds later, when the city has a website (`site.json`, or the city's own `weekly-<city>.ps1`). A redraft puts a published item back in review, so it comes off the site until the new draft is published. The update runs `python -m civiccast_brief.station publish cloudflare` or `publish folder`. The desk says "Off the site" or "This version is on the site" only after the deploy worked. A deploy that hangs is stopped after 15 minutes. A failed update is tried again after 30 minutes, up to three times. On Cloudflare the address of a page that was taken off goes to the home page, or an episode's to its story when that is on the site.

## Podcast audio

Off by default. `weekly run` writes and publishes the stories; with `--audio` it then also writes each meeting's script from the published story and stages its episode. A story that is held, killed or waiting in review gets no podcast: the meeting is done, and the log says why. If the story on the desk changes before its episode is staged, the script is written again. The desk keeps which text of the story a script was made from. Each site update compares them: the episode of a killed story comes off the site; when the story is held, in review or changed since, the episode is not voiced or built, one on the site stays, and the output says why. None of these is a failure. Roundups and episodes made from a recap are not compared. Without `--audio`, a meeting is done when its story is, and one that an earlier run left unfinished only because of its podcast is done too. `weekly-state.json` keeps the choice of the last whole run as `audio_on`; while it is off, the desk and the status page report no old podcast failure and no unpublished episode. `weekly publish` and the desk's Publish still make the audio of an episode that is published. `--roundups` needs `--audio`, because a roundup's page is its episode's page.

## Redo a meeting

`--redo VIDEO_ID` (repeatable) runs that meeting again even when `weekly-state.json` marks it done, and replaces the content of the episode and article items it already has instead of skipping them. The item ids and the episode's page URL stay the same. The redo works in a new folder, `redo/<name>-<timestamp>` in the work folder. `weekly-state.json` points to it once the new story is on the desk; until then the earlier run's record stays as it was. The earlier run folder is always kept. A podcast that fails after that is reported as a failure. The run then follows the normal path: checks, auto-publish unless `--review-only`, the article, the podcast with `--audio` and the site build. A passing item is published again; a held item stays held unless it passes and had been published before. Other meetings' state is left alone. The story is replaced first. Without `--audio`, or when the podcast is not made, only the story is replaced: the episode keeps its text, and `weekly-state.json` keeps the folder it was made in as `episode_folder`.

`python -m civiccast_brief.weekly run --city cities/lafayette --work runs/weekly --db desk.db --first 2026-12-01 --last 2026-12-01 --redo TaMlpIthfec`

`python -m civiccast_brief.site live-check --cities cities.json`

## Document-only meetings (written briefs)

Off by default. With `--document-briefs`, a meeting the sources list with documents but no video (an agenda, packet or minutes) becomes a short written brief instead of "not run". A meeting whose documents hold readable minutes is a "From the minutes" brief (what the body decided, with each vote's tally as the minutes print it); one with only an agenda or packet is a "From the agenda" brief (what the body is scheduled to consider). The brief is written by the same report-local-news skill and the same checks as a meeting story, with these differences: there is no transcript, every paragraph must cite a document page, and an agenda-only brief that states an outcome (approved, passed, voted, denied, adopted and the like) fails its check. In a weekly run a brief that still fails is held as **Did not run**, with the reason; a meeting with no readable documents is logged and the run continues. The brief is staged as the ordinary `article` desk item (its id is the meeting's state key), auto-publishes when its checks pass unless `--review-only`, and reaches the site through the existing stories path, labelled with its source. It is not part of the audio roundup. `weekly-state.json` records it as `done` with `"brief": "agenda"` or `"minutes"`, so it is not written twice.

`python -m civiccast_brief.weekly run --city cities/lafayette --work runs/weekly --db desk.db --days 14 --document-briefs`

Resume and failure evidence lives in `weekly-state.json`, dated logs under `live/logs`, `verify-report.json`, `script-report.txt` and the matching desk item. Keep `weekly-state.json` in the work folder. For a local rebuild, supply your existing site and media paths to `civiccast_brief.weekly publish`. The `publish-city.ps1` wrapper also deploys, so use a staging copy for recovery tests. [Operations](../ops/README.md) · [Staging](staging.md) Compare local and public feed by episode link and inspect the episode page and audio enclosure. The story and episode have separate publication checks. Inspect both when comparing the restored output.

## Agent-Ready discovery and `doctor --json` (unreleased `main`)

Tagged release `v1.2.0` provides Level 1 installability metadata in [install-manifest.json](../install-manifest.json). Unreleased `main` adds Level 2 read-only discovery endpoints (`GET`/`HEAD`) on the status dashboard and the single-city editor desk (the multi-city desk in `hub.py` keeps these paths behind `/sign-in`), plus the non-mutating diagnostic CLI:

```powershell
python -m civiccast_brief doctor --json --skip-network
python -m civiccast_brief doctor --json --city cities/yourcity
```

Policy defaults (`CIVICCAST_BRIEF_PUBLIC_AGENTS_ENABLED=true`, `CIVICCAST_BRIEF_AI_TRAINING_ALLOWED=false`, `CIVICCAST_BRIEF_AGENT_RATE_LIMIT_PER_MINUTE=60`) fail closed on typo'd values. Generated city sites emit `Content-Signal` in `robots.txt` and include `/llms.txt`. All editor desk mutations remain strictly behind human sign-in and are excluded from `/api/public/openapi.json`. See [Agent API & discovery guide](AGENT-API.md).
