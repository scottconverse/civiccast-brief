# Architecture

CivicCast Brief **1.1.0** is one Python application with Windows, Apple Silicon Mac and Ubuntu operator packaging. A local browser desk owns city settings, editorial state and issue assembly; static published output and a separate subscription Worker serve readers. [Technical guide](technical-guide.md) · [User manual](user-manual.md)

## From official record to reader

```mermaid
flowchart TD
  records["Official agendas, packets, minutes and recordings"] --> capture["Source discovery and capture"]
  capture --> transcript["Publisher captions or declared local transcription"]
  records --> documents["Documents and body roster"]
  transcript --> draft["Configured recap / article / script writers"]
  documents --> draft
  draft --> checks["Evidence, identity, citation and script checks"]
  checks --> desk["Local desk: review / hold / publish"]
  desk --> gate{"Published provenance and content hash valid?"}
  gate -- "Yes" --> exported["Approved export"]
  gate -- "No" --> held["Skip stale or ineligible content"]
  exported --> audio["Selected voice engine and FFmpeg finishing"]
  exported --> site["Static site: stories, search, archive and feeds"]
  audio --> site
  site --> host["Publisher-configured website and media host"]
  host --> readers["Reader pages, recording/page citations and podcast audio"]
```

This diagram shows data dependencies, not a promise that every run performs each operation in that order. The weekly path handles article and episode as separate desk items. Transcription, speaker attribution, writing, review, audio, export and deployment have distinct failure states. A recap with checked claims is not proof that every consequential meeting decision was selected; editors still compare the reporting with the official record.

`weekly-state.json` and meeting folders preserve capture and draft-window work between runs. `review/store.py` retains item history, check results and content/published hashes. Editing after approval invalidates the earlier publication identity. `review/export.py` admits published, intact items and removes stale exports. A withdrawal therefore needs a subsequent rebuild and deployment to change the reader site, including when the withdrawn item was the last story.

## Newsletter and optional funding

```mermaid
flowchart LR
  approved["Published local site inputs + evidence links"] --> catalog["Trusted catalog"]
  catalog --> editor["Editor: masthead, intro, selection and lead order"]
  funding["Optional approved, dated sponsor"] --> editor
  editor --> issue["NewsletterStore: draft edition"]
  issue --> renderer["Shared HTML/text renderer"]
  renderer --> preview["Mobile preview / controlled local SMTP test"]
  issue --> scheduled["Future delivery time; frozen content"]
  scheduled --> archive["Public edition pages and /newsletter/ archive"]
  scheduled --> feed["Same-origin HTTPS /newsletter/issues.json"]
  feed --> worker["Candidate subscription Worker's scheduled handler"]
  consent["Separate newsletter request + confirmation"] --> worker
  worker --> claim["D1 immutable issue + atomic recipient claim"]
  claim --> transport["Configured publisher mail transport"]
  transport --> inbox["Newsletter with signed unsubscribe link"]
```

The newsletter catalog reads already published inputs, not replacement article text submitted through the edition form. Each selected item keeps its story URL and evidence links. Preview, local test and delivered HTML share a renderer; the Worker supplies each subscriber's signed unsubscribe link. Funding-disabled editions omit commercial elements. Approved edition sponsorship is labeled **Paid sponsorship**. The publisher's private invoice link is not rendered into the reader edition.

Export makes a scheduled edition's individual public page available immediately. Its archive listing and subscriber delivery wait for the due time. The complete archive is retained; the delivery feed is bounded by issue count, size and recency, with excluded editions marked for editor attention. A changed or withdrawn source item is not silently mailed from a stale draft.

Subscription `purpose` distinguishes `episodes` from `newsletter`. Existing episode-alert consent remains episode-only. The Worker stores immutable issue content and atomically claims recipient deliveries. Ambiguous accepted/timeout outcomes remain claimed for reconciliation rather than risking a duplicate send. The OS city-collection timer and the Worker's email trigger are separate schedules.

