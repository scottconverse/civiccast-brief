# Status dashboard

The status dashboard is a local, read-only mission-control page for CivicCast Brief. Leave it
open full-screen on the run PC and it shows what the eight city jobs are doing, what needs
attention, and the key operating numbers.

## Start it

From the repository root, with the project virtual environment installed:

```powershell
.\.venv\Scripts\python.exe -m civiccast_brief status `
  --port 8770 `
  --host 127.0.0.1 `
  --scratch C:\dev\civiccast-brief-scratch `
  --backups F:\CivicCast-Brief-backups
```

Open <http://127.0.0.1:8770/>. The defaults are `--port 8770`, `--host 127.0.0.1`,
`--scratch C:\dev\civiccast-brief-scratch`, and `--backups F:\CivicCast-Brief-backups`, so the
same command with no options uses the production paths. The page is not authenticated; keep the
default loopback bind unless you intentionally want to expose it on another interface with
`--host`. On the default bind it answers only to `127.0.0.1`, `localhost` and the names in the
environment variable `CIVICCAST_DESK_HOSTS`. Started on another address with `--host`, it answers to
any name.

`--backups` must be the folder the nightly backup writes to. `ops/backup-brief.ps1` writes to
`D:\CivicCast-Brief-backups` unless it is given `-Dest`, so give both the same folder.

The page is made for the PC that runs the eight Colorado sites: the city names and the disks it
watches (C: and F:) are fixed in the code.

For a console-free manual run, use `.venv\Scripts\pythonw.exe` with the same arguments.

## Register the logon task

`ops/register-status-task.ps1` registers a per-user scheduled task named **CivicCast Brief
status** at logon. It runs `pythonw.exe` from the repository's virtual environment, starts when
available, has no execution time limit, and restarts up to ten times at one-minute intervals after
a failure. A companion task, **CivicCast Brief status page**, opens an Edge app window
(`msedge --app=http://127.0.0.1:8770`) eight seconds after logon. The short delay lets the server
start first. Both tasks run interactively as the signed-in user with limited rights; no password
is stored.

