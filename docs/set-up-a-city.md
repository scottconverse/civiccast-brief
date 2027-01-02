# Set up a city

This guide takes one city from nothing to a built site. Each step names the command and the files it
writes. Run the commands from the repository folder with the project's Python
(`uv sync`, then `.venv\Scripts\python.exe`, shown below as `python`).

A city's Items page has these steps as a checklist, in the panel **Set up** *your city*, until they
are done: each tick comes from the files and run records in the city folder, so it is done when the
step really is. The panel disappears once every required step is done. A city that runs from its own
Windows task does not show it. The sections below are the same steps in order.

## Start here: the desk's Find page

One desk can hold several cities, each with its own city folder and items, and one sign-in: its
**Cities** page lists them and has an **Add a city** form. A new install starts that way; a desk set
up with one city before keeps working unchanged.

Most people set up a city in the editor desk, not with commands. Install the program (next
section), double-click `desk.cmd`, and open **Set up** from the Cities page. **Set up** walks
through the steps for one city or several: this computer, the cities, finding their sources,
checking them, rosters, and models and voices. Each step has Back and Next, and Next says what
still blocks it. The cities step takes one city per line (`City, ST` or
`City, ST, https://website`), so a county's towns can be pasted in at once.

The same work is on each city's own pages. **Sources > Find a city's sources** searches one city:
type its name and state (and its website, when you know it), press **Search**, tick the sources it
found and press **Add**. The **City** page holds the city's name, short web name, state and
contact emails. The commands further down do the same work from a terminal. They are the other
way, for scripts or for anyone who prefers a terminal.

`desk.cmd` opens your browser by itself, a few seconds after it starts, at `http://127.0.0.1:8765/`.
It keeps its window open for as long as the desk runs: closing that window stops the desk.

## Install

`install.ps1` sets up everything below except Chrome, Ollama (the first writing rung) and the
voice engine, for the signed-in user, with no administrator rights.