## Native execution and user scheduling

```mermaid
flowchart TD
  start["Windows Start menu / Mac Applications / Ubuntu desktop entry"] --> native["Installed launcher + packaged Python"]
  native --> web["Loopback desk at 127.0.0.1"]
  web --> data["Current user's account and city data"]
  web --> secrets["Credential Manager / Keychain / Secret Service"]
  task["Task Scheduler / launchd / systemd user timer"] --> due["review run-due"]
  due --> lock["Per-city due-time and running-job checks"]
  lock --> weekly["Normal weekly workflow"]
  weekly --> data
  weekly --> models["Operator-configured writing services"]
  weekly --> tools["Media/transcription tools and chosen voice engine"]
```

Mac and Ubuntu packages carry a relocatable CPython runtime, application dependencies and uv. Mac bundles its FFmpeg library closure; Ubuntu declares operating-system dependencies, including a compatible FFmpeg and espeak-ng. macOS `say` and Ubuntu `espeak-ng` implement the optional `system` speech engine. Neither supplies the writing model. User schedules run in the signed-in session and do not enable root services, machine wake or Linux linger.

## Trust boundaries and storage

| Data | Owner/location | Boundary |
|---|---|---|
| Source records and caption products | Meeting work folder | Retain official URLs, dates, page identifiers and timing evidence |
| Desk accounts, items and approval history | Local SQLite databases | Authenticated desk actions, applicable checks and publish hashes |
| Provider credentials | OS credential store or explicitly configured process environment | No plaintext fallback when the native store is unavailable |
| Newsletter drafts and tests | Local NewsletterStore tables in the desk database | Selected published inputs; scheduled editions are frozen |
| Public pages, media and issue feed | Publisher's configured static host | A local export is not a deployment |
| Subscriber addresses and consent | Worker D1 | AES-GCM sealed addresses, keyed IDs, purpose-specific confirmation |
| Newsletter delivery state | Worker D1 | Immutable edition identity, atomic claim and bounded attempts |
| Optional commercial content | Publisher-controlled settings and issue snapshots | Explicit approval/dates, reader label, no platform payment processing |

The desk binds to loopback. Exposing it through a network proxy is a separate deployment decision, not the native package default. Child media processes use an environment allow-list rather than inheriting arbitrary provider secrets. Website/signup templates support Cloudflare Web Analytics; messages contain no analytics. Keep database and file snapshots consistent, and protect OS credentials separately.

## What native acceptance actually exercised

```mermaid
sequenceDiagram
  participant N as Installed native Mac or Ubuntu app
  participant G as Encrypted public-case job files
  participant W as Authorized Windows Ollama writer
  participant S as Native OS scheduler
  participant C as Controlled local mail capture
  N->>N: Capture complete official meeting captions and minutes
  N->>G: Encrypt actual model request with run/platform identity
  G->>W: Authenticated approved public-case request
  W->>W: Actual DeepSeek 1017 LOW inference
  W->>G: Encrypted authentic response and provenance
  G->>N: Validate response and retain native checks
  N->>N: Checked article/script, system speech, local approval and export
  S->>N: Actual clock invokes candidate Worker scheduled handler
  N->>C: Real loopback mail delivery from HTTPS issue feed + SQLite ledger
  C-->>N: Independently retained message receipt
```

The relay was acceptance infrastructure, not a shipped operator provider. It exported no personal provider authentication to the native runners. Native feature evidence combines explicitly identified same-OS runs and unchanged approved content; it is not a claim that one fresh offline laptop performed all generation locally. Earlier capable native package evidence and separate signed Mac Gatekeeper/runtime checks do not replace checks on final 1.1.0 release assets. Hosted cron and external inbox delivery are additional deployment outcomes; local native clock/capture evidence does not establish them. See [1.1 acceptance boundaries](release-1.1-acceptance.md).
