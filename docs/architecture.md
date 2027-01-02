# Architecture

CivicCast Brief 1.2.0 runs as a local desk and city runtime on a Windows PC. The city folder holds settings, rosters and sources. The run work folder holds meeting data and `weekly-state.json`. The desk database is SQLite from `review/store.py`. It holds items, history and content and published hashes. The approved export and static build stay local until configured transport sends them to Cloudflare Pages and R2 or copies them to a web server. [Project website](https://scottconverse.github.io/civiccast-brief/) · [Technical guide](technical-guide.md)

Public records are the source. The meeting pipeline reads publisher captions or runs speech-to-text when the source and run settings allow it. It may add optional speaker diarization. Official documents and roster pages shape source facts. Configured models help draft the recap, article and script and assess claim support. The verifier checks quotations against the transcript and screens claims against available evidence. The judge path accepts supported judgments with contiguous evidence from the quote. The run and review store apply the checks and control whether a row can publish. Editors can review, edit, publish, unpublish, hold or kill desk items.

Each finished story and audio script gets one more check. A separate model check reads every line beside the captions, document pages and recorded votes (a script made from a finished story, beside that story), and copies the words that prove it, using the same ladder as the writer (task judge: Ollama DeepSeek, then Command Code DeepSeek, then OpenCode Go DeepSeek, then Claude Opus 5.6 for City Council or Sonnet 5.6 for other bodies). Code checks that those words are in the record the model was shown. A line without proof is written again or cut, or the item is held. The findings are in `story-check.json` and `script-check.json`. Every model step tries the ladder in order: Ollama DeepSeek, Command Code DeepSeek, OpenCode Go DeepSeek, then Claude (Opus 5.6 for stories and City Council, Sonnet 5.6 for the rest). If a rung is out it goes to the next. The story writer uses the same ladder through the `claude` CLI, limited by its rules to its run folder, with no web or MCP tools. With `models.json`, a pick in the file is tried first, then the rest of the ladder.

```mermaid
flowchart TD
  records["Public meeting records and media"]
  modelCalls["Configured model calls"]
  subgraph cityRuntime["Local desk and city runtime"]
    cityFolder["City folder and configured sources"]
    weeklyRun["weekly/run.py bounded run"]
    captions["Publisher captions or configured transcription"]
    localChecks["Verifier and judge checks"]
    deskDb["review/store.py SQLite desk"]
  end
  subgraph exportGate["Approved export gate"]
    published["Published desk item"]
    hashCheck{"Content hash equals published hash?"}
    exportFolder["Export folder and manifest.json"]
    skipped["Skipped item"]
  end
  subgraph buildTransport["Local static build and transport"]
    staticBuild["Local static site and RSS"]
    mediaAssets["MP3 VTT chapters assets"]
    transport["Configured transport to Pages R2 or web server"]
  end
  cityFolder --> weeklyRun
  records --> weeklyRun
  weeklyRun --> captions
  captions --> modelCalls
  modelCalls --> localChecks
  localChecks --> secondReader["Separate model check of every line of story and script"]
  secondReader --> deskDb
  deskDb --> published
  published --> hashCheck
  hashCheck -- "Yes" --> exportFolder
  hashCheck -- "No" --> skipped
  exportFolder --> staticBuild
  staticBuild --> mediaAssets
  staticBuild --> transport
  mediaAssets --> transport
  transport --> publicChecks["Public feed and page checks"]
```

The ordinary flow is automatic. The weekly run resumes from `weekly-state.json`, keeps caption and draft windows, builds only published exports, and publishes story and episode separately. `review/export.py` writes an item only when status is published, a publish record exists, and current content hash equals the published hash. The exporter skips ineligible rows and removes their stale copies within the export folder. The local static build makes the site, RSS and separate MP3, VTT and chapters assets. Transport sends them to Pages and R2 or copies them. The build also writes `_redirects`, which sends the address of a page that was taken off to the home page on a host that reads that file, such as Cloudflare Pages.

The desk updates the site too. When a city has a website, Publish, Unpublish, Kill, and Save or Redraft on a published item queue an update that starts about 30 seconds later. It runs `civiccast_brief.station publish`: build, deploy, then remove the media of withdrawn episodes. The desk and the weekly run take turns through `publish.lock`, next to the city's `desk.db`. For a city that runs from its own Windows task, only the computer with that enabled task may update the site. A failed update is tried again after 30 minutes, up to three times.

Public checks compare local and public feeds and inspect episode pages and enclosures.

```mermaid
flowchart TD
  subgraph deskReview["Desk review in local runtime"]
    newItem["New or edited desk item"]
    checks{"Applicable checks passed?"}
    automatic{"Automatic mode?"}
    editor{"Editor approves?"}
    hold["Review or hold item"]
    edit["Edit content"]
    publish["Publish item and record hash"]
  end
  subgraph recovery["Recovery and publication"]
    weeklyState["weekly-state.json and run logs"]
    failure["verify-report.json script-report.txt desk item"]
    approved["Approved desk content"]
    publishCmd["Local rebuild from published exports"]
    deploy["Configured deploy"]
    resume["Resume weekly run after correcting the cause"]
    publicCheck["Compare local and public feed"]
  end
  newItem --> checks
  checks -- "No" --> hold
  checks -- "Yes" --> automatic
  automatic -- "Yes" --> publish
  automatic -- "No" --> editor
  editor -- "Yes" --> publish
  editor -- "No" --> hold
  editor -- "Kill" --> killed["Killed until edited or redrafted"]
  hold --> edit
  edit --> checks
  publish --> approved
  failure --> weeklyState
  weeklyState --> resume
  resume --> newItem
  approved --> publishCmd
  killed --> publishCmd
  publishCmd --> deploy
  deploy --> publicCheck
```

Human review is optional and local. Recovery starts with the task state, dated logs, `verify-report.json`, `script-report.txt` and the matching desk item. Keep `weekly-state.json`. When approved desk content already exists, rebuild publication with `civiccast_brief.weekly publish` or `publish-city.ps1` using the [operations instructions](../ops/README.md). Then compare the local and public feed and inspect the episode page and audio enclosure. The [status dashboard](status-dashboard.md) shows the runs, deploys, problems and backups of the run PC on one local page.

## Agent-Ready Discovery Boundary (Unreleased `main`)

Tagged release `v1.2.0` ships the Level 1 `install-manifest.json` contract. Unreleased `main` adds Level 2 read-only discovery endpoints (`GET`/`HEAD /health`, `/robots.txt`, `/llms.txt`, `/api/public/info`, `/api/public/openapi.json`) on the status dashboard (excluding operational `/api/status`) and the single-city editor desk (multi-city `hub.py` currently keeps these paths behind `/sign-in`), plus non-mutating `doctor --json`, `Content-Signal` directives in `robots.txt`, and per-city `/llms.txt`.

```mermaid
flowchart LR
  agent["AI Agent or Harness"]
  subgraph publicSurface["Level 0-2 Public Discovery"]
    health["GET /health"]
    robots["GET /robots.txt (Content-Signal)"]
    llms["GET /llms.txt"]
    pubInfo["GET /api/public/info"]
    pubOpenApi["GET /api/public/openapi.json"]
    staticSite["Static City Site (robots.txt + llms.txt + RSS)"]
  end
  subgraph humanOnly["Human-Only Editor Desk"]
    signin["Session Auth + CSRF + Host Guard"]
    deskActions["Publish / Hold / Kill / Settings / Sources"]
  end
  agent --> health
  agent --> robots
  agent --> llms
  agent --> pubInfo
  agent --> pubOpenApi
  agent --> staticSite
  agent -. "Blocked (302/401)" .-> signin
  signin --> deskActions
```

See [AGENT-API.md](AGENT-API.md) for policy environment variables, rate-limit behavior, and local verification commands.