Download and run the signed `CivicCastBrief-Setup-1.2.0.exe` from
[the release](https://github.com/scottconverse/civiccast-brief/releases/tag/v1.2.0), then open
**CivicCast Brief desk** from the Start menu. For the script installer, unpack
`civiccast-brief-install-v1.2.0.zip` from the same release and double-click `install.cmd`.
Both installers download the version named in the release.

With no copy yet, run this in PowerShell instead (it installs the newest code on `main`):

```
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/scottconverse/civiccast-brief/main/install.ps1 | iex"
```

**Where it installs.** Run from a copy you already downloaded (a folder with `install.ps1` and
`pyproject.toml` together), the program installs inside that folder: the Python environment is its
`.venv` and `desk.cmd` is written there. Run with no copy (the one-line command above), it
downloads the code into `%LOCALAPPDATA%\CivicCastBrief\app` (`-AppDir` picks another folder),
replaces the code already there and keeps its `.venv`. Files you put in that folder yourself stay;
one that is in the way of the new code, a program file you changed, and an install by version 1.1.1 or older, is moved to a folder
named `app-before-<date>` beside it. The desk's own data, `desk.db` and the
`city` folder, is in `Documents\CivicCast Brief`. When ffmpeg is not installed by winget, the
script puts it in `%LOCALAPPDATA%\CivicCastBrief\ffmpeg`; yt-dlp goes to
`%USERPROFILE%\.civiccast-brief\record\runtimes\yt-dlp`.

The script installs uv (one fixed
version, checked against its SHA-256), the Python
packages (uv brings Python 3.12 when the machine has none), ffmpeg (with winget, or the gyan.dev
build checked against its SHA-256) and yt-dlp. It then checks for Chrome and for Ollama with the
writer model, lists what is still missing, and writes `desk.cmd`, which starts the editor desk
(see "Start here" above for how it behaves). TownRecord and the speech code are part of CivicCast
Brief, so nothing is installed for them. Add `-Diarize` for speaker diarization (large).

## What you need first

| Need | Used by | Notes |
|---|---|---|
| Python 3.12 and `uv` | everything | `uv sync` installs the project. |
| `ffmpeg` on PATH | audio, Granicus audio | |
| The `browser` extra (Playwright) | cities read in Chrome: Laserfiche WebLink and some city sites | `install.ps1` installs it. With a manual setup run `uv sync --extra browser`. Chrome itself must be installed. |
| Ollama at `127.0.0.1:11434` with the writer model | first writing rung (recap, script) | The default model is `deepseek-v4.1-flash:1214-cloud`. It runs in Ollama's cloud: sign in once with `ollama signin`, or its calls are refused. It is the first rung of the model ladder; without it the ladder goes on to Command Code, OpenCode Go and Claude. Pass `--model` to try another model first. |
| Command Code key file (optional) | the second DeepSeek rung | The key file is `%USERPROFILE%\.local\share\opencode\commandcode.key`, one line; `CIVICCAST_COMMANDCODE_KEY_FILE` can name another file. Without a key file that rung is skipped. |
| OpenCode Go key file (optional) | the third DeepSeek rung | The key file is `%USERPROFILE%\.local\share\opencode\opencodego.key`, one line; `CIVICCAST_OPENCODE_KEY_FILE` can name another file. Without a key file that rung is skipped. |
| Claude Code, signed in to a Claude subscription | the last rung and the weekly story (`article skill`) | The report-local-news skill runs the `claude` CLI, version 2.1.259 or later. `article skill --model` picks the CLI model or alias, tried first, then the rest of the ladder (without it the ladder starts at Ollama). |
| yt-dlp, installed by CivicCast Brief | YouTube capture | The installer sets it up. By hand, run `python -m civiccast_brief tools --test-video <URL>` once, with any public YouTube meeting video that has captions. It installs yt-dlp into `~/.civiccast-brief/record/runtimes/yt-dlp` and makes it active only after it fetches that video's captions. Not needed for a Granicus city. |
| The `diarize` extra and cached pyannote model | `--diarize` only | Prepare the model cache from the Windows account that runs the weekly job. Without diarization the run can still name speakers from the roll call and records. See [Speaker model cache](../ops/README.md#speaker-model-cache). |
| A voice engine | audio | Gemini TTS (a Google API key in `GEMINI_API_KEY` or Credential Manager `CivicCastBrief/gemini-api`), LFM3 through `llama-tts` on the PC, or Dia2 or Chatterbox on a separate Windows PC with an NVIDIA GPU, reached over ssh. The live weekly runs use Gemini first and LFM3 as the fallback; the plain `audio` command defaults to Dia2. Dia2 setup: [voice-bakeoff.md](voice-bakeoff.md#dia2-setup). |

## 1. Start the city folder

### Let the program find the sources

`city find` reads the city's website and asks the meeting platforms what they list. It uses no AI
model, only plain web requests. Give it the city's name and state, and its website when you know it
(otherwise it guesses addresses like `www.yourcitystate.gov`). When no guess works it says so: search
the web for the city's official website (Loveland, CO is `lovgov.org`, which no guess reaches) and
give that address as `--website` (the **City website** box in the desk):

```
python -m civiccast_brief city find --name "Your City" --state CO --website https://yourcity.gov/ --dry-run
```

It prints each source it can read, with the bodies (council, boards, commissions) the source lists
and how it was found. It also lists the platforms it found but cannot read yet (Legistar) so you
can add those by hand later. School boards and charter schools are usually not
linked from a city's site. Add each with `--also "Body name | address"`, where the address is the
page that links its agendas or its Google Drive folder:

```
python -m civiccast_brief city find --name Longmont --state CO --website https://longmontcolorado.gov/ --also "Board of Education | https://www.svvsd.org/about/board-of-education/board-meetings/2026-board-meetings/" --out cities/longmont
```

With `--out`, it writes `sources.json`, plus `city.json` and `roster.json` stubs when the folder has
none. It never overwrites a city.json or roster.json you already have. A source already in
sources.json gains only the bodies it lacked. The council and board members are not typed in: the weekly run fills each body's roster from the
meeting's own records (the roll call in the minutes, member lists on the agenda), keeps each
member's source, and the desk's Roster page shows who came from which record.

Then check that each body really reads:

```
python -m civiccast_brief city check --city cities/longmont
```

For each body, this reads the newest meeting the source lists (agenda, packet or minutes) and prints
its date and a line of its text, or why it could not. Add `--body "Water Board"` to check only some
bodies, and `--captions` to also read YouTube captions (slower; YouTube limits how fast you can ask).
It saves the result to `city-check.json` and exits with an error when any body was not read.

To fill the rosters before the first weekly run, `city rosters` writes each body's roster from its
PrimeGov member list or its own page:

```
python -m civiccast_brief city rosters --city cities/longmont
```

The desk has this check too: **Sources > Check all sources**, or **Check** on one source's row. It
reads each source once (without YouTube captions) and lists each body as READ, with the meeting's
date, title and document link, or NOT READ with the reason. Checking all sources saves
`city-check.json` as the command does; checking one source does not change that file. It can take
a minute, and the button says it is working until the result page opens.

If one body uses CivicClerk for its documents and another configured source for its recording,
list that body under both `bodies` and `documents_only_bodies` in the CivicClerk entry in
`sources.json`. The weekly run uses the portal's documents for that body and keeps the
recording from its configured video source. Superior Historical Commission uses this setting.

A body's name matches a show or video title that leaves off the city's name (from `city.json`) and a
trailing "Meeting": `LOVELAND CITY COUNCIL MEETING` finds "City Council Meeting November 4, 2026".
On the desk's Sources page, **Show recent titles** lists the body names a Cablecast host's shows use.

The editor desk has the same search under **Sources > Find a city's sources**. It shows what it
found with a checkbox for each source, and saves only the sources you leave checked. A YouTube
channel it spotted but did not offer (none of its newest titles names a body) has an **Add anyway**
button: type the bodies the channel covers and it is added like any other source.

### Or set the folder up by hand

Find where the city puts its meeting videos.

- **YouTube.** Each meeting is a video whose title holds the meeting date.
- **Granicus.** The meeting list is at `https://<host>/ViewPublisher.php?view_id=<n>`. Open it in a
  browser and note the host and the `view_id`. When the city keeps captions for a clip
  (`https://<host>/videos/<clip>/captions.vtt` has text), those are the transcript. Some Granicus
  cities keep none; then CivicCast Brief transcribes the clip's audio on this computer.

The city's video platform is never guessed. Say it with `--platform` (`youtube`, `granicus`,
`cablecast` or `none`), or let `setup` take the one it finds (`--granicus`, `--cablecast`, or a
`sources.json` already in the folder). When none or more than one is found, `setup` asks you at a
terminal, and stops with a message when there is no terminal to ask on.

Then run, for a YouTube city:

```
python -m civiccast_brief setup cities/yourcity --slug yourcity --name "Your City" --state "Your State" --platform youtube --contact-email corrections@example.org --podcast-email podcast@example.org --roster-page https://yourcity.gov/council
```

`--state` takes the full name or the two-letter code (`CO`); the folder stores the full name.

The `podcast` settings in `city.json` (category, language, the email Spotify writes to, show art) are
explained in [List a city show on Apple Podcasts and Spotify](podcast-directories.md).

For a Granicus city, use `--granicus yourcity.granicus.com --view-id 2` (instead of
`--platform youtube`); for a Cablecast city, `--cablecast reflect-yourcity.cablecast.tv`. Use `--body` when the
meetings are not a "City Council" (for example `--body "Board of Supervisors"`).

This writes two files and never overwrites one that is already there:

- `cities/yourcity/city.json`: the site, podcast and capture settings. Edit the `about` text, the
  host names and the podcast description here.
- `cities/yourcity/roster.json`: the council roster, with no members yet.

### Add the city's sources

Open the editor desk on the city folder (see step 5 for the command) and go to **Sources**. Add each
place the city's meetings come from, with the bodies (council, boards) it covers:

| Kind | What to enter | Example |
|---|---|---|
| PrimeGov portal | the portal's home address | `https://longmont.primegov.com` |
| YouTube channel | the channel id (`UC` and 22 more letters, digits, `-` or `_`), or the channel's address or `@handle` | `UCH5_wkpLrKYb1JuUk6-UdNg`, `https://www.youtube.com/@CityofLoveland` |
| Granicus video archive | the host and the `view_id` number | `yourcity.granicus.com`, `2` |
| Web page of meeting documents | the page that links the agendas, packets or minutes; optionally the path its meeting pages start with | `https://www.svcmontessori.org/board-meetings`; `/boardmeetings/` |
| Google Drive folder | the public folder's address or id | `https://drive.google.com/drive/folders/15YuyqNfAkNPcbaoT8r6SSedKGyZ6Box2` |
| CivicWeb portal | the portal's address or its tenant, the part before `.civicweb.net` | `https://yourtown.civicweb.net` |
| Cablecast video archive | the archive's host, `<name>.cablecast.tv` (an `https://` address is cut down to its host) | `reflect-cityofloveland-co.cablecast.tv` |
| CivicClerk portal | the tenant, the part before `.portal.civicclerk.com`, or the portal address | `erieco`, `https://erieco.portal.civicclerk.com` |
| eScribe meetings site | the tenant, the part after `pub-` and before `.escribemeetings.com`, or the site address | `bouldercounty`, `https://pub-bouldercounty.escribemeetings.com` |
| Vimeo account | the public account name, the part after `vimeo.com/` | `svvsd` |
| CivicPlus Agenda Center or Archive Center | the site's host, or the center's page address | `www.townoflyons.com` |
| Laserfiche WebLink folder | the folder's address (read in Chrome) | `https://records.example.gov/WebLink/Browse.aspx?id=123` |

A CivicClerk or eScribe source reads both the meeting's documents and its video: the public API
or calendar lists the meetings, and its media endpoint gives a direct MP4 (and, for eScribe, the
`.vtt` caption file beside it). A CivicClerk event category or an eScribe meeting type names the
body. A Vimeo account supplies video only, and is added by hand in `sources.json` (the desk does
not have a field for one yet): a line like
`{"id": "vimeo:svvsd", "kind": "vimeo", "tenant": "svvsd", "bodies": ["Board of Education"]}`.

The St. Vrain Vimeo account and the Boulder Valley School District YouTube channel use the
district's board name and recording destination in new captions-based stories and episodes.
Register the official account or channel ID even when a city site carries the district's meetings.

If a YouTube upload names the wrong meeting date and the matching CivicWeb record has been checked,
add a `meeting_corrections` entry to that channel in `sources.json`. Record the `video_id`, meeting
`date` in `YYYY-MM-DD` format, corrected `title`, `civicweb_tenant` and numeric
`civicweb_meeting_id`. CivicCast keeps the video as the meeting's identity and uses the confirmed
date, title and public documents from that docket.

### Captions or transcription

A transcript comes from the source's own caption file when it publishes one: CivicClerk's
closed-caption URL, eScribe's iSiLive `.vtt`, or a Vimeo text track. That file is downloaded into
the meeting's `raw/` folder and parsed like any other WebVTT.

A source that lists media but no captions is transcribed on your machine instead: the audio is
fetched with ffmpeg and the local speech program turns it into caption lines. Erie and Superior's
CivicClerk MP4s have no caption file and take this path. No hosted model is called. A meeting with
neither captions nor media is listed with the reason and not run.

If local Whistle transcription is interrupted, retry the meeting with its existing work folder.
Whistle resumes completed audio windows when the audio, language, model and runtime match the
saved checkpoint. Keep the work folder until a complete transcript is present.

When a dated board agenda prints a member list with offices, the weekly run uses that list for
the sitting's recap, podcast and article. The city's saved roster remains available for other
meetings, and the sitting keeps the links and printed lines for its member list.

A Cablecast source reads the archive's list of the newest 200 shows that have a video. A body's
meeting is the newest show dated today or earlier whose title names the body (a title may leave off
the city's name and "Meeting", see below); the captions are read when the meeting is run. Find
offers a Cablecast archive that the city's own pages link, with the bodies its show titles name.

A web page source reads the newest dated document it links. When the page links one page per
meeting instead (a school district's board calendar, for example), give the path those pages start
with, and the program opens the newest one and reads the documents on it. A Drive folder source
looks through the folder and its subfolders for the newest agenda.

For a YouTube channel you can paste the id, a `youtube.com/channel/UC...` link, a
`youtube.com/@Handle` link or a bare `@Handle`, or a `youtube.com/user/Name` or `youtube.com/c/Name`
link. A handle or name is turned into the id with one read of the channel's public page (no API key,
no sign-in) and the id is what is saved. If that page cannot be read, the screen says so; paste the
id instead, which YouTube shows under About > Share channel > Copy channel ID.

The screen checks each field, names the one that is wrong, and keeps what you typed. Each source can be edited or removed later. The desk saves them to
`cities/yourcity/sources.json`:

```json
{
  "format": 1,
  "sources": [
    {"id": "primegov:longmont.primegov.com", "kind": "primegov",
     "url": "https://longmont.primegov.com", "bodies": ["City Council"]},
    {"id": "youtube:UCH5_wkpLrKYb1JuUk6-UdNg", "kind": "youtube",
     "channel_id": "UCH5_wkpLrKYb1JuUk6-UdNg", "bodies": ["City Council"]},
    {"id": "granicus:yourcity.granicus.com/2", "kind": "granicus",
     "host": "yourcity.granicus.com", "view_id": "2", "bodies": ["City Council"]}
  ]
}
```

### Pick the models

Go to **Models** in the desk. Each task (recap, judge, article, script, roundup)
has a default pick, and any body can use a different one. Every model step tries a ladder in
this order:

1. Ollama, `deepseek-v4.1-flash:1214-cloud`
2. Command Code, `deepseek/deepseek-v4.1-flash` (its key file is
   `%USERPROFILE%\.local\share\opencode\commandcode.key`, or the file named by
   `CIVICCAST_COMMANDCODE_KEY_FILE`)
3. OpenCode Go, `deepseek-v4.1-flash` (its key file is
   `%USERPROFILE%\.local\share\opencode\opencodego.key`, or the file named by
   `CIVICCAST_OPENCODE_KEY_FILE`)
4. Claude: `claude-opus-5-6` for the story (tasks article and roundup) and every task of City
   Council; `claude-sonnet-5-6` for recap, judge and script of every other body.

A rung is out when its call fails for any reason: a usage limit or its credits are spent (429,
402 or the known phrases), is signed out (401, 403 or the known phrases), has no key, cannot be
reached or has another transport error, answers with any HTTP error status (including 404), or
times out. The only things that do not go to the next rung are an answer cut off at the output cap
and a call that succeeded with an empty or bad answer. A rung out on a usage limit is skipped for
a while (Claude until its reset time, at most 6 hours, or an hour when it names none; the DeepSeek
providers for 15 minutes), then tried again. A rung that timed out once is skipped for 30 minutes.
Each step down logs one line with `fallback_from` and `reason`, and the receipt names the provider
and model that really answered. After a sign-out, the next step tries Claude again; run
`claude auth login` to sign back in. When every rung is out, the one error names each rung and its
reason, and a meeting is not called incomplete nor a story unsupported for it.

With no `models.json`, the ladder is the pick and every step starts at Ollama. The desk saves
picks to `cities/yourcity/models.json`; a pick in the file is tried first, then the rest of the
ladder:

```json
{
  "format": 1,
  "tasks": {
    "recap":   {"default": "ollama:deepseek-v4.1-flash:1214-cloud", "bodies": {}},
    "judge":   {"default": "ollama:deepseek-v4.1-flash:1214-cloud", "bodies": {}},
    "article": {"default": "ollama:deepseek-v4.1-flash:1214-cloud", "bodies": {}},
    "script":  {"default": "ollama:deepseek-v4.1-flash:1214-cloud", "bodies": {}},
    "roundup": {"default": "ollama:deepseek-v4.1-flash:1214-cloud", "bodies": {}}
  }
}
```

A pick is `provider:model`; providers are `ollama`, `commandcode`, `opencode` and `claude`.
`claude:<model>` runs `claude -p` on your Claude subscription (signed in with `claude` or
`claude setup-token`; no API key: CivicCast Brief removes any `ANTHROPIC_API_KEY` from the
`claude` process). `ollama:<model>` runs through Ollama. `commandcode:<model>` runs Command
Code's OpenAI-compatible DeepSeek endpoint with the key from its file. `opencode:<model>` runs
OpenCode Go's OpenAI-compatible DeepSeek endpoint with the key from its file. Code gets a writer
for a task with `civiccast_brief.models.complete_for(city_dir, task, body)`, which returns a
function that takes a prompt and returns the text and a receipt (provider, model, seconds).

The model check (the second reader), which reads each finished story and audio script against
the record, uses the same ladder for task `judge`, not a models.json pick: Ollama first, then
Command Code, then OpenCode Go, then Claude (Opus 5.6 for City Council, Sonnet 5.6 for other
bodies). The story agent (`article skill`) uses the same ladder too: the `claude` CLI pointed at
Ollama, then at Command Code, then at OpenCode Go, then Claude. The Claude sign-in token goes
only to the Claude run, and the Command Code and OpenCode Go keys only to their own runs.

## 2. The roster fills itself from the records

You do not type the council or a board in. For each meeting, the weekly run reads the members from
that meeting's own records (the roll call in the minutes in the packet, a member list on the agenda)
and adds them to the body's roster file (`roster.json`, or `rosters/<body>.json`) before any speaker
is named. Each member keeps where a record printed them: the document and page, the line, and the
meeting date. A member already in the file is never changed or removed; a name no record prints in
full is not added; and when no record lists the members, the run says "no member list found in the
records" and leaves the roster as it is. The desk's **Roster** page shows each member and the record
they came from.

A member line in the file looks like this (`seen` and `records` are added by the run):

```json
{"name": "Jane Doe", "first": "Jane", "last": "Doe", "role": "Mayor"}
```

The roster is the only list of speaker names. A line gets a name in three ways:

- the member answered the roll call;
- the chair gave them the floor ("Council member Crist?"), matched to a roster name even when the
  captions mishear it a little; a name that is only mentioned ("I agree with council member Crist")
  names no one;
- with `--diarize`, the line is in the same voice as that member's other named turns;
- with `--diarize`, the line is in the chair's voice and the room answers to that voice as
  "Mayor": at least 3 times another voice says "Mayor" (not "Mayor Pro Tem") and the chair's voice
  speaks next, within 10 seconds, and at least 80 percent of those addresses are not to a pro tem.
  The line then gets the roster's mayor. When the pro tem chairs, the chair's lines stay unknown.

A self-introduction names a voice only when the meeting's own documents print that name: the
agenda, or the packet and minutes pages in `documents.json` (the weekly run fetches them before
the recap; a single run takes `--documents`). Three forms count, in the voice's own lines: "My
name is Morgan Lundy", "I'm Kristin Cote" or "I am Lance Smith", and a name right after a
greeting at the podium ("Good evening, council. Josh Sherman,"). The name must be two or more
words and match the printed words exactly, apart from case; "Nathan Jones" is not "Nathan
Jones-Meyer". The chair's voice, a voice the roll call or a recognition named, a roster member's
name, and a voice that gives two different names are never named this way. A name someone else
says ("invite Jen Uten to the podium") never names a voice. Each introduction is listed under
`introductions` in `speakers.json` with where its name is printed, or why it was not used. No
role is shown for these people. Names not printed stay unknown: the captioner spells visitors'
names ("Espanzoriz", "Jack Bestl"), and a sound match is not trusted ("Morgan Lundy" matched
Jake Marsing at 0.96).

Every other line stays "unknown" for the producer to name. On five Longmont council meetings in
November 2026 this named 22 to 33 percent of caption lines (before, about one line a meeting). A
hand-check of 50 lines found one or two likely wrong. That check read the captions; it was not
checked against the audio. `src/civiccast_brief/meeting/rosters/`
has two filled-in examples (Longmont and Oakland).

## 3. Run one meeting

```
python -m civiccast_brief.meeting run <video id or clip id> --city cities/yourcity --out runs/2026-11-03
```

Add `--agenda agenda.txt` when you have the official agenda as text (its first line is
`Source: <url>`); claims that use a board or street name not in the agenda or roster are dropped.
Add `--diarize` to label caption lines by voice.

The run writes `transcript.json`, `speakers.json`, `recap.json`, `verify-report.json` and
`summary.json`. Every recap claim carries a quote that appears word for word in the transcript, with
its time.

The desk's **Weekly job** page also has **Test one meeting**, which runs
`python -m civiccast_brief.weekly run ... --limit 1 --review-only` for the newest meeting, so one
real meeting goes through captions, recap and story before you turn on the weekly
schedule. Everything it makes waits in Items for review, even if it passes its checks; nothing is
published, and the website is not built or deployed.

For one completed public YouTube meeting whose captions and transcript panel are unavailable,
you can use the local Whistle speech engine to recover the meeting:

```powershell
$env:CIVICCAST_BROWSER_HEADLESS = '1'
python -m civiccast_brief.weekly run --city cities/yourcity --work runs/weekly --db desk.db `
  --first 2026-12-01 --last 2026-12-01 --transcribe-youtube ABCDEFGHIJK --review-only
```

Use that city's regular work folder and desk database to resume its existing meeting. `--review-only`
stages the story for the desk (and the episode, with `--audio`). Add the city's normal `--diarize` flag if its local voice
model is set up. The command processes the named meeting alone. To
run only the meeting pipeline, use `civiccast_brief.meeting run` with the same video ID and the flag
`--transcribe-youtube`. It keeps the YouTube watch link and timed citations, and records that the
transcript came from local speech recognition.

You need this command only when you do not want to wait. The normal weekly run waits 7 days from the
day the video was posted. If YouTube then still has no captions and no transcript for it, the run transcribes
the recording on your machine by itself. A bot check or another failed read is not "no captions" and
starts no transcription. A run with `--worker` does not transcribe YouTube videos.

## 4. Write and check the script

```
python -m civiccast_brief.script write --recap runs/2026-11-03/recap.json --out runs/2026-11-03/script.txt
```

`write` also saves `script.json` and runs the check that the script adds no new claims. Then the
second reader reads every line against the meeting's record, or against the story with `--story`; its findings are in `script-check.json`.
Give `--city cities/yourcity` so the check has the rosters. Exit 1 means the check failed. Exit 4
means a line could not be checked, because the checking model did not answer: run `script check`
again later. After exit 1, write again with the report as feedback, or drop the failing lines:

```
python -m civiccast_brief.script check --recap runs/2026-11-03/recap.json --script runs/2026-11-03/script.json --report feedback.txt
python -m civiccast_brief.script write --recap runs/2026-11-03/recap.json --out runs/2026-11-03/script.txt --feedback feedback.txt
python -m civiccast_brief.script repair --recap runs/2026-11-03/recap.json --script runs/2026-11-03/script.json --out runs/2026-11-03/script-final.txt
```

For a script made from the finished story, as the weekly run does it, first put the story on the desk
(`article stage`, below). Then add `--story runs/2026-11-03/article.json --db review.db` to `write`,
`check` and `repair`, and the same `--story` to `episode stage`.

For a weekly roundup, combine the week's recaps first, then write from the combined recap:

```
python -m civiccast_brief.script roundup --recap runs/a/recap.json --recap runs/b/recap.json --out runs/week/recap.json
```

Give the roundup a written title. `title` saves `title.json` next to the recap when a title passes
the same check; with no passing title it exits 1 and the episode keeps its dated title:

```
python -m civiccast_brief.article title --recap runs/week/recap.json --city cities/yourcity
```

### Write the news story

```
python -m civiccast_brief.article write --recap runs/2026-11-03/recap.json --city cities/yourcity --out runs/2026-11-03/article
```

The story has a headline, dek, sections, votes and quotes. Every paragraph, vote and quote cites
recap claims, so each links to its moment in the video. The writer also sees the captions said
around each claim, so the story can name the item and who spoke. The check refuses any number or
name that is not in the cited claims, those captions or the meeting header. A failing draft is
written once more with the report; a part that still fails is dropped. Exit 1 means the saved story
still fails (for example its headline). It saves `article.json` and `article.md` to read.

The weekly run writes the story a second way, the TownReporter way: it runs the vendored
report-local-news skill in its own folder with the record supplied, then checks the draft claim by
claim. A name prints only when the roster or the documents hold it. The second reader then reads the
headline, the line under it and every sentence against the captions, document pages and votes. A story
with a fault is written once more; what still fails is cut, or the story is held:

```
python -m civiccast_brief.article skill --recap runs/2026-11-03/recap.json --city cities/yourcity --out runs/2026-11-03/article
```

A roundup's story is built from the week's meeting stories:

```
python -m civiccast_brief.article from-stories --recap runs/week/recap.json --story runs/a/article.json --story runs/b/article.json --out runs/week/article
```

## 5. Review and publish on the editor desk

```
python -m civiccast_brief.episode stage --db review.db --meeting runs/2026-11-03 --script runs/2026-11-03/script.json
python -m civiccast_brief.article stage --db review.db --recap runs/2026-11-03/recap.json --article runs/2026-11-03/article.json --city cities/yourcity
python -m civiccast_brief.review serve --db review.db --city cities/yourcity
```

`article stage` checks the story again and adds it as an article item with the result. Every item
that passes its checks is published at once, for every body. An item that fails waits in review and is
never published by itself. In a weekly run, a story that still fails after its repairs is held as
**Did not run** instead.

The editor desk runs at `http://127.0.0.1:8765` (`--port` picks another). `--city` turns on the
Sources and Models pages; without it the desk only reviews items.

An item is an **episode** (speakers, recap, podcast script) or an **article** (headline, dek and
sections of paragraphs, each with its citations; votes, quotes and topics come from the writer and
are not edited on the desk). Each item is in one state:

| State | Meaning | Exported |
|---|---|---|
| review | waiting for the editor | no |
| held | set aside | no |
| killed | will not run until it is edited or redrafted | no |
| published | ready to go out | yes |

A desk started with `--cities` opens on **Today**: the stories of every city that wait for you, each
with the reason it stopped. **Held**, **Killed** and **Published** list the rest. A desk started with
`--city`, as above, opens on that city's **Items** page:

- **Waiting for you** and **Held** are at the top, and **What went out** lists the published items.
- **Control room**, which you open with a click, has **Problems** (a failed weekly run, items that
  failed their checks, items still in review) and the last run, the next run and a queued publish.
- **All items** is a table with a tab for each state.

The [user manual](user-manual.md#3-editors) describes the lists and their buttons. The buttons on an
item page:

- **Save** keeps your edits. A published item stays published, so the change goes out; any other
  item goes back to review.
- **Publish** puts the item out with its exact saved text, also when it failed its checks. A killed
  item cannot be published until it is edited or redrafted.
- **Unpublish** (published items) holds the item and takes it off the site.
- **Hold** and **Kill** keep an item out of the export. Kill also takes a published item off the site.
- When the city has a website set up, Publish, Unpublish, Kill, and Save or Redraft on a published item rebuild
  and deploy the site about half a minute later, and the item says when that worked. Without one,
  the change goes out with the next weekly run. On Cloudflare, the address of a page that was taken off
  then goes to the home page (an episode's to its story, when that is on the site), so an old copy kept by Cloudflare is not shown. That ends when the item is
  published again.
- **Redraft** sends your note and the current draft to the writer (the city's model pick for that
  body) and puts the new draft in review. A published item goes back to review too, and comes off the
  site until you publish the new draft. It runs the same checks as the weekly run: one rewrite
  with the check report, then anything still unsupported is cut. The writer works from the
  meeting's folder in the weekly run, so start the desk with that folder:
  `python -m civiccast_brief.review serve --db desk.db --city cities/yourcity --work runs/weekly`.
  Without `--work` the button says that no writer is connected. A model call takes a few minutes;
  the button shows that it is working. After an episode redraft, press **Regenerate audio**.
- **Regenerate audio** (episodes only) records a request for new audio for the current text.

Each button shows what it is doing while it works, and each page says what happened. The item's
history lists every action.

**Auto-publish.** It is always on. The weekly run stages items with
`civiccast_brief.review.desk.stage_item(db, kind=..., meeting_id=..., title=..., meeting_date=...,
body=..., checks_passed=...)`, which publishes an item that passed its checks at once.

Then export the published items:

```
python -m civiccast_brief.review export --db review.db --out exported
```

The export writes only published items whose text is unchanged since publishing, and removes items
that were pulled back. Each item gets `item.json`, plus `recap.txt` and `script.txt` for an episode
or `article.json` for an article.

**An older review.db.** The first time the desk opens a database from the old producer screen, it
moves the items over: approved items become published (their approval still matches their text),
drafts go to review, and rejected items are killed. Keep a copy of the file before the first run.

## 6. Make the audio

```
python -m civiccast_brief.audio runs/2026-11-03/script.txt --out runs/2026-11-03/audio
```

The default voice is Dia2 (`dia2`). Name another engine with `--engine gemini`, `--engine lfm3`
or `--engine chatterbox`, and add `--fallback-engine NAME` to retry with another engine if the
first fails. The live weekly scripts use `--audio-engine gemini --audio-fallback-engine lfm3`.
Gemini needs a Google API key; LFM3 needs `llama-tts` and the LFM3 model files on the PC; Dia2 and
Chatterbox need the GPU PC.

This writes `episode.mp3` (at -18 LUFS, under -1.5 dBTP), `chapters.json` and `transcript.vtt`.

### Choose the voices on the desk

The desk's **Voices** page picks the engine, the engine to retry with (or **None**) and each
host's voice. It saves `voices.json` in the city folder:

```json
{
  "engine": "gemini",
  "fallback_engine": "lfm3",
  "audio": {"gemini": {"voice_s1": "Bodi", "voice_s2": "Sola"}}
}
```

The `audio` part uses the keys the audio command's `--config` file takes; the page writes only the
voices changed from the code default. The weekly run uses the file only when it is given it:

```
python -m civiccast_brief.weekly run --city cities/yourcity ... --voices cities/yourcity/voices.json
```

Its `engine` and `fallback_engine` fill in for `--audio-engine` and `--audio-fallback-engine` when
those flags are not given (the flags win), and its `audio` part is written to the work folder's
`audio-config.json` and passed to the audio command as `--config`. Without `--voices`, the audio
step is exactly as before.

## 7. Build the site

Turn each exported item into a site episode, saved in the city folder:

```
python -m civiccast_brief.episode assemble --item exported/<item> --meeting runs/2026-11-03 --script runs/2026-11-03/script.json --audio runs/2026-11-03/audio --media-base-url https://media.example.org --city yourcity --published 2026-11-04T09:00:00-07:00 --out cities/yourcity/2026-11-03.json
python -m civiccast_brief.site build --episodes cities/yourcity --out site --base-url https://yourcity.example.org
```

Add `--article exported/<article item>` to put the published story on the episode page.
`assemble` refuses an item whose recap or script changed after publishing, and a story that is
not published, is for another meeting, or fails the check after desk edits. The site build reads
`city.json` and every episode JSON in the folder (not `roster.json`) and publishes only approved
episodes. Upload `site/` to the static host and the MP3s to the media address.

The site build reads `city.json` from the episodes folder, so the weekly run copies the city
folder's `city.json` into the episodes folder before it builds. An edit to the city settings
reaches the site on the next run or publish; there is no second copy to keep in step.

Optional `city.json` settings for the site:

- `apple_podcasts_url`, `spotify_url`: https addresses of the show once it is listed. The Apple and
  Spotify buttons on the front page and the podcast page appear only when these are set.
- `email_signup`: `true` shows the sign-up form and the "By email" band. Needs `signup_url`
  (see `docs/email-signup.md`).
- `desk_url`: the https address of the editor desk, for example `https://desk.example.org/desk`
  for a station. Every page's footer then links to the desk's sign-in page as "Editor sign-in".

An episode can carry an `article` (headline, dek, sections, votes, quotes, topics). Every paragraph
cites claims from `recap.claims` by position. Without an article the episode page shows the claim
list. Pages: front page, story pages, `/boards/`, `/topics/`, `/archive/` (by month), `/podcast/`,
`/search/`, `/about/`, `/how-this-is-made/`, a 404 page, `sitemap.xml` and `robots.txt`. Every
story card gets a picture: a frame from the meeting's own media at the lead cited moment, or an
original topic graphic. `site build --stills` takes those frames.

Every page loads the Cloudflare Web Analytics beacon (no cookies). The About page and footer say so.

## 8. List the city on the home page

Add the city to `src/civiccast_brief/site/home_cities.json` with `"live": true` once its site is up,
then build and deploy the home page (Pages project `civiccast-brief-home`):

```
python -m civiccast_brief.site home --count-live --out home
cd worker/signup && npx wrangler pages deploy ../../home --project-name civiccast-brief-home
```

Only cities with `"live": true` are listed. Use `wrangler pages deploy`: other upload tools skip
the `_headers` file that keeps Cloudflare from changing the pages.

`--count-live` reads each live city's public list of pages
(`https://<city>.civiccastbrief.org/sitemap.xml`) and writes its note ("11 meetings since
Sept. 22"). Each meeting page is counted once, with audio or with a story alone, and weekly
roundups are not counted. A list that cannot be read or holds no meetings keeps that city's typed
note in `home_cities.json`, with a line on stderr saying so.
Without the flag the page is built exactly as before. `ops/live-check.ps1` runs the check that
each city's newest run reached its site, then builds and deploys this page only when it changed;
see [../ops/README.md](../ops/README.md).

## 9. Run every week

Steps 3 to 7 run by themselves with one command. It reads the city's `sources.json`, finds the
meetings of the last `--days` days (7 by default; the live scripts use 14) and runs each one that
is new:

```
python -m civiccast_brief.weekly run --city cities/yourcity --work runs/weekly --db review.db --days 14 --episodes site-in --media media --site-out site --base-url https://yourcity.example.org --media-base-url https://media.example.org --audio-engine gemini --audio-fallback-engine lfm3
```

For each meeting, in date order:

1. the portal's packet and minutes are saved as `documents.json`, and its HTML agenda as
   `agenda.txt`;
2. the body's roster is filled from that meeting's own records;
3. `meeting run` makes the transcript, speakers and recap;
4. `article skill` writes the story and `article stage` puts it on the desk, published at once when
   its checks passed;
5. with `--audio`, `script write` writes the script from the published story. When the check fails, it writes
   once more with the check report, and then `script repair` drops the lines that fail. The story is
   published also when the script fails. A story that is held, killed or waiting in review gets no podcast;
6. with `--audio`, the episode goes on the editor desk, published at once when its checks passed.

Podcasts are off: without `--audio`, steps 5 and 6 are left out and a meeting is done when its story is.
A done meeting is not run again, so turning `--audio` on later makes episodes for new meetings only.
For an older one, use `--redo VIDEO_ID --audio`, which writes its story again too. Episodes already
published stay on the site.

Weekly roundups are off, and the log says `roundup: off`. With `--audio --roundups`, and two or more meetings
done in the week, a roundup follows: a combined recap, its script, a written title (when one passes
the check), a story built from the week's stories, and its episode on the desk. That run also tries
earlier failed roundups again. Roundups that are already published stay on the site.

Then the desk is exported, and every published episode that is not built yet gets its audio, its
episode JSON (with the published story of the same meeting) and its media files, named after the
episode. Each published story is also written as a stand-alone story file, so it is on the site
whether or not its meeting has an episode. Last, the site is built into `--site-out`. Leave out
all five site settings to stop after the desk.

**Which meetings run.** A portal meeting needs a video: its own recording or a YouTube link. A channel
video needs a title that reads as a meeting and names one of the source's bodies. The same video from two sources is
one meeting, with the portal's agenda. A meeting with no video, a cancelled one, or one whose body
no source covers is listed with the reason and not run.

**Rosters.** Each body needs a roster: `rosters/<body>.json` in the city folder (for example
`rosters/planning-and-zoning-commission.json`), or `roster.json` when its `body` is that body. A
meeting with no roster fails with a message that names the file to add.

**Reruns.** `weekly-state.json` in the work folder records each meeting's progress. Keep this file
with the rest of the run. Use the same city, date window, work folder and desk database to retry.
A meeting that failed, is still waiting, or was cut off by the time budget is tried again by later
runs: in every run while its date is in the run's window, and after that only until 21 days from the
run that first left it unfinished, while it has had fewer than 3 attempts. Then the log says `GAVE UP`, with the last problem and
the video's link. When a city posts one meeting as several videos, only one of them is run; the
others, and a brief written from that day's documents, are settled once a video is done. If the
state file cannot be read, the run stops and leaves it as it is: put back a good copy.
A recap window that gets an empty answer retries once. If it still gets no answer, the next run
retries that window and reuses the successful windows for the same model.

**Read the result.** Exit 1 means a source, meeting or site-build step reported an error. Read
the named source or meeting and its report. A run can also contain lines for meetings that were
already done, deferred by the time budget, or skipped for a stated reason. After a local site
build, check the site's episode list and feed. On a hosted site, also verify the deployment and
fetch the public feed and the new audio.

**A site that blocks the reader.** When a source answers with a challenge page, the log has a
`partial source problem:` line and the run does not fail for it. In the third week in a row that the
same source is blocked, the line is `source problem:` and the run exits 1. Several runs in one week
count once, and a week in which the source answers, or in which no run was blocked, starts the count again. Any other source problem
fails the run at once.

**Time budget.** `--time-budget-hours HOURS` sets how long a run may keep starting new meetings
(default 6; `0` means no budget). Once the budget has passed, each meeting left is listed with a
"not started" line and runs next time; the site build still runs. When the Windows
scheduled task that started the run has ended, the run starts nothing more, saves its state and
skips the rest. It checks before each meeting and before the site build, so a
meeting already in progress finishes first.

**One Claude run at a time.** On one PC, weekly runs take turns for `claude -p`: the batch weekly
run sets `CIVICCAST_CLAUDE_TURNS=1`, so two cities' runs wait for each other, and the waiting run
prints `claude: waiting for another Claude run on this PC to finish`. Desk buttons and the sign-in
check do not wait. A Claude run that hangs is stopped at its time limit (45 minutes for a story, 30
for other calls), which ends its turn and fails that meeting only.

**Documents.** The run reads the video captions, the agenda and, for a PrimeGov meeting, the
packet and the minutes (the published minutes, or the draft minutes in the next regular session's
packet). Their pages are saved in `documents.json`, and a story may cite a page. A packet or
minutes that is not there is noted in the report, not a failure.

**Schedule it.** To run it every week, add a scheduled task that runs the command, for example on
Windows:

```
schtasks /Create /TN "CivicCast Brief weekly" /SC WEEKLY /D TUE /ST 06:00 /TR "C:\path\to\python.exe -m civiccast_brief.weekly run --city ... (the rest of the command)"
```

The editor desk started with `--city` also has a **Weekly job** page that sets this schedule from
a form, saved in `weekly.json` in the city folder; **Run now** runs the job immediately. The desk's
job finds the week's meetings and writes each brief. In an automatic run, items that pass their
checks publish on the desk. A failed publication check is a run failure to investigate in the
meeting's report and the desk item. **Test one meeting** explicitly keeps its items in review.
When the city has a website set up (the wizard's **Website** step, saved in `site.json`), the desk
builds and deploys the site after the job. Without one, the job stops at the desk.

## 10. A cloud station with a Windows PC worker

A station on a cloud server cannot do two of the weekly steps: YouTube asks a data-center address
to sign in before it hands over captions, and the server has no voice engine set up. A Windows PC
on a home connection does those two steps, and the cloud station does the rest.

**On the cloud station.** Add a `"worker"` folder to `station.json`, and give the job and publish
commands the same folder as `--worker`:

```
{
  "db": "desk.db",
  "city": "cities/yourcity",
  "schedule": {"day": "monday", "time": "06:00", "timezone": "America/Denver"},
  "worker": "worker",
  "job": [["{python}", "-m", "civiccast_brief.weekly", "run", "--worker", "worker", "--city", "cities/yourcity", "..."]],
  "publish": [["{python}", "-m", "civiccast_brief.weekly", "publish", "--worker", "worker", "--city", "cities/yourcity", "..."]]
}
```

Then:

- a YouTube meeting waits for its captions. The run reports "waiting for its captions from the PC
  worker", which is not a failure;
- a published episode waits for its audio in the same way;
- `--diarize` cannot be used with `--worker`, because it needs the meeting's audio.

Meetings from Granicus or Cablecast portals do not wait. The station fetches their captions itself.

**The token.** The station and the PC share one token. Make a long random one and set it on both
machines, either as the environment variable `CIVICCAST_WORKER_TOKEN` or, on Windows, as a
credential:

```
cmdkey /generic:CivicCastBrief/worker-token /user:worker /pass:YOUR-TOKEN
```

The station will not start with a `"worker"` folder and no token.

**On the PC.** Run the worker with the station's address:

```
python -m civiccast_brief.station worker --station https://desk.example.org
```

The desk answers only to `127.0.0.1` and `localhost`. When the web server in front of a station sends
the desk's own name on, set the environment variable `CIVICCAST_DESK_HOSTS` to that name on the
station (`desk.example.org`; several with commas). The worker does not need it.

Every 5 minutes it asks the station what it needs. It fetches each video's captions with yt-dlp,
or reads the transcript panel in Chrome, and makes each episode's audio with the voice engine
named in the request. Then it sends the files back.

- When captions arrive, the station starts the weekly job again.
- When audio arrives, the station queues a publish.

Options:

- `--once` checks one time and stops. The exit code is 1 when a job failed.
- `--every N` sets the seconds between checks.
- `--work DIR` sets where the PC keeps its files (by default `~/.civiccast-brief/worker`).

To start it with Windows, add a scheduled task "At log on" that runs the command.

To run the station on Hostinger instead of Cloudflare, see [run-on-hostinger.md](run-on-hostinger.md)
(not tested on Linux).
