# CivicCast Brief 1.0 acceptance

This record tracks the 22 agreed outcomes in [GOAL.md](../GOAL.md). Dated results retain their original scope. The Windows checks below apply to the signed 1.0.0 installer. The city checks cover deployed content and scheduled configuration.

| # | Outcome | Retained evidence and 1.0 acceptance |
|---|---|---|
| 1 | Weekly source readers | The Nov 12 live probe covered Laserfiche, CivicPlus, CivicClerk, eScribe, plain pages and Google Drive. The weekly finder still calls the corresponding readers. The current city settings exercise several of those readers, with Erie using CivicClerk for its Dec 1 episode. A failure reported by a configured reader still affects the weekly result. |
| 2 | One complete live-source weekly run | The Nov 12 Longmont copy exercised documents, story, auto-publication, real Dia2 voice and feed. The current Erie run built, uploaded and deployed its Dec 1 Council episode and story. The November 20 Superior Historical Commission story and matching episode were recovered and verified on the public site. The separate installed automatic acceptance run is pending. [Superior city site](https://superior.civiccastbrief.org/) |
| 3 | Weekly schedule | All eight city tasks were Ready on Dec 2 after migration to the headless launcher. The original schedules were preserved. The latest executions for Lafayette, Louisville, Lyons and Nederland reported a weekly failure and a successful Pages deploy. Boulder had a weekly failure and no deploy exit line. Check the actual weekly and deployment outcomes for the candidate because Scheduler can report a successful wrapper exit after a weekly failure. |
| 4 | Newsletter replies | Nov 12 Cloudflare routing evidence records delivery to the configured inbox with no bounce. The release retains the historical delivery check. This installer does not configure the routing service. |
| 5 | Desktop, phone and missing pages | Dec 2 headless Chrome at 1920 and 390 pixels covered the home hub, Longmont landing and podcast pages, Superior's Nov 20 story and Erie's Dec 1 episode. Checked pages fit the viewport and loaded images had no broken references. All eight city sites returned a branded 404 for an unknown path. The November Boulder recovery passed on its home, episode and missing page at both widths. The newly deployed Longmont Arts and Lafayette council episode pages, Nederland home and Lafayette/Nederland missing pages also passed at both widths. |
| 6 | More named speakers | Retain the measured Longmont improvements and the correction to a wrong speaker in the Nov 12 evidence. Superior's Dec 2 diarization failed to load its model and named only 3 of 3,775 caption lines. The weekly configuration requests the optional diarizer. Its local model cache needs to be restored and tested on known speech. Printed names continue to require evidence from the meeting or official records. See [Speaker model cache](../ops/README.md#speaker-model-cache). |
| 7 | Redraft audio, capitalised words and YouTube dates | Retain the prior date and content-rebuild evidence. The candidate finder preserved Superior's Nov 20 YouTube ID and read the official two-page CivicClerk agenda in a read-only live probe. Superior's old script report exposed a chapter and place-name false positive. The Superior recovery rebuilt the episode from its matching checked content and passed the public MP3, chapter and caption checks. A controlled source check on the Lafayette council record rejected an invented 5–2 result and a result associated with the wrong resolution. |
| 8 | Oct 21 Sustainability Board captions | The Nov 11 retrieval produced 2,126 caption lines and kept 22 claims. The specific historical fetch is unaffected by the installer version bump. |
| 9 | Reasons for unplaced agenda items | The historical report reviewed all 98 unplaced items. The report and the transition-placement fix remain the evidence for that saved run. |
| 10 | Board and school rosters | Retain the official-record roster evidence and Board of Education coverage. The Nov 12 Boulder and Superior checks are historical snapshots. Any candidate story or script naming a member needs the relevant meeting's printed roster or records. |
| 11 | Desk lifecycle | The earlier operator walkthrough exercised hold, kill, redraft and auto-publication on copies. The candidate changes the automatic staging path, which needs evidence that a passing item publishes, a real failure is visible, and explicit review mode still works. |
| 12 | Add-source screen | Retain the live-guided Add, Find, Edit and Remove walkthrough. The clean signed Windows install used that same Find, Add and Check sequence to save Erie and retrieve its official December 1 CivicClerk docket. |
| 13 | Live DeepSeek board story | The Nov 11 Planning and Zoning run recorded a DeepSeek Flash 1017 article and checked its lead against captions. The normal weekly story path now calls the configured Claude skill. A real installed run records the actual recap, script and story model paths used for 1.0. |
| 14 | Remove notice, browser and URL fixes | The notice and fixed public URL have historical source and live evidence. The installed city reader still uses a launched Chrome session for some sources. All eight production schedule actions set headless browser mode through the verified launcher. Public site checks cover the displayed URLs; the editor source flow was exercised with the signed desk. |
| 15 | Capture platforms | The old inventory describes its date. Current city settings include YouTube, direct CivicClerk, Laserfiche, CivicPlus, PrimeGov, Google Drive, Vimeo and web pages. The weekly CLI has adapters for CivicClerk, eScribe and Vimeo video. Erie proves direct CivicClerk video on the deployed product. |
| 16 | YouTube key restriction and GPU voice | Retain the recorded YouTube Data API restriction and the Nov 12 Windows GPU Dia2 run. There was no machine-specific restriction. The current live voice setting is Gemini with LFM3 fallback. The newly recovered city episodes used Gemini voice masters. Local diarization requires its own model cache and runtime check. |
| 17 | Apple Podcasts and Spotify | The accepted outcome was feed format, documented settings and test stand-ins. Public RSS is live. No submission or active directory listing is part of this evidence. |
| 18 | Brevo sign-up | The accepted outcome was a stand-in and setup documentation. The eight city homepages sampled on Dec 2 did not advertise an active sign-up. A live Brevo sender or signup delivery was not exercised. |
| 19 | Installation on another machine | The historical installer worked on a clean hosted Windows runner and the full install check passed on the operator PC. YouTube refused caption access on the hosted runner. The exact signed Setup passed on hosted Windows and on the operator PC. The hosted test verified the signature and digest before installation, started the desk, and confirmed data preservation on upgrade and uninstall. The public asset checks follow delivery. |
| 20 | Another operator sets up a city | Retain the Nov 12 fresh-operator Loveland walkthrough. On 1.0 the fresh desk path should use the installed launcher, first account, discovery, source check, selected city and a real test meeting. The setup and the real weekly publication are distinct outcomes. |
| 21 | YouTube transcript fallback, channel tab and player status | Retain the Nov 11 historical checks. Caption verification on a hosted setup run depends on the source. CivicClerk can be used for the candidate's real meeting without relying on hosted YouTube access. |
| 22 | Update the GOAL evidence rows | The earlier rows retain their dated evidence. This table records the 1.0 applicability and the candidate checks still needed. |

## Verified Windows installer

The Windows build used tag `v1.0.0` at commit `16ee12f7e7a8e07daa17fc2aba5a36382f8e6bba`. Windows reported a valid Authenticode signature for **Scott Converse** and a timestamp from **Microsoft Public RSA Time Stamping Authority**. The signed installer’s SHA-256 is `7e780008108a29744d6e89051b91a73083481dac18c6429c9a43e3ad39df87b9`. The release checksums were generated after signing. [Tagged Windows build](https://github.com/scottconverse/civiccast-brief/actions/runs/46957622332)

A clean hosted Windows runner downloaded the signed installer from the draft, checked its signature and digest, and exercised both installation paths. The upgrade from 0.6.1 preserved the seeded account, review item and city configuration. The clean installation opened a working desk, and uninstall preserved the desk data. [Signed installation and upgrade results](https://github.com/scottconverse/civiccast-brief/actions/runs/46959762887)

A second Windows installation on the operator PC started with an empty application directory. Setup installed version 1.0.0 and verified yt-dlp against a real YouTube recording. In a fresh desk, **Find**, **Add** and **Check** saved Erie's CivicClerk Town Council source and read the December 1 special meeting's official docket. A separate first account in the multi-city setup opened **This computer**, added Erie, and displayed the rosters and model and voice settings. [Erie Town Council special meeting docket](https://erieco.api.civicclerk.com/v1/Meetings/GetMeetingFileStream%28fileId=3221,plainText=false%29)

## Live city publication checks

The scheduled configuration and the publication results are recorded independently. The acceptance check compares each touched city's public RSS GUIDs with its prior feed, fetches the story and episode, matches the MP3 and caption bytes to the approved files, and verifies that the audio decodes and the chapter times fit.

| City | Verified deployment evidence |
|---|---|
| Boulder | The November 18 joint district recovery added one RSS entry while preserving the prior eleven. The public audio matched the approved 291.42-second master. The city home, episode and branded missing page passed at phone and desktop widths. [Published episode and story](https://boulder.civiccastbrief.org/episodes/2026-11-18-boulder-junction-access-district-tdm-parking/) |
| Lafayette | The reviewed December 1 City Council recovery preserved both earlier feed entries. The published story cites the separate records for resolutions 2026-39 and 2026-40. The audio matched its 113.58-second master. [Published episode and story](https://lafayette.civiccastbrief.org/episodes/2026-12-01-lafayette-city-council/) |
| Longmont | The November 18 Board of Education recovery was verified on the public site. The November 19 Arts recovery then added one entry and preserved the prior six. The public MP3 matched the approved 289.23-second master. [Published Arts episode and story](https://longmont.civiccastbrief.org/episodes/2026-11-19-longmont-art-in-public-places-commission/) |
| Nederland | The November 19 Parks and December 1 regular Trustees recoveries brought the feed to six entries and preserved the prior four. Both new public audio downloads matched their approved masters. The earlier November 18 Downtown Development Authority recovery remained present. [Nederland podcast feed](https://nederland.civiccastbrief.org/feed.xml) |
| Superior | The November 20 Historical Commission recovery was verified on the public site. The public audio was 290.72 seconds, and the chapter markers, captions and source citations were checked. [Superior city site](https://superior.civiccastbrief.org/) |

## Exact signed Windows candidate

- Build from the release tag and record the tag's resolved commit and the Windows workflow run.
  Download its Setup and pinned scripts. Sign Setup with the project's signing procedure.
  Verify Authenticode status, Scott Converse as publisher and a trusted timestamp. Generate
  the release checksums from the resulting signed Setup and pinned assets.
- Put those assets in the draft and dispatch **Release assets** with the same tag and the
  signed Setup SHA-256. Run acceptance on the new hosted Windows machine, using the exact
  downloaded executable. The job verifies that signature and digest before Setup, then
  checks package versions, the desk, install and uninstall behavior, and user data
  preservation. Use the installed 0.6.1 release as the upgrade baseline. Verify that the
  signed candidate opens the existing account and review item in the saved city, and that
  both desk databases and the city configuration files survive the upgrade and uninstall.
  Capture the signed digest and the run link with the release record.
- For a real city walkthrough, use a clean Windows install with approved access to the
  model, source and voice dependencies. Use the same signed Setup. Launch its installed
  desk, create the first account and add a city in a working folder owned by the test.
  Erie and its CivicClerk Town Council provide a known recent source. Use an operator-owned
  local website destination and separate test data. Keep the public site, production desk,
  scheduled jobs and prior meeting state out of this run.
- In the installed desk verify **This computer**, **Find a city's sources**, **Check**, the
  roster sources, the voice, and **Test one meeting**. The test should create checked drafts
  in review. For the real automatic run, use a second fresh desk/work folder for the same
  city and date, so the intentional review run cannot satisfy the automatic test. Use the
  installed Python and a real production engine selected in the setup guide. For example,
  the command below limits the run to one meeting and builds a local site.

  ```powershell
  $py = Join-Path $env:LOCALAPPDATA 'CivicCastBrief\app\.venv\Scripts\python.exe'
  & $py -m civiccast_brief.weekly run --city cities/erie --work runs/weekly --db desk.db --first 2026-12-01 --last 2026-12-01 --limit 1 --episodes live/episodes --media live/media --site-out live/site --base-url http://127.0.0.1:8790 --media-base-url http://127.0.0.1:8791 --audio-engine gemini --audio-fallback-engine lfm3
  ```

  Run from the test working folder. To fetch the output over HTTP, serve `live/site` on
  local port 8790 and `live/media` on local port 8791 on the test machine.
  Save the installed version, source and meeting ID,
  run log, publication statuses and local artifact paths. Verify the story and episode
  both publish through the normal path, the feed names that episode, the MP3 decodes,
  and evidence-backed names and links survive in the published content. Record the real
  voice engine used. Test with diarization enabled when verifying that dependency.
- After authorized delivery, verify the exact tag and published assets by downloading and
  hashing them, including independently checking the Setup signature. Check the GitHub
  landing page version and the city hub, city pages and public media URLs touched by the
  production rollout. Record any unavailable service or unexecuted stage as open.
