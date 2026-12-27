# Operations: the weekly city runs

These are the scripts and city settings the live civiccastbrief.org sites run on. The copies here
are the record; each city's working folder on the run PC holds its own copy and its data.

## Layout on the run PC

Each city has a working folder (for example `C:\dev\civiccast-brief-scratch\weekly-boulder`;
Longmont's is `weekly-real`) with:

- `cities\<city>\` — the city settings from `ops/cities/<city>/` (city, roster, rosters, sources).
- `desk.db` — the editor desk. Nothing reaches a site unless it is published there.
- `weekly-<city>.ps1` — the city's own copy of `weekly-city.ps1`, which its scheduled task runs. The
  desk reads the site's addresses, bucket, project and voices from it, so restart the desk after a change.
- `runs\` — meeting work folders. `live\` — episodes, media, the built site and run logs.

The desk, runs and live folders are data, not code, and are not in this repository.

## Scripts

- `weekly-city.ps1 -City <city> -Here <working folder>` — the weekly run: find the last 14 days'
  meetings, write the stories, build the site, upload new media to R2 (bucket
  `civiccast-brief-media`), and deploy the site to Cloudflare Pages (`civiccast-brief-<city>`).
  It runs the week with `--diarize --audio-engine gemini --audio-fallback-engine lfm3`.
  Add `-Redo <video id>[,<video id>]` to re-run named meetings with the software's
  `weekly run --redo`; the same upload and deploy follow. The date range comes from
  `runs\weekly\weekly-state.json`, or pass `-First` and `-Last` (`yyyy-MM-dd`) for an older
  meeting.
- `publish-city.ps1 -City <city> -Here <working folder> [-Repo <checkout>]` — rebuild and deploy one
  city's site from what is already published, without a weekly run. It uses the same
  `--audio-engine gemini --audio-fallback-engine lfm3`; add no `--diarize` because it runs no
  meeting.
- `register-desk-hub.ps1 [-Repo] [-Cities] [-AccountsDb] [-Port]` — point the existing logon task
  `CivicCast Brief desk` at one desk for all the city folders, without a console window, and restart
  it. The task must already exist; the script does not make it. The desk never starts these cities'
  weekly runs.
- `register-status-task.ps1` — start the [status dashboard](../docs/status-dashboard.md) at logon.
- `backup-brief.ps1` — the nightly backup ([below](#nightly-backup)).
- `live-check.ps1 -Cities <json file> -Out <home folder> [-Repo <checkout>] [-NoDeploy]` — check
  that every city's newest run reached its site, show one Windows notification when a city did
  not, then rebuild the home page with `--count-live` and deploy it to Pages
  (`civiccast-brief-home`) only when `index.html` differs from the last deployed copy. It writes
  its log to a `logs` folder next to `-Out`; `-NoDeploy` skips wrangler and says what it would
  deploy. The task can start it as `conhost.exe --headless pwsh -File ... -Cities ... -Out ...`;
  the notification helper opens no window.

The read-only check behind it is `python -m civiccast_brief.site live-check --cities <json file>`,
with a list of `{"slug", "name", "folder"}`. For each city it reads the newest weekly or publish
log in `<folder>\live\logs` and compares the pages in `<folder>\live\site\sitemap.xml` with
`https://<slug>.civiccastbrief.org/sitemap.xml`. It reports a run older than 20 hours with no deploy
line, a run that says "nothing deployed", "upload failed" or a non-zero deploy exit code, local
pages the live site lacks (with the count and up to three addresses), and a live sitemap it cannot
read. A run's age comes from its log name's start time (local time), and the newest log is the one
that started last. A run still going (started under 20 hours ago with no end line) is not a
problem: it ends at a "deploy exit code", "nothing deployed" or "upload failed" line, or, after a
"weekly run exit code" or "publish exit code" line, once the log has not been written for 60
minutes (the wrapper uploads and deploys after that line); a stitching error line does not end it.
A later hand deploy that put every local item on the site makes a killed run OK. A city with no log
is skipped. It exits 0 when every city is OK and 1 otherwise.

`build_english_words.py` rebuilds the word list the name check uses. A developer runs it, not the
weekly jobs.

A press on the desk updates a live site too: about 30 seconds later the desk runs
`python -m civiccast_brief.station publish cloudflare` for that city. It does so only on the computer
that has the city's enabled weekly task, and takes turns with the weekly run through `publish.lock`.

`stage.ps1 -Tier Dev|Test -City <city>` runs a change on a copy of a city before the live sites;
see [../docs/staging.md](../docs/staging.md).

The scripts that deploy, and the desk, read the Cloudflare deploy token from Windows Credential Manager
(`CivicCastBrief/cloudflare-deploy`) and the account ID from the user environment variable
`CIVICCAST_CF_ACCOUNT_ID`. Neither is stored here.

Scheduled tasks named `CivicCast Brief weekly (<City>)` run the weekly script for Boulder,
Erie, Lafayette, Longmont, Louisville, Lyons, Nederland and Superior. Invoke the launcher
with the base Python installation's windowless interpreter so Windows records the weekly
script's exit status.

    pythonw.exe <repo>\ops\run-weekly-task.py <pwsh.exe> -NoProfile -ExecutionPolicy Bypass -File <city-script>

Keep the city's working directory and existing task settings. The launcher starts PowerShell
without a console window, returns its exit status to Task Scheduler, and terminates its child
processes if Task Scheduler stops the launcher. It sets `CIVICCAST_BROWSER_HEADLESS=1` so a
record or transcript lookup cannot open a Chrome window on the desktop. Set that variable for
manual headless jobs as well. If a record site refuses headless access, the reader reports it.

`city-check.json` (a city's setup check) is left out because it copies agenda text that includes
staff contact details; the city setup writes it again.

## Check a weekly outcome

1. Check the task's state, its most recent start time, and the matching dated log under the
   city's `live\logs`. Read both the weekly and deploy exit codes. A deploy can succeed after
   a partial weekly run because it can still serve existing published items.
2. For a failed meeting, read its `verify-report.json`, `script-report.txt`, and the matching
   desk item. The findings of the check against the record are in `story-check.json` and
   `script-check.json`. A failed recap window names its time range. Run the same configuration and date
   window after correcting the cause so the run can use its cached captions and complete recap
   windows. Keep `weekly-state.json` in the work folder.
3. For a published episode whose audio or site build failed, verify the voice and ffmpeg
   dependencies, then use `civiccast_brief.weekly publish` with that city's existing paths to
   rebuild from the approved desk content on a copy. For an already published story, verify
   its story URL. The podcast feed lists rendered episodes.
4. After the intended deploy, compare the local and public feed by episode link and inspect
   the new episode page and audio enclosure. If a public result differs immediately after a
   deploy, compare the deployment-specific Pages URL with the custom domain and check again.
5. When the last published item is withdrawn, the publisher rebuilds an existing site.
   Check that the home page loads, the old item URL goes to the home page, and search and the feed
   are empty.
   A city that has never built a site still waits for its first published item.

## Speaker model cache

By default `--diarize` loads `pyannote/speaker-diarization-3.1` in offline mode. The package
and the model cache are separate. Install the optional package into the same environment as
the weekly job. This command uses the signed Windows Setup's installed application.

```powershell
Set-Location (Join-Path $env:LOCALAPPDATA 'CivicCastBrief\app')
uv sync --frozen --python 3.12 --no-dev --extra browser --extra diarize
```

Use the Windows account and cache settings that the scheduled task uses. With the default
Hugging Face settings, the hub cache is under `%USERPROFILE%\.cache\huggingface\hub`.
`HF_HOME` and `HF_HUB_CACHE` can point it to persistent storage. Keep the hub files together
when copying a working cache. The dependency's token file can live beside the cache, so back
up the model files without copying account credentials.

If the cache is missing, first look for a verified copy of the exact working cache. For a new
download, accept the terms for [speaker-diarization-3.1](https://huggingface.co/pyannote/speaker-diarization-3.1)
and [segmentation-3.0](https://huggingface.co/pyannote/segmentation-3.0). The pinned
`pyannote.audio` 4.0.7 loader also resolves PLDA files from
[speaker-diarization-community-1](https://huggingface.co/pyannote/speaker-diarization-community-1).
Accept that repository's access terms as well. Use an authorized Hugging Face read token
provisioned privately for the download process.
In that process, turn off offline mode so pyannote can cache the model and its dependencies.

```powershell
$env:HF_HUB_OFFLINE = '0'
.\.venv\Scripts\python.exe -c "from pyannote.audio import Pipeline; assert Pipeline.from_pretrained('pyannote/speaker-diarization-3.1') is not None"
```

Then close the download session. From a normal job session, test the cache on a short known
WAV with two speakers and an output path in a working folder.

```powershell
.\.venv\Scripts\python.exe -m civiccast_brief.speech diarize sample.wav diarization-check.json
```

Check for exit code 0 and distinct labels at the known speaker times in the JSON. A missing
model or a failed inference is reported in the meeting log. The run can continue with
caption and record-based speaker naming. Check the cache after migrating the run account,
recreating the environment, or cleaning disks.

### December 2 production cache recovery

The recovered cache passed the native offline command under the production Windows account.
The ordinary meeting reader accepted three spans with distinct labels for the two known speakers
on the 18.514-second test clip. This check exercised the restored dependency on the same
default model used by the scheduled jobs.

- The 3.1 pipeline configuration came from the Pyannote authors' MIT-licensed official mirror and matched the upstream Git blob. [Pyannote pipeline mirror](https://github.com/pyannote/hf-speaker-diarization-3.1)
- The MIT-licensed segmentation checkpoint by Hervé Bredin and the pyannote.audio authors came from the pinned Mila distribution and matched the official upstream SHA-256. [Official segmentation record](https://huggingface.co/pyannote/segmentation-3.0), [Mila third-party notices](https://github.com/island-io/mila/blob/b6e4548a69b6e32b0bd2fbc02f3723eb05d37d9d/THIRD_PARTY_NOTICES.md)
- The WeSpeaker embedding came from the official Pyannote repository under CC BY 4.0. Credit goes to the Pyannote and WeSpeaker authors and the VoxCeleb dataset creators. [Official WeSpeaker record](https://huggingface.co/pyannote/wespeaker-voxceleb-resnet34-LM)
- BUT Speech@FIT's two CC BY 4.0 PLDA files matched the official Community-1 checksums. The PLDA source record credits Jiangyu Han and Petr Pálka for the Pyannote integration. [Producer's pinned PLDA license](https://huggingface.co/BUT-FIT/diarizen-wavlm-large-s80-md/blob/6285693ddd5b38e8229acb93f864f3d04a82bee1/plda/LICENSE), [PLDA source and credits](https://github.com/findit-studio/diaric/blob/main/models/plda/SOURCE.md)

## Nightly backup

`backup-brief.ps1` copies the working files to `D:\CivicCast-Brief-backups`. The scheduled task
`CivicCast Brief backup` runs it every night at 11 PM, while the user is logged in. It runs the
copy kept at `C:\dev\civiccast-brief-scratch\backup\backup-brief.ps1`.

- Each run makes `daily\yyyy-MM-dd\` with every city folder (`weekly-*`, and `<city>\` with a
  `city` folder in it for a city added on the desk), the desk accounts database in `accounts\`, and
  `publish-city.ps1`.
- The copy is made in `daily\.partial-yyyy-MM-dd` and takes the day's place only when it is whole.
  A failed run never replaces a good copy from the same day. If there is none, the failed copy is
  kept with an `INCOMPLETE.txt` that names what is missing.
- No city folder at all, or no accounts database, is a `FAIL`. `-AccountsDb` names the database if
  it is not `Documents\CivicCast Brief\desk.db`.
- `.wav` files are left out: the raw city meeting audio (it can usually be downloaded again)
  and the voice-render scratch files. Finished episode mp3s are kept. A run is about 0.8 GB.
- Each `desk*.db` is copied with the SQLite backup API and checked with `PRAGMA integrity_check`.
- Kept: the newest 30 good copies, plus the oldest good copy of each month for a year. An
  `INCOMPLETE` copy never takes the place of a good one.
- `backup.log` has every run. Before an upgrade or restore, check that `last-result.txt`
  records `OK` for the intended snapshot and that the expected city's files are present.
- Only one backup runs at a time. A second one started meanwhile does nothing and ends with exit
  code 1; the first one writes the result.
- It runs under PowerShell 7 and under Windows PowerShell 5.1.
- `-DryRun` shows what it would do; `-Source` and `-Dest` point it somewhere else. Give the status
  page the same folder as `-Dest` with `--backups`; its own default is `F:\CivicCast-Brief-backups`.
- After an update of the program, copy the new `backup-brief.ps1` over the copy the task runs.

For a standalone desk installed in `%LOCALAPPDATA%\CivicCastBrief\app`, also back up
`Documents\CivicCast Brief` while the desk and its weekly job are closed. It contains the desk
accounts, city folders, databases and weekly work. Back up any city data stored outside that
folder separately. Keep the signed previous installer and the record of deployed site versions
with the recovery plan. The nightly run PC backup above covers its work folders on `C:`; plan
separate protection for the speaker model cache and credentials.

### Restore

1. Wait until the desk and job are idle. Make a recovery copy of the current data before
   restoring. Keep the database, city files and weekly state from one snapshot together.
2. Copy the chosen city snapshot to a new empty folder. For Longmont the snapshot folder is
   `weekly-real`. Inspect the city settings, compare the files, and check the restored database
   with SQLite `PRAGMA integrity_check`. Open the copy with the previous or candidate version
   as appropriate and verify the expected published items and saved meeting work.
3. After verifying the copy, point the operator's desk and authorized schedule to the restored
   data. Resume the next scheduled run only after verifying the city's configured paths. For a
   hosted site, verify the intended deployment and public content separately. Ordinary file
   restoration does not roll back a public deployment.
4. Finished MP3s are in the backup. A rerun that needs a raw WAV fetches its source again.
