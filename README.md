# CivicCast Brief

CivicCast Brief turns public meetings into reporting residents can check. [A Fork Commons project](https://forkcommons.org/projects/civiccast-brief.html). It reads registered recordings, agendas, packets and minutes when available.
Readers get a source-linked recap and a cited article. A two-host podcast episode with chapters, a transcript and an RSS feed is optional: the weekly run makes one only with `--audio`. Follow a citation to the video timestamp or document page.

[Product website](https://scottconverse.github.io/civiccast-brief/) · [Live Colorado sites](https://civiccastbrief.org/) · [Download signed Windows Setup](https://github.com/scottconverse/civiccast-brief/releases/download/v1.2.0/CivicCastBrief-Setup-1.2.0.exe) · [User manual](docs/user-manual.md) · [Technical operations](ops/README.md)

## Published Townlight shared importer

[Townlight Windows 1.8.1.1](https://github.com/townlight/townlight/releases/tag/townlight-windows-v1.8.1.1)
ships the shared reader inside Townlight Runtime. The [full import guide](https://townlight.github.io/manuals/meeting-imports.html)
lists all 31 supported source families, 34 source/format pairs, required saved-response formats,
module handoffs, the CLI/Python/native HTTP contracts, and source-specific limits.
Configure the existing opt-in adapter with a Python executable containing that runtime;
selecting a source alone does not provision a separate server or standalone library.

Brief opts into its existing PrimeGov and Granicus discovery paths with `TOWNLIGHT_IMPORT_PYTHON`; it does not expose all31 sources in a new menu. Existing document/media/caption processing remains the consuming workflow.

For shared Townlight discovery, set `TOWNLIGHT_IMPORT_PYTHON` to the Python
executable containing `townlight_runtime.meeting_imports`. CivicCast Brief
then uses that importer for PrimeGov meeting lists and Granicus ViewPublisher
archives. Brief continues to process the source documents, recordings and
captions through its existing paths.

## What it does

1. Finds new meetings each week from PrimeGov, Granicus, YouTube channels, Cablecast, CivicWeb,
   CivicClerk, CivicPlus, eScribe, Laserfiche WebLink, Vimeo and plain web pages, plus public
   Google Drive folders and OneDrive share links.
2. Makes a transcript with times, from the source's own captions or, when it lists media but no
   captions, by transcribing the audio on your own machine. A speaker is named only when a city
   record prints the name.
3. Fills each body's roster from the meeting's own records, then writes a recap and a news story.
   Automated checks flag unsupported claims, numbers and names against the meeting record. A separate
   model check, through the same model ladder, reads every line beside the captions, document pages
   and votes and must copy the words that prove it. The audio script gets the same check.
4. Only with `--audio` (off by default): writes a two-host podcast script for Pat and Alex from
   the published story and
   renders it with Gemini TTS, with LFM3 on the PC as the fallback; Dia2 and Chatterbox
   are also available.
5. Builds a static city site: stories with a picture on each card, an audio player with volume and
   mute, transcript pages, board, topic and monthly archive pages, search, a sitemap and a
   podcast feed.
6. Deploys the site to Cloudflare Pages and the audio to R2, or copies both to any web server.

Editors work in the desk, a local web app. In automatic weekly runs, items that pass the checks can
publish. A story that fails is repaired or held, with the reason. The setup wizard's
**Test one meeting** keeps both items in review.

A new install's desk opens on **Today**, the stories that wait for an editor in every city. **Held**, **Killed**
and **Published** are lists too. **Read** opens a story in place, and each row has its own Publish,
Hold, Kill or Unpublish button. When a city has a website, the desk starts updating it about 30
seconds after a press and says when the story is on or off the site. On Cloudflare, the old address
of a page that was taken off leads to the home page. A desk set up earlier for one city keeps its
single-city desk and opens on that city's **Items** page.

Every model step tries a ladder: Ollama DeepSeek, then Command Code DeepSeek, then OpenCode Go
DeepSeek, then Claude (Opus 5.6 for stories and City Council, Sonnet 5.6 for the rest). A rung that
is out goes to the next; a usage limit skips a rung for a while and a timeout skips it for 30
minutes.

The weekly run keeps to a time budget: `--time-budget-hours` (6 by default, `0` for none) stops it
starting new meetings once that time has passed, and the meetings it does not reach wait for the
next run. On one PC, weekly runs take turns for Claude, so there is one Claude run at a time.

## Quick start

On Windows 11, run the [signed Setup executable](https://github.com/scottconverse/civiccast-brief/releases/download/v1.2.0/CivicCastBrief-Setup-1.2.0.exe). It installs for your user and adds **CivicCast Brief desk** to the Start menu.
To use the script installer, download the [pinned 1.2.0 ZIP](https://github.com/scottconverse/civiccast-brief/releases/download/v1.2.0/civiccast-brief-install-v1.2.0.zip), unpack it and run `install.cmd`.
The [v1.2.0 release notes](https://github.com/scottconverse/civiccast-brief/releases/tag/v1.2.0) and [SHA-256 checksums](https://github.com/scottconverse/civiccast-brief/releases/download/v1.2.0/SHA256SUMS.txt) cover the tagged downloads.

Or, with one command (which installs the newest code on `main`):

```powershell
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/scottconverse/civiccast-brief/main/install.ps1 | iex"
```

It installs the program and the tools it runs, then says what is still missing (Chrome, Ollama).
Then press Windows+R, enter `%LOCALAPPDATA%\CivicCastBrief\app\desk.cmd` (from your own copy of the
code, double-click its `desk.cmd`), and follow [Set up a city](docs/set-up-a-city.md). You need Google Chrome; Ollama, signed in to an
Ollama account, is the first writing rung; optionally Command Code and OpenCode Go key files for the
second and third DeepSeek rungs; and Claude Code, signed in to a Claude subscription, for the last
rung and the weekly
story writer. The ladder tries the next rung when one is out. The audio runs on Gemini TTS (a Google API key) or LFM3 through llama.cpp on
the PC; an NVIDIA GPU is needed only for the optional Dia2 and Chatterbox engines.

## Documentation

- [User manual](docs/user-manual.md) for your first meeting, the desk and editorial review.
- [Set up a city](docs/set-up-a-city.md) for sources, city settings, the weekly job and hosting.
- [Technical operations](ops/README.md) for scheduling, backups, recovery and deployment.
- [Technical guide](docs/technical-guide.md) and [architecture](docs/architecture.md) for source capture, evidence and publication.
- [Agent API & discovery guide](docs/AGENT-API.md) and [install manifest (`v1.2.0`)](install-manifest.json) for automated setup, `doctor --json`, and Level 2 public discovery on unreleased `main`.
- [Status dashboard](docs/status-dashboard.md): one local page that shows the city jobs and their problems.
- [1.0 release acceptance](docs/release-1.0-acceptance.md): the installer and live-city checks made for 1.0.0.
- [Voice bake-off](docs/voice-bakeoff.md): how the engines were compared, and what runs today.
- [Staging](docs/staging.md): run a change on a copy (Dev, then Test) before the live sites.
- [Email sign-up](docs/email-signup.md), the [publisher newsletter](docs/publisher-newsletter.md) and
  [podcast directories](docs/podcast-directories.md).
- [Changelog](CHANGELOG.md).
- [Landing page source](website/README.md).

## Project status

Version 1.2.0 has eight public Colorado sites. Each has its own publication history and feed.

[Longmont](https://longmont.civiccastbrief.org/) · [Boulder](https://boulder.civiccastbrief.org/) · [Louisville](https://louisville.civiccastbrief.org/) · [Lafayette](https://lafayette.civiccastbrief.org/) · [Lyons](https://lyons.civiccastbrief.org/) · [Nederland](https://nederland.civiccastbrief.org/) · [Superior](https://superior.civiccastbrief.org/) · [Erie](https://erie.civiccastbrief.org/)

The signed 1.0.0 Setup passed clean installation, desk startup, a seeded upgrade from 0.6.1
and uninstall on hosted Windows. The [1.0 acceptance record](docs/release-1.0-acceptance.md)
has the details.

Not yet:

- Email sign-up (`worker/signup`, double opt-in) works in a small test, but it is not offered on any
  city site yet. The running Worker sends through Cloudflare, which delivers only to addresses
  verified in its account; public sending needs a paid Workers plan or Brevo.
- The podcast feed follows the Apple Podcasts and Spotify formats but is not listed in either directory.
- The cloud station with a Windows PC worker is built; the [Hostinger guide](docs/run-on-hostinger.md)
  has not been run on a Linux server.

## What it is not

CivicCast Brief is not full community coverage. It has no beats, no daily scans, no records requests,
no opinion pieces, no sponsor ledger or underwriting, no hosted multi-city network, and no ads or
cross-site tracking. It covers one city's meetings at a time.

## Privacy

City sites, the home page and the sign-up pages use Cloudflare Web Analytics to count visits. It sets
no cookies and does not track readers across sites. Emails carry no analytics. The audio player keeps
your place in the browser tab only.

## Contributing

Report problems and ideas in [GitHub issues](https://github.com/scottconverse/civiccast-brief/issues).
Tests run on GitHub Actions (`uv run ruff check`, `uv run ruff format --check`, `uv run pytest`).
The build plan is in [PLAN.md](PLAN.md).

## Family

Four related projects by the same author sit alongside this one:

- CivicCast (civiccast-native): a full civic station.
- TownReporter: a full community newsroom.
- TownRecord: a records portal.
- CivicNewspaper: a static paper publisher.

## License

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