The installer does not run this script. Run it from an ordinary PowerShell window when you want to install or replace the tasks:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\ops\register-status-task.ps1
```

The script can also take `-Scratch`, `-Backups`, `-Port`, and `-BindHost` if production paths
differ. It registers the tasks; it does not start them. To start the server immediately after
registering:

```powershell
Start-ScheduledTask -TaskName 'CivicCast Brief status'
```

The Edge window opens on the next logon, or open <http://127.0.0.1:8770/> yourself.

## What the page shows

The page polls `/api/status` every 30 seconds and redraws without reloading. A background
collector refreshes every 60 seconds; public-site checks and optional Cloudflare audience calls
are cached for five minutes. If the API stops answering, the page keeps the last snapshot visible,
marks it stale, and retries. All panels have a calm unavailable state so one failing source cannot
take down the page.

A panel that is slow does not hold up the others. After ten seconds the page shows what it has: a
panel with no value yet says **Still being read** (the first look at a large backup folder after a
restart can take minutes), and Problems names it in amber until it is there. Later, a slow panel
keeps its last known value; after ten minutes without a new reading Problems says so.

Before the first collection finishes, the overall light stays amber with **Collecting status
data**, Problems says **Waiting for the first check…**, and city cards show **Collecting…** rather
than claiming a problem, a missing folder, or an unavailable run.

- **Header**: the overall green/amber/red light and the one-line reason (the highest-ranked
  current problem), the local clock, `updated Ns ago`, the Windows machine name, and the next
  scheduled city run with a countdown. Disabled tasks are skipped. If every weekly task exists
  and is disabled, the header says **No enabled weekly runs**; otherwise no upcoming run says
  **No scheduled run found**.
- **Problems**: a ranked, always-visible queue of current issues: desk unreachable, city site
  down, backup failure or age over 26 hours, disk below 10% free, failed weekly runs, failed
  roundups (including article checks; only while the weekly run makes roundups, which is off by
  default; the same goes for a failed or unpublished podcast), a failed website update (until a later one works, by the run or
  by the desk), a change made on the desk that did not reach the website, a
  weekly run whose log does not say how it ended 20 hours after it began, meeting documents that
  could not be fetched, a recording with less sound than its length, parts of a source that could not be read, a source that blocks the reader with a challenge page (amber; the run fails, in red, from the third week in a row), run logs or a desk database that could not be read, roundups held or waiting in review, review items older
  than three days, and failed, disabled, or missing weekly, desk, or backup tasks. Disabled and
  missing tasks are red problems; a Task Scheduler outage is a single amber unavailable problem
  instead of claiming tasks are missing. Once collected, the empty state is **No problems**.
  Task Scheduler result `0x800710E0` ("already running") and `0x41301` ("running") are not
  failures; `0x41303` means the task has not run yet.
- **Cities**: one card for Boulder, Erie, Lafayette, Longmont, Louisville, Lyons, Nederland, and
  Superior. Longmont's production folder is `weekly-real`. Each card shows the last run (time and
  OK/failed), next run, this week's meetings found and built, desk counts for published, held and
  in-review items, roundup status (**Off** unless the run uses `--roundups`), last deploy, public-site status and response time, last
  episode date, and a compact city status pill. A disabled task's Next run line says **Task
  disabled**; a disabled task's stale Windows `NextRunTime` is never shown.
- **Activity timeline**: the last seven days of runs, deploys, and backups plotted on a horizontal
  timeline, plus the next seven days of enabled scheduled city runs, desk, and backup tasks.
- **Machine**: current total CPU, RAM, GPU utilization, VRAM, GPU temperature, and C:/F: free
  space, with 24-hour sparklines. Other programs can use the same GPU, so the dashboard shows total
  machine use and does not attribute GPU use to CivicCast.
- **Model usage**: calls, input/output tokens, and model seconds per provider and model for today,
  seven days, and thirty days, parsed from the city logs. It also shows the thirty-day Claude
  versus DeepSeek (Ollama, Command Code, OpenCode Go) call mix and a daily call chart.
- **Output**: published episodes per week for the last eight weeks as a bar chart, meetings
  processed, minutes of approved episode audio, and per-city totals. Episode audio comes from
  approved episode JSON files under `live\episodes` (with a `live\site\episodes` fallback).
- **Audience**: optional Cloudflare Web Analytics RUM visitors and pageviews for 1, 7, and 30
  days per city, a 30-day pageview sparkline, and confirmed D1 subscribers split by episode alerts
  and newsletter. Without the read-only credential, this panel says exactly:
  `Not connected - needs a read-only Cloudflare key (see docs)`. That is a calm state, not an
  error or red light.
- **Backups**: the last result from `last-result.txt` (falling back to `backup.log`), its age,
  retained daily folder count against the 30-day retention, and total retained size.

## Read-only behavior and local history

Every monitored source is read-only:

- City `weekly-state.json` files, logs, and backup folders are read, never modified. No city file
  or live folder is written.
- Each city `desk.db` is opened with SQLite URI mode read-only (`file:...?mode=ro`) and
  `PRAGMA query_only = ON`. When both WAL sidecar files are already present for the live desk,
  SQLite reads them through `mode=ro`. When the database is closed and has no sidecars, the URI
  adds `immutable=1` so SQLite cannot create `-wal` or `-shm` files in the city folder. No
  city database is ever opened writable.
- Scheduled tasks are read with one hidden PowerShell `Get-ScheduledTask` /
  `Get-ScheduledTaskInfo` call. Every subprocess, including `nvidia-smi`, uses
  `CREATE_NO_WINDOW`.
- Public city sites are checked with an HTTP `GET` and a 10-second timeout. The desk check uses a
  2-second timeout.
- The Cloudflare read-only token, when configured, is only placed in the `Authorization` header.
  It is never logged, returned by `/api/status`, or displayed on the page.
- The dashboard's only write is its own history file:
  `%LOCALAPPDATA%\CivicCastBrief\status\history.db`. The collector appends one machine sample per
  refresh and prunes samples older than 30 days. It feeds the 24-hour machine sparklines.

The page uses only local static CSS, JavaScript, and inline SVG. There is no CDN, external
script, or external font.

## Optional Cloudflare audience connection

The audience panel needs a **read-only** Cloudflare API token and an account ID. The existing
Cloudflare deploy token cannot read account analytics or D1 and must not be reused. The dashboard
reads the read-only token from Windows Credential Manager target
`CivicCastBrief/cloudflare-stats` and the account ID from the Windows environment variable
`CIVICCAST_CF_ACCOUNT_ID`.

### 1. Create the read-only Cloudflare token

1. Sign in to the Cloudflare dashboard for the CivicCast Brief account.
2. Go to **Account home** > **Manage Account** > **Account API Tokens** > **Create Token** >
   **Create Custom Token**.
3. Name it `CivicCast Brief status read-only`.
4. Give it exactly these read-only permissions:
   - **Account** > **Account Analytics** > **Read**
   - **Account** > **D1** > **Read**
5. Under **Account Resources**, include the CivicCast Brief account. Remove any unrelated
   permissions the template may have added.
6. Create the token and copy it once. Do not save it in a file, repository, command history, log,
   or chat message.

The ID of the sign-up Worker's D1 database is built into the collector; do not put it in the API token
or in `CIVICCAST_CF_ACCOUNT_ID`.

### 2. Save the token in Windows Credential Manager

Using the Windows Credential Manager GUI is the simplest way to avoid putting the token in a shell
history:

1. Open **Credential Manager** and choose **Windows Credentials**.
2. Choose **Add a generic credential**.
3. Set **Internet or network address** to `CivicCastBrief/cloudflare-stats`.
4. Set **User name** to `cloudflare-stats` (the dashboard only uses the target and password).
5. Paste the read-only token into **Password** and save.

Alternatively, from PowerShell (the token is passed to `cmdkey` for this one command):

```powershell
cmdkey /generic:CivicCastBrief/cloudflare-stats /user:cloudflare-stats /pass:<token>
```

Verify only the credential's metadata; this does not print the token:

```powershell
cmdkey /list:CivicCastBrief/cloudflare-stats
```

### 3. Set the account ID

Set `CIVICCAST_CF_ACCOUNT_ID` for the Windows user that runs the dashboard. Replace the placeholder
with the account ID from the Cloudflare account home; it is not the D1 database ID and is not the
token:

```powershell
[Environment]::SetEnvironmentVariable('CIVICCAST_CF_ACCOUNT_ID', '<cloudflare-account-id>', 'User')
```

`setx CIVICCAST_CF_ACCOUNT_ID "<cloudflare-account-id>"` also works. Restart the dashboard process
or scheduled task after changing the variable so it inherits the new value.

### 4. Confirm the Audience panel

Restart the dashboard, then wait for the next collector refresh (up to five minutes because
audience data is cached). A successful connection shows visitors and pageviews for 30 days plus
1/7/30-day city totals, a 30-day pageview sparkline, and confirmed subscriber counts from D1.

If either the account ID or the credential is missing, the Audience panel shows **Not connected -
needs a read-only Cloudflare key (see docs)** and nothing else changes. If the token is present
but Cloudflare refuses a request or the token is not allowed to read one of the two sources, the
panel shows a calm **Cloudflare stats unavailable** amber state; the token is never displayed or
logged. The status process must be restarted after changing the environment variable or credential
if you do not want to wait for the next five-minute audience cache expiry.

## Files

- `src/civiccast_brief/status/`: collectors, FastAPI app, template, and static CSS/JavaScript.
- `src/civiccast_brief/__main__.py`: the `status` command.
- `ops/register-status-task.ps1`: logon task registration script (not run by the installer).
- `tests/status/`: parser, task, problem-ranking, audience, API, and read-only fixture tests.
