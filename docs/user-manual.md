# CivicCast Brief user manual

This manual covers **CivicCast Brief 1.2.0**. It has five parts:

1. [New users](#1-new-users): what the program is and your first hour with it.
2. [How to set up](#2-how-to-set-up): what you need, install, the desk and the setup wizard.
3. [Editors (no technical background needed)](#3-editors): the desk, the buttons, and what readers see.
4. [Technical users](#4-technical-users): install, commands, settings files, hosting and the PC worker.
5. [Architecture](#5-architecture): how the parts fit, with diagrams.

Start with [your first meeting](#your-first-meeting). The [City Setup guide](set-up-a-city.md)
has detailed settings. See [Technical operations](../ops/README.md) for schedules, hosting,
backups and recovery, and the [Technical guide](technical-guide.md) for how the parts fit together.

---

## 1. New users

### What CivicCast Brief does

CivicCast Brief answers one question for a town: *what did my local government just do?*

It reads a city's public meeting videos and documents and makes these from each meeting:

- a **transcript** with times and, where the records allow, speaker names;
- a **recap** where every claim quotes the meeting word for word, with the time it was said;
- a **news story** where every paragraph, vote and quote links to its moment in the video or its
  page in the packet or minutes;
- with `--audio` (off by default), a **podcast episode** with two hosts, Pat and Alex, chapters and a
  transcript.

It then builds a **city website** with the stories, an audio player, transcript pages, board,
topic and monthly archive pages, search, a sitemap and a podcast feed. An example is live at
[longmont.civiccastbrief.org](https://longmont.civiccastbrief.org).

### How to check a brief

Open an article citation to the meeting timestamp or document page. Speaker names come from
official records such as a roll call, agenda or minutes. Unverified speakers stay anonymous.
Automated checks look for unsupported details, and a separate model check reads every line of the story and
the audio script against the record. They can still miss a mistake. Read the cited passage, and the
reason the desk gives for a stopped story, before you publish it.

### What you need

- A Windows 11 PC. The program is built and tested on Windows.
- Google Chrome (some city sites can only be read through it). The `browser` extra
  (installed by `install.ps1`) lets the program drive it.
- Ollama, signed in to an Ollama account, for the first writing model (it runs in Ollama's cloud,
  so meeting text is sent there). Optional Command Code and OpenCode Go key files give the second
  and third DeepSeek rungs. Claude Code signed in to a Claude subscription is the last rung and the
  weekly story writer (the report-local-news skill runs the `claude` CLI).
- For audio, one of:
  - a Gemini TTS API key (a Google API key kept in `GEMINI_API_KEY` or Windows Credential
    Manager), which is what the live weekly runs use first;
  - LFM3 through `llama-tts` on the PC, which needs no key and no GPU;
  - Dia2 or Chatterbox on a separate Windows PC with an NVIDIA GPU, reached over ssh (optional).

The PC's own CPU is enough for LFM3. No NVIDIA GPU is needed for the weekly voice chain.

The desk's **This computer** page checks all of this on your PC: ffmpeg, yt-dlp, Chrome, Ollama
with the writer model, Claude Code and its sign-in, and a voice engine. Each row says what it
found and what to do about anything missing.

### Your first meeting

1. **Install and sign in.** Run the [signed Windows Setup](https://github.com/scottconverse/civiccast-brief/releases/download/v1.2.0/CivicCastBrief-Setup-1.2.0.exe) for your user. Open
   **CivicCast Brief desk** from the Start menu and create your first local account.
2. **Check your computer.** Open **This computer**. Resolve any missing tools, then confirm
   your writing and voice selections. The article skill uses Claude Code.
3. **Add a city and check its sources.** Go to **Sources > Find a city's sources**. Search by
   city and state, select the matches, press **Add**, then choose **Check all sources**.
   **READ** shows the latest discovered meeting. **NOT READ** gives the reason to investigate.
4. **Test one meeting.** Run **Test one meeting** in setup. Open the article
   under **Items**, and follow a citation. It says why it waits and what a check found.
   Test items stay in review, and the test does not build or update a public site.
5. **Confirm and schedule.** Review **Everything works**, then choose your website and
   schedule when you are ready. In the automatic weekly run, items that pass can publish.

---

## 2. How to set up

This part is the short version. Every detail is in [set-up-a-city.md](set-up-a-city.md); the
commands are in [part 4](#4-technical-users).

### What you need

- A Windows 11 PC. The program is built and tested on Windows.
- Google Chrome. Some city sites can only be read through it.
- Ollama with the default writer model. This is the first rung of the model ladder. It
  runs in Ollama's cloud, so sign in once with `ollama signin`, then run
  `ollama pull deepseek-v4.1-flash:1214-cloud`.
- Command Code key file (optional), for the second DeepSeek rung: `%USERPROFILE%\.local\share\opencode\commandcode.key`.
- OpenCode Go key file (optional), for the third DeepSeek rung: `%USERPROFILE%\.local\share\opencode\opencodego.key`.
- Claude Code, signed in to a Claude subscription, for the last rung and the weekly story writer,
  which runs the `claude` CLI.
- A voice engine for audio: a Gemini API key, or LFM3 through `llama-tts` on the PC. Dia2 and
  Chatterbox run on a separate Windows PC with an NVIDIA GPU and are optional.

The desk's **This computer** page checks all of this on your PC: ffmpeg, yt-dlp, Chrome, Ollama
with the writer model, Claude Code and its sign-in, and a voice engine. Each row says what it
found and what to do about anything missing.

### Install the program

The installers run for your user and require no administrator rights.

1. Download the [signed CivicCastBrief-Setup-1.2.0.exe](https://github.com/scottconverse/civiccast-brief/releases/download/v1.2.0/CivicCastBrief-Setup-1.2.0.exe).
2. Run Setup. Its digital signature names Scott Converse. You can compare the file's SHA-256 with the [release checksums](https://github.com/scottconverse/civiccast-brief/releases/download/v1.2.0/SHA256SUMS.txt).
3. Open **CivicCast Brief desk** from the Start menu.

The [pinned 1.2.0 script ZIP](https://github.com/scottconverse/civiccast-brief/releases/download/v1.2.0/civiccast-brief-install-v1.2.0.zip) includes `install.cmd`. Unpack it and double-click the command.
Both installers fetch the version in the [v1.2.0 release](https://github.com/scottconverse/civiccast-brief/releases/tag/v1.2.0). The Setup uninstaller removes the program and shortcut.
It keeps `Documents\CivicCast Brief`, including your desk database and city files.

Setup checks Windows Smart App Control before it installs. If enforcement is on, Setup stops
and explains that Windows would block the Python runtime it needs.

**With one command.** In PowerShell:

```
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/scottconverse/civiccast-brief/main/install.ps1 | iex"
```

This one installs the newest code on `main`.

**What the installer does.** In order, `install.ps1`:

1. Gets the code (when run without a copy) into `%LOCALAPPDATA%\CivicCastBrief\app`.
2. Installs uv when it is missing, for this user only: one fixed version, checked against its SHA-256.
3. Installs the Python packages with uv; uv brings Python 3.12 itself when the machine has none.
4. Installs ffmpeg when it is missing, for this user only.
5. Installs yt-dlp into CivicCast Brief's own folder.
6. Checks for Chrome and for Ollama with the writer model, and says what is missing.
7. Writes `desk.cmd`, which starts the editor desk.

TownRecord and the speech code are part of CivicCast Brief, so nothing else is installed for them.
The voice engine is not set up here.

**Upgrade or repair.** Close the desk and let any weekly run finish. Keep a verified copy of
`Documents\CivicCast Brief` and any separate city working folders before running the new signed
Setup in the same user account. Setup stops a desk that is still open, replaces the program and keeps
the existing Python environment when usable. Files you put in the program folder stay. A program file
you changed is moved to a folder named `app-before-<date>` beside it, and so is the whole old program
folder on the first upgrade from version 1.1.1 or older. You can delete that folder. It rebuilds an incomplete environment if it finds one. Reopen the
desk, sign in and check your cities, existing items and next scheduled run. If Setup fails,
read `%LOCALAPPDATA%\CivicCastBrief\install.log`. Keep your data copy and the previous installer
available for recovery. See [backup and recovery](../ops/README.md#nightly-backup).

### Start the desk and set up a city

1. **Open the desk.** Double-click `desk.cmd`. Your browser opens the editor desk at
   `http://127.0.0.1:8765/`. Keep the desk's window open; closing it stops the desk.
2. **Follow the setup wizard.** A new install opens on the **setup wizard**: this computer, the
   cities, finding and checking their sources, rosters, models and voices, the website, a test
   meeting, and the weekly job. It handles one city or several at once. Once a city exists the
   desk opens on **Today**, with a **Set up cities** link back to the wizard.
3. **Add a first city.** The cities step takes one city per line (`City, ST` or
   `City, ST, https://website`). Then find the city's sources, tick what was found, and check
   them. Each body (council, board, commission) shows READ with its newest meeting, or NOT READ
   with the reason.
4. **Run Test.** **Test** runs each city's newest meeting through its real models, one city at a
   time, and leaves everything in Items for review. Nothing is published.
5. **Set Every week.** **Every week** sets one schedule for every city and registers one Windows
   scheduled task, `CivicCast Brief weekly`, for the current user, with no admin and no stored
   password. The task runs the weekly job with the desk closed and catches up a missed week.

### Where to go next

- [set-up-a-city.md](set-up-a-city.md) has every step in detail: the city folder, sources,
  rosters, one meeting, the script, the story, the desk, audio, the site and the weekly run.
- [Part 4](#4-technical-users) has the commands and their options.

### The setup steps

```mermaid
flowchart TD
    A["Install<br/>signed Windows Setup"] --> B["Open the desk<br/>Start menu or desk.cmd"]
    B --> C["Setup wizard<br/>this computer, models and voices"]
    C --> D["Add a city<br/>find and check its sources"]
    D --> E["Test<br/>newest meeting, waits in review"]
    E --> F["Every week<br/>one Windows scheduled task"]
```

---

## 3. Editors

You do not need to know any code to edit. Everything here happens in the browser.

### Finding your way

The desk that `desk.cmd` starts can hold several cities. The menu at the side has a page for each
kind of story, with the number of stories on it:

- **Today**: the front page. Every story in every city that waits for your decision, newest first,
  each with the reason it stopped. Above the list, the desk names any story whose place on the site
  is not what you decided ("The site does not show what you decided").
- **Held**: stories set aside, in three groups: **Did not run**, **Held** and **Old stories**.
- **Killed** and **Published**: what was stopped for good, and what went out.
- **Cities**: each city with its counts, **Add a city** and **Set up**.
- **Settings**: the desk's own settings.

**Read** opens a story in the list, and its headline does the same. You can press **Publish**,
**Hold** or **Kill** on one story, or tick several and use the buttons above the list. One press on one
story acts at once. For several, Publish, Unpublish and Kill ask first. Then you are back on the same
list, with a message that says what happened. Held, Killed and Published can show one city only.

A city's own page, **Items**, shows what is **Waiting for you**, what is **Held**, **What went out**,
and a list of all items with a tab for each state. Open its **Control room** for **Problems** and the
last and next weekly run. **Set up** *your city* lists the setup steps; each links to the
page that does it and is ticked when the step is really done.

A desk started for one city only (an install from before the desk held several) opens on that
Items page and has no side menu.

### Items and their states

An item is an **episode** (speakers, recap and podcast script) or an **article** (the news
story). Each item is in one state:

| State | Meaning | Reaches the site |
|---|---|---|
| Waiting for review | waiting for an editor | no |
| Held | set aside | no |
| Killed | will not run until it is edited or redrafted | no |
| Published | out on the site | yes |

During an automatic weekly run, an item that passes its checks can publish. A story that still fails
after the software's own repairs is held: it is on **Held**, under **Did not run**, with the reason, and
you may leave it there. A later run can still repair it, until you edit it or decide on it. An episode
whose script still fails waits for review and is on **Today**. Use **Test one meeting** or run the
weekly command with `--review-only` to keep checked results in review for an editor.

### The buttons

| Button | What it does |
|---|---|
| **Edit** | Opens the text to change. |
| **Save** | (while you edit) Keeps your edits. A published item stays published, so your change goes out. Any other item goes back to review. |
| **Publish** | Puts the item out with its exact saved text, even when it failed its checks. The page shows what the check found before you press it. |
| **Unpublish** | Holds a published item and takes it off the site. |
| **Hold** | Sets an item aside before it is published. |
| **Kill** | Stops an item. If it was published, takes it off the site. A killed item needs an edit or a redraft before it can be published. |
| **Redraft** | Sends your note and the draft to the writing model. The new draft is checked and goes to review. A published item goes back to review too, and comes off the site until you publish the new draft. It takes a few minutes. |
| **Regenerate audio** | (episodes) Asks for new audio for the current script. |

### When the site changes

When the city has a website set up, Publish, Unpublish, Kill, and Save or Redraft on a published item
start a site update about 30 seconds after you press. The page is on or off the site when that update ends. Several quick presses go out together. The update
builds the site from what is published and deploys it; it does not look for meetings or ask a
writing model. An episode that has no audio yet gets it first, which takes several minutes. When
something is to come off the site, that is done before any audio is made.

The item says where it stands:

| The desk says | Meaning |
|---|---|
| Taking it off the site now. / Putting this version on the site now. | The update has not finished. Readers may still see the old page. |
| Waiting for the current run to finish, then it comes off. / then this version goes on. | A manual run or the weekly run is using the city. The update starts when that run ends. |
| Off the site. / This version is on the site. | The deploy succeeded, and the last deploy that worked still left it so. |
| NOT off the site: *reason* / This version is NOT on the site: *reason* | It did not work. Today and the city's Problems list show it too. |

The line follows the site, also when the weekly run changes it. A NOT off or NOT on line goes away
once a later deploy put the site right. If a later update puts a killed item back, the line says so.

An item that was killed or unpublished before the desk kept these records says "If it is on the site,
it comes off with the next update" (or weekly run) until a recorded deploy shows it is off. Press Kill
again on its page to take it off now.

When you kill or unpublish a story while an update is running and its deploy has not started, that
update leaves the story out. Once the deploy has started, the next update takes it off.

Publish and Save put out the text you read. If the text changed after you opened the page, for
example in another tab, the desk publishes or saves nothing, says so, and shows the new text. After a
Save, all you typed is in a box of its own to copy from. Save also stops when the item was published,
unpublished or killed meanwhile, because Save would then do something else than the page said.

The desk tries a failed update again after 30 minutes, up to three times, and again when it
restarts. Pressing any of these buttons also starts a new try.

On a Cloudflare site, the old address of a page that was taken off goes to the home page until the
item is published again; an episode's goes to its story when that is on the site. Without that rule, Cloudflare could show its old copy for up to a week.

Once the site without the episode is deployed, the desk also removes that episode's audio, chapters
and transcript from where readers get them. It keeps its own copy, so publishing the episode again
puts everything back. Someone who has the audio file's direct address may still be able to play a
cached copy for some hours, and a podcast app keeps what it already downloaded.

A city with no website set up changes with its next weekly run, and the desk says that instead. When
you tick stories of several cities, the question and the answer name the cities that wait.
When a website is set up but this desk cannot update it now, the item page says so with the reason,
and a press stays in sight as NOT off the site or NOT on the site. One reason is that this computer has
no enabled weekly task for the city. If the task was turned off, turn it on in Task Scheduler and
press again. If the folder is an old copy, use the desk on the computer that runs the city now.

Every button shows that it is working, and every page says what happened. The item's history
lists every action.

### The other desk pages

- **City**: the city's name, short web name, state and contact emails.
- **Sources**: where meetings come from. Add, edit, check or remove a source, and **Find a
  city's sources**.
- **Roster**: each body's members and the record each one was read from. You do not type
  members in; the weekly run reads them from the meetings' own records.
- **Models**: which writing model each task uses, per body.
- **Voices**: the voice engine, the engine to retry with if it fails, and each host's voice. It
  saves `voices.json` in the city folder, which the weekly run uses when it makes the audio.
- **Weekly job**: the last run, the next run, a queued publish and **Run now**. A city that runs from
  its own Windows task says so here and has no **Run now**.
- **Newsletter**: a weekly newsletter made from what is published. See
  [publisher-newsletter.md](publisher-newsletter.md).
- **This computer**: what this PC has and what is missing.

### Signing in

Every desk page needs a signed-in editor, on your own PC and on a server. The first time you
open a new desk, make its account on the sign-up page: the first account owns the desk, and
after that sign-up is closed. A password has 8 to 128 characters. A session ends after 7 days without
use. After 10 wrong passwords an account locks for 15 minutes.

The desk answers only to `127.0.0.1` and `localhost`. Behind a web server that uses another name, set
the environment variable `CIVICCAST_DESK_HOSTS` to that name (several with commas) and restart the desk.

### Several cities on one desk

One desk window can hold a whole county of cities, with one sign-in. Start it with a folder of
cities instead of one city:

```
python -m civiccast_brief.review serve --db desk.db --cities "C:\Users\you\Documents\CivicCast Brief\cities"
```

Each subfolder is one city, and each keeps its own city folder, items and weekly work:

| Path | Holds |
|---|---|
| `cities\<slug>\city\` | the city folder: `city.json`, `sources.json`, `roster.json`, `weekly.json` |
| `cities\<slug>\desk.db` | that city's items and its weekly job's runs |
| `cities\<slug>\runs\weekly\` | that city's weekly work folder |

`<slug>` is the city's short web name (lowercase letters and digits, single hyphens). The
desk's own `--db` holds only the accounts: signing in once covers every city.

The **Cities** page lists the cities and has an **Add a city** form. Give the city's name and state;
the desk makes its folders and opens its Find page with the name and state filled in. Nothing
else is written into the city folder until you add sources there. On a city's pages, the header's
**City:** links switch between cities, and **All cities** goes back to **Today**.

`--cities` cannot be combined with `--city` or `--work`: each city in the folder has its own city
folder and work folder. A desk started without `--cities` is a single-city desk, exactly as
before.

### Your website

The setup wizard's **Website** step (and each city's `site.json` in its work folder) chooses
where the desk puts the city's site:

- **None.** The desk builds and deploys nothing. This is the default.
- **A folder on this PC.** The desk copies the built site into a web root, and the media into a
  media folder, for a web server you run. Both must be full paths.
- **Cloudflare (your own account).** Make the Pages project and the R2 bucket in your account
  first, then save an API token in Windows Credential Manager:
  `cmdkey /generic:CivicCastBrief/cloudflare-deploy /user:token /pass:YOUR-TOKEN`.
  The desk uploads new media to the bucket and deploys the site to Pages. The token is never
  printed.

The build lives in the city's work folder: `site\episodes`, `site\media` and `site\out`, next to
`desk.db`. The desk rebuilds the site after every weekly run and about half a minute after you
publish, unpublish, edit, redraft or kill a public item, then deploys it to the place you chose.

A live city run by its own `weekly-<city>.ps1` needs no `site.json`: the desk reads the addresses,
bucket, prefix, project and voices from that script when it starts, and uses the same `live`
folder. It updates the site only when this computer has an enabled scheduled task that runs that very
script, so an old copy of a city's folder cannot change the live site. The desk asks Task Scheduler
again every few minutes, and each update asks before it starts. If Task Scheduler does not answer,
nothing is changed and the desk says so.

### Test and Every week

The **Test** step runs the city's real models on each city's newest meeting — captions, recap,
story and script — one city at a time. It takes several minutes per city. Everything it makes
waits in Items for review; nothing is published and no website is built. The step is finished
when each city's test run ended OK and at least one item waits in that city's Items.

The **Every week** step sets one weekly schedule (day, time and time zone) for every city, and
whether to diarize the speakers' voices. Saving turns each city's schedule on and writes its
`weekly.json`. It also offers one Windows scheduled task, `CivicCast Brief weekly`:

- **Set up the Windows task** registers it for the current Windows user, with no administrator
  rights and no stored password. It runs `civiccast_brief.review run-due --cities DIR` every hour
  and at sign-in, with "start when available", so each city's weekly job runs even with the desk
  closed. If a city's job is already running, the task waits for the next hour instead of starting
  a second copy.
- **No password is stored**, so the task runs only while that user is signed in to Windows. After
  a reboot it runs at the next sign-in, and catches up a week that was missed while the PC was off.
- **Remove the Windows task** stops that; the weekly job then runs only while the desk is open.

Each city's next run is shown on the page. The task's state, next run, last run and last result
are shown too.

### What readers see

- The front page leads with the newest story. Each story has its own page.
- Every story card has a picture: a frame from the meeting video at the story's lead moment, or
  an original topic illustration.
- Every paragraph, vote and quote links to the second in the meeting video where it was said,
  or to the page of the packet or minutes it came from. A run of pages gets one link.
- A meeting with an audio episode has chapters, a transcript, and a player with volume and mute. New
  meetings get one only when the weekly run uses `--audio`.
- Board, topic and monthly archive pages, search, a podcast page and a feed.
- A page that does not exist shows "Page not found". On Cloudflare, the address of a page that was taken off leads to the home page, or an episode's to its story.
- Visits are counted with Cloudflare Web Analytics, which sets no cookies.

---

## 4. Technical users

Use the [Technical guide](technical-guide.md) for the pipeline architecture and the
[operations manual](../ops/README.md) for running and maintaining a deployment.

### Install

The release zip and the setup wizard are in [part 2](#2-how-to-set-up). This section is the
technical view.

On Windows, from a copy of the code, double-click `install.cmd`. With no copy, run in PowerShell:

```
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/scottconverse/civiccast-brief/main/install.ps1 | iex"
```

The script installs uv, the Python packages (uv brings Python 3.12 if needed), ffmpeg and yt-dlp,
checks for Chrome and for Ollama with the writer model, and writes `desk.cmd`. Add `-Diarize`
for speaker diarization (large download). Where each part goes is listed in
[set-up-a-city.md, Install](set-up-a-city.md#install). A fresh Windows runner on GitHub runs
this installer whenever it changes.

From a developer checkout: `uv sync`, then use `.venv\Scripts\python.exe`.

The installer does not set up a voice engine. The weekly voice chain needs a Gemini API key or
the LFM3 model files and `llama-tts`; Dia2 and Chatterbox run on a separate GPU PC. See
[Voices](#voices) and [voice-bakeoff.md](voice-bakeoff.md).

### The commands

Each command takes `--help`.

| Command | What it does |
|---|---|
| `python -m civiccast_brief setup` | start a city folder: `city.json` and `roster.json` |
| `python -m civiccast_brief city find` / `check` / `rosters` | find a city's meeting sources (no AI model); check each body reads; write each board's roster from its PrimeGov member list or its own page |
| `python -m civiccast_brief tools` | install or update yt-dlp in CivicCast Brief's own folder |
| `python -m civiccast_brief status` | the [status page](status-dashboard.md) of the run PC, at `http://127.0.0.1:8770` |
| `python -m civiccast_brief evidence` | what the record holds for one meeting, and a draft check |
| `python -m civiccast_brief.meeting run` | one meeting: transcript, speakers, recap |
| `python -m civiccast_brief.script write` / `check` / `repair` / `roundup` | the podcast script and its no-new-claims check |
| `python -m civiccast_brief.article write` / `check` / `title` / `skill` / `from-stories` / `golden` / `stage` | the news story, its check, and the desk stage |
| `python -m civiccast_brief.episode stage` / `assemble` / `story` / `names` | put a meeting on the desk; build a site episode or story file; refresh name fixes |
| `python -m civiccast_brief.review serve` / `export` / `run-due` | the editor desk; the export of published items; every city's weekly job that is due (the Windows task runs this) |
| `python -m civiccast_brief.audio` | render a script to MP3, chapters and VTT |
| `python -m civiccast_brief.site build` / `home` / `live-check` | build a city site, or the civiccastbrief.org home page; check that each city's newest run reached its site |
| `python -m civiccast_brief.weekly run` | the whole week, for every new meeting |
| `python -m civiccast_brief.weekly publish` | rebuild the site from what is published now |
| `python -m civiccast_brief.station serve` | the desk at `/desk` plus the weekly job on a schedule |
| `python -m civiccast_brief.station deploy cloudflare` / `folder` | put the site and media online |
| `python -m civiccast_brief.station publish cloudflare` / `folder` | what a press on the desk runs: build the site, deploy it, remove withdrawn media |
| `python -m civiccast_brief.station worker` | on a Windows PC: fetch captions and make audio for a cloud station |
| `python -m civiccast_brief.speech transcribe` / `diarize` | the local speech program, run as a child process |

The flag groups, all read from `--help`:

- **setup**: `--slug`, `--name`, `--state`, `--body`, `--contact-email`, `--podcast-email`,
  `--roster-page`, `--platform` (`youtube`, `granicus`, `cablecast`, `none`), `--granicus HOST`,
  `--view-id N`, `--cablecast HOST`.
- **status**: `--port` (8770), `--host` (127.0.0.1), `--scratch` (the folder of the city folders),
  `--backups`.
- **city find**: `--name`, `--state`, `--website`, `--also "BODY | URL"` (repeatable), `--out`,
  `--dry-run`, `--verbose`. **city check**: `--city`, `--body` (repeatable), `--captions`.
  **city rosters**: `--city`.
- **meeting run**: the video id; `--granicus HOST` + `--view-id N`, `--cablecast HOST`, or
  `--media-url URL` with `--captions-url URL` and `--title`; `--out`, `--agenda`, `--documents`,
  `--city`, `--roster`, `--meeting-date`, `--ytdlp-python`, `--window-minutes`, `--model`,
  `--reuse-draft`, `--diarize`, `--video-url`, `--transcribe-youtube`, `--transcribe-uncaptioned`
  (the weekly run's own: only a video posted 7 or more days ago).
- **script**: `write --recap --out [--feedback --model --city --roster]`; `check --recap
  --script [--model-check --model --report --roster --city --ask-again]`; `repair --recap --script --out
  [--roster --city]`; all three also take `--story` and `--db`; `roundup --recap` (repeatable) `--out [--city]`.
- **article**: `--recap`, `--out`, `--city`, `--model`, `--transcript`, `--documents`, `--roster`;
  `skill` takes `--work`, `--today`, `--model` (a claude CLI model or alias, default
  `claude-opus-5-6`), `--fixture`, `--story`, `--brief` (`agenda` or `minutes`); `from-stories` takes `--story`
  (repeatable), `--out` and `--city`; `stage` takes `--db` as well, and `--recheck`, `--repair`,
  `--redo`, `--review-only`, `--require-published`.
- **episode**: `stage --db --meeting --script [--story --roster --recheck --redo --review-only
  --require-published]`; `assemble --item --meeting --script --audio
  --media-base-url --city --published --out [--article --slug]`; `story --article --meeting --city
  --published --out [--slug]`; `names --file --meeting`.
- **review**: `serve --db [--city --work --port]`, or `serve --db --cities DIR [--port]` for
  several cities, both with `--no-schedule` to leave the weekly schedule off; `export --db --out`;
  `run-due --cities DIR`.
- **audio**: the script; `--engine` and `--fallback-engine` (`dia2`, `chatterbox`, `gemini`,
  `lfm3`, `fake`), `--out`, `--intro`, `--outro`, `--config`.
- **site**: `build --episodes --out --base-url [--stills --publisher-db --left-out --allow-empty
  --past-pages --episode-stories]`; `home [--cities] --out [--base-url --count-live]`; `live-check --cities FILE`.
- **weekly run**: `--city`, `--work`, `--db`, `--days` (default 7), `--first`, `--last`,
  `--limit`, `--time-budget-hours` (default 6, 0 means no budget), `--diarize`, `--episodes`,
  `--media`, `--site-out`, `--base-url`,
  `--media-base-url`, `--audio-engine`, `--audio-fallback-engine`, `--voices`, `--worker`,
  `--redo VIDEO_ID` (repeatable), `--transcribe-youtube VIDEO_ID`, `--document-briefs`,
  `--audio` (off by default), `--roundups` (off by default, needs `--audio`), `--review-only`.
- **station**: `serve --config station.json [--port]`; `deploy cloudflare --site --media
  --project --bucket --prefix --media-url [--account]`; `deploy folder --site --media --out
  --media-out`; `worker --station URL [--work] [--every] [--once]`.
- **speech**: `transcribe AUDIO --output-dir DIR [--language --model --formats]` (only `json`);
  `diarize AUDIO.wav OUT.json`.

### The city folder

| File | Holds | Written by |
|---|---|---|
| `city.json` | site, podcast and capture settings | `setup`, the desk's City page, then you |
| `sources.json` | where meetings come from, and which bodies each covers | `city find`, the desk's Sources page |
| `roster.json`, `rosters/<body>.json` | members, each with the record that printed them | the weekly run (`city rosters` writes them too) |
| `models.json` | the writing model per task and body | the desk's Models page |
| `voices.json` | the voice engine, its fallback and the two hosts' voices | the desk's Voices page |
| `city-check.json` | the last source check | `city check`, **Check all sources** |

A meeting's run folder also holds `documents.json` (the packet and minutes pages), `transcript.json`,
`speakers.json`, `recap.json`, `script.json` and `article.json`. `weekly-state.json` lives in the
work folder, beside the run folders.

Optional `city.json` keys for the site: `apple_podcasts_url`, `spotify_url`, `email_signup` with
`signup_url`, and `desk_url` (adds an "Editor sign-in" link to the footer).

The two roster files hold the same kind of line. `roster.json` is a single body's roster, used
when the city has one body or when the file's `body` names it. `rosters/<body>.json` is the
roster for one body when a city has more than one; its name is the body in lowercase with
hyphens (`rosters/planning-and-zoning-commission.json`). You do not type members in: the weekly
run fills each body's roster from the meetings' own records, and the desk's **Roster** page shows
each member and the record they came from. A meeting whose body has no roster file fails with a
message that names the file to add.

### Meeting sources

The current source kinds are PrimeGov, YouTube channels, Granicus, Cablecast (Reflect), a web
page of meeting documents, a public Google Drive folder, CivicClerk, eScribe, Vimeo, CivicWeb
(iCompass), CivicPlus (Agenda Center or Archive Center) and a Laserfiche WebLink folder read in
Chrome. A web page's documents may be PDF, Word, Google Docs, Google Drive files or OneDrive
share links. Where readable, a PrimeGov meeting also gives its packet and minutes. `city find`
lists the platforms it found but cannot read yet (Legistar is the one it reports), so they can be
added by hand.

### The video source kinds

Three source kinds read a meeting from the platform's own video, not from YouTube:

| Kind | What to enter | How it is read |
|---|---|---|
| `civicclerk` | the town's CivicClerk tenant (the part before `.portal.civicclerk.com`), or the portal address | the public API lists each event and its media endpoint, which gives a direct MP4 |
| `escribe` | the town's eScribe tenant (the part before `.escribemeetings.com`), or `pub-<tenant>.escribemeetings.com` | the calendar lists meetings with a Video document; the player gives the iSiLive MP4 and its `.vtt` |
| `vimeo` | the public Vimeo account name, or the account's page address | the account's public RSS lists videos; yt-dlp or the player page gives the media |

`city find` recognises a CivicClerk portal and an eScribe calendar by their host names, and a
Vimeo account when you add it by hand. Each of these kinds is also read as meeting documents for
a body, so a CivicClerk or eScribe meeting can bring its agenda with its video. A Vimeo account
supplies video only.

### Captions or transcription

The transcript comes from a caption file when the source publishes one: CivicClerk's
closed-caption URL, eScribe's iSiLive `.vtt` beside the MP4, or a Vimeo text track. That file is
downloaded into the meeting's `raw/` folder and parsed with the same WebVTT reader the archives
use.

When a source lists media but no caption file (Erie and Superior's CivicClerk MP4s do not), the
meeting is transcribed on your own machine: the audio is fetched with ffmpeg and the local speech
program (`python -m civiccast_brief.speech transcribe`, Whistle on the CPU) turns it into the
same caption lines. No hosted model is called and nothing beyond the source's own media is
downloaded. A meeting with neither captions nor media stops the run with that reason. The weekly run
does the same for a YouTube video that was posted 7 or more days ago and has no captions.

### Models

Every model step tries a ladder: first Ollama DeepSeek (`deepseek-v4.1-flash:1214-cloud` through
`127.0.0.1:11434`, which needs `ollama signin` for its cloud model), then Command Code DeepSeek
(`deepseek/deepseek-v4.1-flash`, with the key in
`%USERPROFILE%\.local\share\opencode\commandcode.key` or the file named by
`CIVICCAST_COMMANDCODE_KEY_FILE`), then OpenCode Go DeepSeek (`deepseek-v4.1-flash`, with the key
in `%USERPROFILE%\.local\share\opencode\opencodego.key` or the file named by
`CIVICCAST_OPENCODE_KEY_FILE`), then Claude (`claude -p` on a Claude subscription): Opus 5.6
for the story (article, roundup) and every task of City Council, Sonnet 5.6 for recap, judge and
script of every other body. If a rung is out (a failed call for any reason: usage limit or credits
spent, 429 or 402, signed out or 401/403, no key, unreachable or another transport error, any HTTP
error status including 404, or timeout), the step goes to the next; a cut-off answer or a call
that succeeded with an empty or bad answer does not step down. A rung out on a usage limit is
skipped for a while (Claude until its reset time, at most 6 hours, or an hour; the DeepSeek
providers for 15 minutes). A rung that timed out is skipped for 30 minutes. When every rung is
out, one error names each rung and its reason.

A pick is `provider:model` (`ollama`, `commandcode`, `opencode` or `claude`). `claude:<model>` runs `claude -p`
on a Claude subscription (signed in with `claude` or `claude setup-token`); the program removes any
`ANTHROPIC_API_KEY` from that process, so no API key is used. A name that ends in `-cloud` runs in
Ollama's cloud; the meeting text goes there. The five tasks are `recap`, `judge`, `article`,
`script` and `roundup`. With no `models.json` the ladder is the pick; a pick in `models.json` is
tried first, then the rest of the ladder.

A meeting's story is written by the report-local-news skill, which runs the `claude` CLI in its
own folder; `article skill --model` picks the CLI model or alias, tried first, then the rest of the
ladder (without it the ladder starts at Ollama). The skill uses the same ladder: the CLI at
Ollama, the CLI at Command Code, the CLI at OpenCode Go, then Claude. The Claude sign-in token
goes only to the Claude run, and the Command Code and OpenCode Go keys only to their own runs.
The writer can read and write only in that folder, runs the skill's check script and the commands
the CLI counts as read-only (some describe the PC, such as `whoami` or `tasklist`; `git` is
refused), and has no web or MCP tools. This needs Claude Code 2.1.259 or later.
If a skill file differs from the hashes in `report-local-news/PIN.json`, no story is written.

Each step down logs `fallback_from=...` with the reason, and the receipt names the provider and
model that answered. After a sign-out, `claude auth login` fixes it and the next step tries Claude
again. Details: [set-up-a-city.md, Pick the models](set-up-a-city.md#pick-the-models).

A separate model check uses the same ladder for task `judge` (Ollama first, then Command Code,
then OpenCode Go, then Claude Sonnet 5.6, or Opus 5.6 for City Council) and then reads every printed line against the
captions, document pages and recorded votes, together with the text its section prints before it,
and copies the words that prove it. Code checks that those words are in the record the model was
shown; that they prove the line is the model's judgment. The findings are in `story-check.json`
beside the story. A story that fails is written once more with the exact faults named. If that
fails too, the sentences the record does not back are cut, and what is left is read again until
nothing more fails. A fault in the headline, the line under it or the first paragraph holds the
story. If no model can be reached, or cannot answer about a line, the story is held as "could not
be checked" and no second draft is asked for. The weekly run tries it again in every run while the
meeting's date is in its window. After that it is tried only until 21 days from the first run
that left it unfinished, and only if it has had fewer than 3 attempts, the ones in the window
included.

The audio script gets the same check after its own: every spoken line and chapter title is read
against the finished story it was made from (a roundup's against the meetings' records), and the
findings are in `script-check.json`, or `script-check-<key>.json` for a story. `script write`, `script check`
and `script repair` exit 4 when a line could not be checked; run `script check` again later. Proven
lines are kept; `--ask-again` also reads the refused ones again. A short reaction or link made of a
few plain words, and an intro or sign-off with only the meeting's name, date, hosts and where to
watch, may state no fact. Every other line must be proven or it is cut; an intro or sign-off that
fails is replaced by a plain one. **Redraft** on the desk runs these same checks on its new story or
script. The weekly run makes the story first and the script from the published story. A story that is
held, killed or waiting in review gets no podcast. Kill a story and its episode leaves the site too.
After you change a published story, its episode stays as it was until `weekly run --redo VIDEO_ID --audio`
or **Redraft** on the episode makes a new script. When the script fails, the story is out without audio and the next run with
`--audio` tries the script again.

### Voices

The engines are:

| Engine | Runs where | Speakers |
|---|---|---|
| `gemini` | Google's Gemini TTS Interactions API over HTTPS | Bodi (S1, male) and Sola (S2, female); its own fallback model is Gemini Flash-Lite TTS |
| `lfm3` | this PC, through `llama-tts` (llama.cpp) | male S1, female S2 |
| `dia2` | a separate Windows PC with an NVIDIA GPU, over ssh | two reference clips, one per host |
| `chatterbox` | the same GPU PC, over ssh | built-in S1 and a reference clip for S2 |
| `fake` | tests only | tones, not speech |

The weekly runs on the live sites call `--audio-engine gemini --audio-fallback-engine lfm3`.
`python -m civiccast_brief.audio` with no `--engine` uses `dia2`. `--fallback-engine` retries a
failed primary engine with the named one; without it the run fails. Gemini also falls back from
Gemini Flash TTS to Flash-Lite TTS on a quota error before the engine itself fails.

The hosts are Pat (speaker S1) and Alex (speaker S2). The bake-off that compared the engines is in
[voice-bakeoff.md](voice-bakeoff.md).

The desk's **Voices** page picks the engine, the engine to retry with (or **None**) and each
host's voice, for the chosen engine. It saves `voices.json` in the city folder:

```json
{
  "engine": "gemini",
  "fallback_engine": "lfm3",
  "audio": {"gemini": {"voice_s1": "Bodi", "voice_s2": "Sola"}}
}
```

The `audio` part holds the same keys as the audio command's own `--config` file. The page writes
only the voices you changed from the code default, so a later change to a default still applies
everywhere else. The weekly run uses the file only when it is given it:
`weekly run ... --voices cities/yourcity/voices.json`. Its engine and fallback fill in for
`--audio-engine` and `--audio-fallback-engine` when those flags are not given (the flags win), and
its `audio` part is passed to the audio command as `--config`. Without `--voices`, nothing about
the audio step changes.

### The weekly run

```
python -m civiccast_brief.weekly run --city cities/yourcity --work runs/weekly --db desk.db --episodes site-in --media media --site-out site --base-url https://yourcity.example.org --media-base-url https://media.example.org
```

It finds the meetings in the last `--days` days (7 by default; the live scripts use 14) and, for
each new one: reads the packet and minutes into `documents.json`, fills the body's roster from
the records, makes the transcript, speakers and recap, then writes and stages the story with the
report-local-news skill. Podcasts are off; with `--audio` it then writes and checks the script, made from the
published story, and stages the episode. A meeting that is done stays done: turning `--audio` on later makes no
episode for it. Weekly roundups are off; with `--audio --roundups` and two or more meetings, one follows (a combined recap, script, checked
title, and a story built from the week's stories). Then it exports what is published, makes audio for new
episodes, writes each published story as a stand-alone story file, assembles episodes, and builds
the site. `weekly-state.json` records progress. Run the same command with the same date window
and folders to retry a failure. An empty recap reply gets one retry, and a later retry reuses
successful windows for the same model. Exit 1 means a source, meeting or site-build step failed.
Read the reported errors and reasons for skips or deferrals before interpreting a zero exit.
A source that answers with a challenge page is a warning (`partial source problem:`) at first; the
run fails for it from the third week in a row.

Each city on the desk has a **Weekly job** page (in the nav) that sets this run's
schedule from a form, saved in `weekly.json` in the city folder; **Run now** runs it at once.
That job finds the week's meetings, writes each brief, and publishes it on the desk when its checks
pass. In an automatic run, a failed publication check is reported as a run failure. The desk item
and its report show where to investigate.

The city's Control room and **Weekly job** page summarize the latest finished weekly run.
The summary lists items newly published on the desk, meetings waiting for evidence or audio,
drafts held for review, and failed steps to investigate. Meetings already processed are listed
separately. Website delivery is shown separately when the run reported it.

**Test one meeting** runs the same command with `--limit 1 --review-only`, so only the newest
meeting that would be run goes through, and everything it makes waits in Items for review even if
it passes its checks; nothing is published, and the website is not built or deployed. No roundup
is made.

`--limit N` runs only the N newest meetings that would be run (no reason given, not done yet),
newest day first. The others are left alone and not recorded in `weekly-state.json`, and no
weekly roundup is made.

`--time-budget-hours HOURS` sets how long a run may go on starting new meetings. The default is
6, and `0` means no budget. Once the budget has passed, the run starts no new meeting: each
meeting left is listed with a "not started" line and is picked up by the next run. The site
build still runs.

An unfinished meeting (failed, waiting, or cut off by the time budget) is tried again
in every run while its date is in the run's window. After that it is tried only until 21 days from the
first run that left it unfinished, and only while it has had fewer than 3 attempts. Then the log
says `GAVE UP` with the last problem, and the run exits 1.

A run starts nothing more, saves its state and skips the rest when the Windows scheduled task that
started it has ended (Windows may have stopped it at its time limit). It checks before each meeting
and before the site build, so a meeting already in progress finishes first. Its last line reads:
"stopped: the task that started this run has ended (Windows may have stopped it at its time
limit); nothing more was started".

On one PC, weekly runs take turns for `claude -p`. The batch weekly run sets
`CIVICCAST_CLAUDE_TURNS=1`, so two cities' weekly runs wait for each other, one Claude run at a
time. The waiting run prints `claude: waiting for another Claude run on this PC to finish`.
Desk buttons that call Claude and the sign-in check do not wait.

`--review-only` stages every item for review and publishes nothing, even items that pass their
checks. It is for a test run; without it the run publishes each item that passes.

From the command line, the site is built only with the site options below. The desk's own weekly job
builds and deploys the site afterwards when the city has a website set up ([Your website](#your-website)).

Before a change reaches the live sites, run it through Dev and then Test with
`ops\stage.ps1`: Dev builds a copy of a city on this PC and serves it on `127.0.0.1` only (test-tone
audio unless `-RealVoice`), and Test adds real voices, uploads media under `test/<city>/` in R2 and
deploys to the private `civiccast-brief-test` Pages project. Neither tier writes the live folder.
See [staging.md](staging.md).

The five site settings (`--episodes`, `--media`, `--site-out`, `--base-url`, `--media-base-url`)
must be given together, or all left out to stop after the desk. The site build reads `city.json`
from the episodes folder, so the run copies the city folder's `city.json` into that folder before
it builds. An edit to the city settings therefore reaches the site on the next weekly run or
publish, with no second copy to keep in step.

The live runs use the scripts in [ops/README.md](../ops/README.md): `weekly-city.ps1` runs the
week with `--days 14 --audio-engine gemini --audio-fallback-engine lfm3 --diarize`, uploads new
media to R2 and deploys to Pages; `publish-city.ps1` does the same without looking for meetings.

To run it every week, add a Windows scheduled task, or run the station (below).

### Hosting

- **Cloudflare (the default).** `station deploy cloudflare` uploads new or changed media to an
  R2 bucket and deploys the site to Cloudflare Pages with wrangler, which keeps the `_headers`
  and `_redirects` files. An upload or deploy that hangs is stopped after 15 minutes. The token comes from `CLOUDFLARE_API_TOKEN` or, on Windows, Credential Manager under
  `CivicCastBrief/cloudflare-deploy`. It is never printed.
- **Any web server.** `station deploy folder` copies the site and media into folders a web
  server serves, and removes only files it put there itself.
- **Hostinger.** See [run-on-hostinger.md](run-on-hostinger.md). That guide has not been run
  on a Linux server.

### Backup

[ops/backup-brief.ps1](../ops/backup-brief.ps1) copies the run PC's working folders to
`D:\CivicCast-Brief-backups` each night: every city folder, the desk accounts
database and `publish-city.ps1`. A failed run does not replace a good copy from the same day. `.wav`
files are left out; finished MP3s are kept. Each desk database is copied with SQLite's backup API
and checked with `PRAGMA integrity_check`. It keeps the newest 30 good copies and the oldest good
copy of each month for a year; a failed copy does not count. `-Dest` picks another folder; give the status page the same one with `--backups`.
`-DryRun` shows what it would do. Restore steps are in
[ops/README.md](../ops/README.md#restore).

### The station and the PC worker

`station serve --config station.json` runs the desk at `/desk` and the weekly job on its
schedule. Its optional `publish` commands run after each job, and about half a minute after an
editor publishes, edits or kills a public item.

A station on a cloud server cannot fetch YouTube captions (YouTube asks data-center addresses to
sign in) and has no voice engine. A Windows PC on a home connection runs
`station worker --station <address>`. Every 5 minutes it asks what the station needs, fetches
captions and makes audio, and sends the files back. Station and PC share one token, from
`CIVICCAST_WORKER_TOKEN` or Credential Manager `CivicCastBrief/worker-token`. Details:
[set-up-a-city.md, section 10](set-up-a-city.md#10-a-cloud-station-with-a-windows-pc-worker).

### Email sign-up and podcast directories

The email sign-up is a Cloudflare Worker in `worker/signup` (TypeScript, double opt-in). The
podcast feed follows the Apple Podcasts and Spotify formats. No city site offers the
sign-up yet, and the feeds are in no directory; setup steps are in [email-signup.md](email-signup.md)
and [podcast-directories.md](podcast-directories.md).

### Tests

Tests run on GitHub Actions on Windows and Ubuntu for every code change (`uv run ruff check`,
`uv run ruff format --check`, `uv run pytest`). The sign-up worker has its own type check and
tests (`npm run typecheck`, `npm test` in `worker/signup`). Docs-only changes do not start
the heavy jobs.

---

## 5. Architecture

### System context

```mermaid
flowchart LR
    SRC["City sources<br/>portals, channels, archives, documents"]
    MODELS["Writing models<br/>Ollama, Command Code, OpenCode, claude -p"]
    TTS["Voice<br/>Gemini TTS, LFM3, GPU PC"]
    CF["Cloudflare<br/>Pages, R2, sign-up Worker"]
    EDITOR["Editor<br/>the desk at 127.0.0.1:8765"]
    READER["Reader<br/>a city site and feed"]
    BRIEF["CivicCast Brief<br/>meeting to site"]
    SRC --> BRIEF
    BRIEF --> MODELS
    BRIEF --> TTS
    BRIEF --> EDITOR
    EDITOR -->|publish| BRIEF
    BRIEF -->|deploy| CF
    CF --> READER
```

### The end-to-end pipeline

Every step writes files, so a stopped run picks up where it left off.

```mermaid
flowchart LR
    F["weekly find<br/>meetings in the window"]
    D["documents.json<br/>packet and minutes pages"]
    R["roster<br/>members from the records"]
    M["meeting run<br/>captions or local speech"]
    SP["speaker names<br/>only from printed records"]
    RC["recap.json<br/>quoted and timed claims"]
    SW["script write and check<br/>Pat and Alex"]
    ST["article skill<br/>the checked story"]
    DK["editor desk<br/>published or held"]
    AU["audio<br/>Gemini then LFM3"]
    EP["episode and story files"]
    SI["site build<br/>pages and feed"]
    DP["deploy<br/>Pages and R2"]
    F --> D
    D --> R
    D --> M
    M --> SP
    SP --> RC
    D --> RC
    RC --> ST
    ST --> DK
    DK -->|published story| SW
    SW --> DK
    DK -->|published| AU
    DK -->|published| EP
    AU --> EP
    EP --> SI
    SI --> DP
```

### The parts, by package

```mermaid
flowchart TB
    subgraph TOP["Top level"]
        CLI["__main__<br/>setup, tools, status, evidence, city"]
        CITY["city.py, sources.py<br/>settings files"]
        MODELS["models.py<br/>model picks"]
        TB["tools.py<br/>yt-dlp install"]
    end
    subgraph IN["Gathering"]
        RECORD["record<br/>capture and city records"]
        CB["citybuild<br/>find a city's sources"]
        SPEECH["speech<br/>Whistle and pyannote"]
    end
    subgraph MAKE["Making"]
        MEET["meeting<br/>transcript, speakers, recap"]
        SCRIPT["script<br/>podcast script and check"]
        ARTICLE["article<br/>story, names, check"]
        AUDIO["audio<br/>engines and finishing"]
    end
    subgraph OUT["Publishing"]
        EPISODE["episode<br/>site JSON files"]
        REVIEW["review<br/>the desk and export"]
        SITE["site<br/>pages and feed"]
        STATUS["status<br/>the run PC's status page"]
        WEEKLY["weekly<br/>the run and publish"]
        STATION["station<br/>serve, deploy, worker"]
    end
    CLI --> CITY
    CB --> CITY
    RECORD --> MEET
    CB --> WEEKLY
    SPEECH --> MEET
    MEET --> SCRIPT
    MEET --> ARTICLE
    SCRIPT --> REVIEW
    ARTICLE --> REVIEW
    REVIEW --> EPISODE
    AUDIO --> EPISODE
    EPISODE --> SITE
    WEEKLY --> MEET
    WEEKLY --> SCRIPT
    WEEKLY --> ARTICLE
    WEEKLY --> AUDIO
    WEEKLY --> REVIEW
    WEEKLY --> SITE
    STATION --> WEEKLY
    STATION --> REVIEW
    MODELS --> MEET
    MODELS --> SCRIPT
    MODELS --> ARTICLE
```

The code is Python 3.12 in `src/civiccast_brief`. The sign-up Worker is TypeScript in
`worker/signup`.

### The weekly run, step by step

```mermaid
sequenceDiagram
    participant W as weekly run
    participant P as City portals
    participant M as meeting
    participant S as script
    participant A as article skill
    participant D as desk
    participant U as audio
    participant G as site
    W->>P: list this window's meetings
    W->>W: budget check before each meeting,<br/>no new meeting after --time-budget-hours
    W->>P: documents.json for a meeting
    W->>W: fill the roster from the records
    W->>M: run the meeting (captions or local speech)
    M-->>W: transcript, speakers, recap
    W->>A: write and stage the story,<br/>one Claude run at a time on this PC
    A-->>D: article item
    W->>S: with --audio: write from the published story, check, then repair if needed
    S-->>W: script.json
    W->>D: with --audio: stage the episode
    W->>W: with --audio --roundups: roundup when two or more meetings ran
    W->>D: export published items
    W->>U: render each new episode's audio
    U-->>W: episode.mp3, chapters, VTT
    W->>W: assemble episodes and story files
    W->>G: build the site
```

### The voice fallback chain

```mermaid
flowchart TD
    A["audio command<br/>--engine NAME"] --> B{"Did the primary<br/>engine render?"}
    B -->|yes| H["finish the episode<br/>-18 LUFS, under -1.5 dBTP"]
    B -->|no| C{"Is --fallback-engine<br/>set?"}
    C -->|no| X["the run fails<br/>and the error is printed"]
    C -->|yes| D["render with the fallback engine"]
    D --> E{"Did it render?"}
    E -->|yes| H
    E -->|no| X
    A -.->|weekly scripts| G["gemini, then lfm3"]
    G -.-> F["Gemini Flash TTS<br/>then Flash-Lite on a quota error"]
```

### How a speaker gets a name

```mermaid
flowchart TD
    T["caption turns<br/>from the >> marks"] --> RC{"Roll call in<br/>the minutes?"}
    RC -->|exact match, then present| N1["that member's name"]
    RC -->|no match| HF{"Chair hands over<br/>the floor by name?"}
    HF -->|one roster match| N2["that member's name"]
    HF -->|a mention only| U1["stays unknown"]
    T --> DI{"Diarization run<br/>with --diarize?"}
    DI -->|no| U2["stays unknown"]
    DI -->|yes| V{"A voice with enough<br/>named turns for one person?"}
    V -->|yes| N3["that voice's lines take the name"]
    V -->|no| IN{"The speaker introduces<br/>themselves?"}
    IN -->|name printed in the documents| N4["that printed name"]
    IN -->|not printed| U3["stays unknown"]
    T --> MAY{"Chair's voice addressed<br/>as Mayor, 3 times or more?"}
    MAY -->|yes| N5["the roster's mayor"]
    MAY -->|no| U4["the chair's lines stay unknown"]
```

The chair's voice is named the mayor when, at least 3 times, another voice says "Mayor" (not
"Mayor Pro Tem") and the chair's voice answers within 10 seconds, and at least 80 percent of those
addresses are to the mayor rather than a pro tem. The chair's voice itself is the one that says
at least 5 of the chair's hand-offs and at least 20 percent of all of them.

The full rule is in `label_voices` in `src/civiccast_brief/meeting/speakers.py`: a voice is named
when at least 2 of its turns were named and at least 80 percent name the same person. A voice
whose mentions of a member (by title and name) outnumber its named turns for that member three to
one is talking about them, not being them, so it is not named after them. Stray lines, mismatched
hand-offs and voices that give two names stay unknown.

### How a story is checked

```mermaid
flowchart TD
    R["recap.json<br/>claim ids and times"] --> K["article skill<br/>report-local-news"]
    DOC["documents.json<br/>packet and minutes pages"] --> K
    ROS["roster and printed names"] --> K
    K --> A["draft story<br/>s01 claim ids"]
    A --> N["names: a person prints only<br/>from the roster or the documents"]
    N --> C{"Code checks:<br/>numbers, names, votes, links"}
    C --> S{"Separate model check of every line<br/>against captions, pages, votes"}
    S -->|every line proven| P["article.json<br/>published at once"]
    S -->|first draft fails| W["write once more<br/>with the exact faults"]
    W --> C
    S -->|second draft fails| F["cut what is not proven<br/>read what is left again"]
    F -->|nothing more fails| P
    F -->|top of the story fails| H["held: Did not run<br/>never published by itself"]
    S -->|model does not answer| U["held: could not be checked<br/>a later run tries again"]
```

A story's lead is the meeting's decision. A speaker's statement, a staff recommendation, a recap
of an earlier meeting's act, procedure, or a bare result with no subject is ranked low, so the
decision comes first when the meeting made one. A middle initial in a document sentence is kept
whole.

### An item's life on the desk

```mermaid
stateDiagram-v2
    [*] --> published: checks pass (auto-publish)
    [*] --> held: a story still fails (Did not run)
    [*] --> review: an episode fails, or a review-only run
    review --> published: Publish
    review --> held: Hold
    review --> killed: Kill
    held --> published: Publish
    held --> killed: Kill
    held --> review: Edit or Redraft
    published --> held: Unpublish
    published --> killed: Kill
    published --> review: Redraft (comes off the site)
    killed --> review: Edit or Redraft
    published --> published: Save (the edit goes out)
```

### Publish and deploy, to Pages and R2

```mermaid
flowchart LR
    D["desk: published items"] --> E["review export"]
    E --> B["build each new episode<br/>audio, assemble, media copies"]
    E --> ST["write each published story<br/>as a stand-alone file"]
    B --> S["site build<br/>--stills"]
    ST --> S
    S --> M{"Media file new or changed?<br/>R2 ETag is not its MD5"}
    M -->|yes| R2["wrangler r2 object put<br/>civiccast-brief-media"]
    M -->|no| SKIP["leave it in R2"]
    S --> PG["wrangler pages deploy<br/>civiccast-brief-city"]
    R2 --> LIVE["city site and media live"]
    PG --> LIVE
```

The live scripts in `ops/` do this upload-and-deploy step. `station deploy cloudflare` does the
same from the station, and `station deploy folder` copies the files to a web server instead.
`station publish` builds, deploys and then removes the media of withdrawn episodes. It and the
weekly run's publish step take turns through `publish.lock`, next to the city's `desk.db`.

### A cloud station with a Windows PC worker

```mermaid
sequenceDiagram
    participant S as Cloud station
    participant P as Windows PC worker
    participant Y as YouTube
    participant C as Cloudflare
    S->>S: weekly job: a YouTube meeting waits for captions
    loop every 5 minutes
        P->>S: what do you need? (token)
    end
    S-->>P: captions for video X
    P->>Y: fetch captions (home connection)
    P->>S: captions
    S->>S: job runs again, episode published
    S-->>P: audio for a script and engine
    P->>P: render the MP3 with that engine
    P->>S: audio
    S->>C: publish: site to Pages, media to R2
```

### Why it is built this way

- **Files between steps.** Each step reads and writes plain JSON and text in the meeting folder,
  so any step can be rerun, checked or replaced on its own.
- **Checks before people.** Claims are checked against the transcript and documents before an
  editor sees them, so the editor's time goes to what failed.
- **A static site.** The public site is plain files: cheap to host, fast, and nothing to attack.
- **Windows first.** Capture, voice and the desk run on an ordinary Windows PC. A cloud server is
  optional and takes only the parts that do not need a home connection or a local voice engine.

### AI agent and search access (non-technical summary)

CivicCast Brief welcomes helpful search and live-assistant tools on **already published** city pages
while keeping your editor desk private:

- Published city sites include `llms.txt`, `sitemap.xml`, RSS feeds, and a `robots.txt` file with a
  `Content-Signal` line that allows live answering (`ai-input=yes`) and keeps bulk AI model training
  **off by default** (`ai-train=no`).
- Automated setup tools can read `install-manifest.json` (version `1.2.0`) and run the read-only
  check `python -m civiccast_brief doctor --json` (on unreleased `main`) without changing any files
  or exposing saved keys.
- No AI agent can sign into the editor desk, publish or hold a story, or change city settings.
  See [Agent API & discovery guide](AGENT-API.md) for technical details.
