# Architecture

CivicCast Brief 1.1.0 runs as a local desk and city runtime on a Windows PC. The city folder holds settings, rosters and sources. The run work folder holds meeting data and `weekly-state.json`. The desk database is SQLite from `review/store.py`. It holds items, history and content and published hashes. The approved export and static build stay local until configured transport sends them to Cloudflare Pages and R2 or copies them to a web server. [Project website](https://scottconverse.github.io/civiccast-brief/) · [Technical guide](technical-guide.md)

Public records are the source. The meeting pipeline reads publisher captions or runs speech-to-text when the source and run settings allow it. It may add optional speaker diarization. Official documents and roster pages shape source facts. Configured models help draft the recap, article and script and assess claim support. The verifier checks quotations against the transcript and screens claims against available evidence. The judge path accepts supported judgments with contiguous evidence from the quote. The run and review store apply the checks and control whether a row can publish. Editors can review, edit, hold or kill desk items.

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
  localChecks --> deskDb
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

The ordinary flow is automatic. The weekly run resumes from `weekly-state.json`, keeps caption and draft windows, builds only published exports, and publishes story and episode separately. `review/export.py` writes an item only when status is published, a publish record exists, and current content hash equals the published hash. The exporter skips ineligible rows and removes their stale copies within the export folder. The local static build makes the site, RSS and separate MP3, VTT and chapters assets. Transport sends them to Pages and R2 or copies them. Public checks compare local and public feeds and inspect episode pages and enclosures.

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
  hold --> edit
  edit --> checks
  publish --> approved
  failure --> weeklyState
  weeklyState --> resume
  resume --> newItem
  approved --> publishCmd
  publishCmd --> deploy
  deploy --> publicCheck
```

Human review is optional and local. Recovery starts with the task state, dated logs, `verify-report.json`, `script-report.txt` and the matching desk item. Keep `weekly-state.json`. When approved desk content already exists, rebuild publication with `civiccast_brief.weekly publish` or `publish-city.ps1` using the [operations instructions](../ops/README.md). Then compare the local and public feed and inspect the episode page and audio enclosure.
