# CivicCast Brief 1.0 acceptance

This record tracks the 22 agreed outcomes in [GOAL.md](../GOAL.md). Dated results retain their original scope. The Windows checks below apply to the signed 1.0.0 installer. The city checks cover deployed content and scheduled configuration.

| # | Outcome | Retained evidence and 1.0 acceptance |
|---|---|---|
| 1 | Weekly source readers | The Nov 12 live probe covered Laserfiche, CivicPlus, CivicClerk, eScribe, plain pages and Google Drive. The weekly finder still calls the corresponding readers. The current city settings exercise several of those readers, with Erie using CivicClerk for its Dec 1 episode. A failure reported by a configured reader still affects the weekly result. |
| 2 | One complete live-source weekly run | The Nov 12 Longmont run exercised documents, a story, automatic local publication, Dia2 voice and a feed. On Dec 2 the corrected pinned Windows installation completed the automatic weekly run for Erie's public CivicClerk meeting `civicclerk-erieco-1303`. The checked episode and article were published in an isolated loopback desk with one RSS entry. Erie's earlier Dec 1 Council episode and story and Superior's corrected Nov 20 Historical Commission brief are public. [Superior city site](https://superior.civiccastbrief.org/) |
| 3 | Weekly schedule | All eight city tasks were Ready on Dec 2 after migration to the headless launcher. The original schedules were preserved. The latest executions for Lafayette, Louisville, Lyons and Nederland reported a weekly failure and a successful Pages deploy. Boulder had a weekly failure and no deploy exit line. Check the actual weekly and deployment outcomes for the candidate because Scheduler can report a successful wrapper exit after a weekly failure. |
| 4 | Newsletter replies | Nov 12 Cloudflare routing evidence records delivery to the configured inbox with no bounce. The release retains the historical delivery check. This installer does not configure the routing service. |
| 5 | Desktop, phone and missing pages | Dec 2 headless Chrome at 1920 and 390 pixels covered the home hub, Longmont landing and podcast pages, Superior's Nov 20 story and Erie's Dec 1 episode. Checked pages fit the viewport and loaded images had no broken references. All eight city sites returned a branded 404 for an unknown path. The November Boulder recovery passed on its home, episode and missing page at both widths. The newly deployed Longmont Arts and Lafayette council episode pages, Nederland home and Lafayette/Nederland missing pages also passed at both widths. |
| 6 | More named speakers | The Nov 12 Longmont measurements and Superior's earlier Dec 2 result of 3 named lines out of 3,775 are historical observations. Superior's run could not load the model. Later on Dec 2, the production account's cache was restored and the pinned default `pyannote/speaker-diarization-3.1` ran offline with exit code 0. The ordinary meeting reader accepted three spans and distinct labels at the reference points for both known speakers in the test clip. Naming from captions and official records has separate evidence. [Speaker model cache](../ops/README.md#speaker-model-cache) |
| 7 | Redraft audio, capitalised words and YouTube dates | Retain the prior date and content-rebuild evidence. The candidate finder preserved Superior's Nov 20 YouTube ID and read the official two-page CivicClerk agenda in a read-only live probe. Superior's old script report exposed a chapter and place-name false positive. The Superior recovery rebuilt the episode from its matching checked content and passed the public MP3, chapter and caption checks. A controlled source check on the Lafayette council record rejected an invented 5–2 result and a result associated with the wrong resolution. |
| 8 | Oct 21 Sustainability Board captions | The Nov 11 retrieval produced 2,126 caption lines and kept 22 claims. The specific historical fetch is unaffected by the installer version bump. |
| 9 | Reasons for unplaced agenda items | The historical report reviewed all 98 unplaced items. The report and the transition-placement fix remain the evidence for that saved run. |
| 10 | Board and school rosters | Retain the official-record roster evidence and Board of Education coverage. The Nov 12 Boulder and Superior checks are historical snapshots. Any candidate story or script naming a member needs the relevant meeting's printed roster or records. |
| 11 | Desk lifecycle | The earlier operator walkthrough exercised hold, kill, redraft and auto-publication on copies. The corrected pinned Windows installation ran Erie's official CivicClerk meeting `civicclerk-erieco-1303` in automatic mode, exited 0 and published the checked episode and article to an isolated loopback desk with one RSS entry. On the earlier signed Setup, **Test one meeting** #2 for that meeting exited 0 and kept both checked items in review. During the earlier Superior November 20 run, the episode failure appeared in the check log and on desk item #11. The export skipped it and published the passing article. That earlier weekly command exited 0. Separately, the earlier signed Erie weekly attempt exited 1 after the logged Whistle transcription failure, before desk staging. |
| 12 | Add-source screen | Retain the live-guided Add, Find, Edit and Remove walkthrough. The clean signed Windows install used that same Find, Add and Check sequence to save Erie and retrieve its official December 1 CivicClerk docket. |
| 13 | Live DeepSeek board story | The Nov 11 Planning and Zoning run recorded a DeepSeek Flash 1017 article and checked its lead against captions. The normal weekly story path now calls the configured Claude skill. A real installed run records the actual recap, script and story model paths used for 1.0. |
| 14 | Remove notice, browser and URL fixes | The notice and fixed public URL have historical source and live evidence. The installed city reader still uses a launched Chrome session for some sources. All eight production schedule actions set headless browser mode through the verified launcher. Public site checks cover the displayed URLs; the editor source flow was exercised with the signed desk. |
| 15 | Capture platforms | The old inventory describes its date. Current city settings include YouTube, direct CivicClerk, Laserfiche, CivicPlus, PrimeGov, Google Drive, Vimeo and web pages. The weekly CLI has adapters for CivicClerk, eScribe and Vimeo video. Erie proves direct CivicClerk video on the deployed product. |
| 16 | YouTube key restriction and GPU voice | Retain the recorded YouTube Data API restriction and the Nov 12 Windows GPU Dia2 run. There was no machine-specific restriction. The current live voice setting is Gemini with LFM3 fallback. The newly recovered city episodes used Gemini voice masters. Local diarization requires its own model cache and runtime check. |
| 17 | Apple Podcasts and Spotify | The accepted outcome was feed format, documented settings and test stand-ins. Public RSS is live. No submission or active directory listing is part of this evidence. |
| 18 | Brevo sign-up | The accepted outcome was a stand-in and setup documentation. The eight city homepages sampled on Dec 2 did not advertise an active sign-up. A live Brevo sender or signup delivery was not exercised. |
| 19 | Installation on another machine | The exact final signed Setup passed hosted signature and digest verification, clean installation, desk startup, a seeded in-place 0.6.1 upgrade, and uninstall with the desk closed and running. Both desk databases and all four city configuration files survived the upgrade and uninstall. Verification of the public downloads follows delivery. |
| 20 | Another operator sets up a city | Retain the Nov 12 fresh-operator Loveland walkthrough. The earlier signed 1.0.0 Setup on the operator PC completed Erie's **Test one meeting** in Station test #2 for `civicclerk-erieco-1303`. The test exited 0. The episode and article passed their checks and stayed in review. |
| 21 | YouTube transcript fallback, channel tab and player status | Retain the Nov 11 historical checks. Caption verification on a hosted setup run depends on the source. CivicClerk can be used for the candidate's real meeting without relying on hosted YouTube access. |
| 22 | Update the GOAL evidence rows | The earlier rows retain their dated evidence. This table records the 1.0 applicability and the candidate checks still needed. |

## Windows installer evidence

The annotated tag `v1.0.0` (object `d1cdbcbd10ec72b7461b4f6becf057d6e5192f8e`) resolves to commit `9447328f4e2d94787fd5c8a5ba797a067125cdd9`. The hosted Windows build passed the pinned installer and the unsigned Setup install, desk startup and uninstall checks. The final signed Setup downloaded from the draft independently verified as **Scott Converse** with a **Microsoft Public RSA Time Stamping Authority** timestamp. Its SHA-256 is `ee178f12877925f32b10d1461c413ede397707eb996b87ab98a1229c5f272dac`. The release checksums were generated after signing. [Tagged Windows build](https://github.com/scottconverse/civiccast-brief/actions/runs/47007329498) · [Azure signing](https://github.com/scottconverse/civiccast/actions/runs/47007961667)

A clean hosted Windows runner downloaded the exact final signed Setup from the draft and verified its signature and SHA-256 before testing it. The desk opened after a clean installation. The seeded in-place 0.6.1 upgrade and subsequent uninstall both preserved both desk databases and all four city configuration files. The clean installation also passed uninstall with the desk closed and with it running. [Final signed hosted acceptance](https://github.com/scottconverse/civiccast-brief/actions/runs/47008329400)

For the earlier signed draft at commit `e382e8beacebc25ae08facd6143f003b3ff658de`, a clean hosted Windows runner downloaded the signed installer, verified its signature and digest, and exercised both installation paths. The upgrade from 0.6.1 opened the saved account and review item and preserved both desk databases and all four city configuration files. The clean installation opened a working desk. Uninstall passed with the desk closed and running, stopped the running desk, and kept user data and unrelated files. [Earlier draft signed acceptance](https://github.com/scottconverse/civiccast-brief/actions/runs/46993656056)

The earlier signed draft ran on the operator PC, starting with an empty application directory. Setup installed version 1.0.0 and verified yt-dlp against a real YouTube recording. In a fresh desk, **Find**, **Add** and **Check** saved Erie's CivicClerk Town Council source and read the December 1 special meeting's official docket. A separate first account in the multi-city setup opened **This computer**, added Erie, and displayed the rosters and model and voice settings. [Erie Town Council special meeting docket](https://erieco.api.civicclerk.com/v1/Meetings/GetMeetingFileStream%28fileId=3221,plainText=false%29)

The installed wizard from that earlier signed draft used a cached transcript of Erie's exact public CivicClerk meeting `civicclerk-erieco-1303`. Station test #2 exited 0. Episode #1 and article #2 both passed their checks and remained in review.

A separate operator check ran the pinned `install.ps1` with `-AppDir` pointing to a fresh application directory and `-Ref e382e8beacebc25ae08facd6143f003b3ff658de`. The test used short Windows temporary paths and isolated the application, profile and runtime. The installed recap module matched tagged Git blob `88f5143bf8e7c72db95d6d95fd143671f0e69fa0`. The desk answered HTTP 200 on `127.0.0.1:8874` before it was stopped. The operator verified yt-dlp against an official public recording and confirmed that the existing application and user PATH remained unchanged.

The corrected pinned installation then ran the automatic Erie check with review-only mode disabled and output confined to loopback. The run verified its partial Whistle checkpoint against the original CivicClerk audio and resumed from 279 of 315 chunks, completing the 760-segment transcript. Runtime logs confirmed DeepSeek V4.1 Flash 1017 through Ollama for recap and judging, the native Claude article skill, and Gemini 3.8 Flash TTS for voice.

The native run and its guard exited 0 at 5:29:51 p.m. Mountain on Dec 2, followed by the independent verifier at 5:29:53 p.m. Both native outputs passed their checks and were published in the isolated desk. The loopback home page, one-item RSS feed and MP3 returned HTTP 200. The 2,390,561-byte MP3 fully decoded to 298.740 seconds and matched SHA-256 `629137bb9daa1b5b489944a34c2601659bab173d258c2d85f19b994d958e2e65`.

## Live city publication checks

The scheduled configuration and the publication results are recorded independently. The acceptance check compares each touched city's public RSS GUIDs with its prior feed, fetches the story and episode, matches the MP3 and caption bytes to the approved files, and verifies that the audio decodes and the chapter times fit.

At 5:02:32 p.m. Mountain on Dec 2, all eight public RSS feeds returned HTTP 200. They contained 37 unique episode GUIDs, with all 27 baseline GUIDs and all 35 checkpoint GUIDs still in their original city feeds. The only additions since the checkpoint were the Dec 1 Louisville and Longmont City Council episodes. Both matched their approved GUID, episode URL, and RSS enclosure URL and length. A separate read-only archive check confirmed that all 103 protected desk records held or killed before Nov 16 retained their original identities and hashes.

| City | Verified deployment evidence |
|---|---|
| Boulder | The November 18 joint district recovery added one RSS entry while preserving the prior eleven. The public audio matched the approved 291.42-second master. The city home, episode and branded missing page passed at phone and desktop widths. The recurring archive cutover matched the same recording to exactly one official 15-page packet. The feed and media hashes remained stable. [Published episode and story](https://boulder.civiccastbrief.org/episodes/2026-11-18-boulder-junction-access-district-tdm-parking/) |
| Erie | The public RSS feed retained both the November 17 and December 1 Town Council GUIDs. Both public episode stories loaded, both MP3s matched the recorded publication hashes and fully decoded, and the caption and chapter files matched their recorded hashes. The December 1 public MP3 was 2,196,419 bytes. The corrected installed automatic check published separately to loopback. [Public feed](https://erie.civiccastbrief.org/feed.xml) · [December 1 episode and story](https://erie.civiccastbrief.org/episodes/2026-12-01-erie-town-council/) |
| Lafayette | The reviewed December 1 City Council recovery preserved both earlier feed entries. The published story cites the separate records for resolutions 2026-39 and 2026-40. The audio matched its 113.58-second master. On Dec 2 at 5:51:28 p.m. Mountain, the default judging route with full production context kept both unanimous votes, using Claude Opus 5.5, 200 terms from the official packet and transcript neighborhoods of 700 and 1,471 characters. The evidence for each vote ran verbatim from its motion through the chair's result. The earlier four-claim probe separately rejected an invented 5–2 vote and an outcome taken from the adjacent resolution. [Published episode and story](https://lafayette.civiccastbrief.org/episodes/2026-12-01-lafayette-city-council/) |
| Longmont | The November 18 Board of Education recovery was verified on the public site. The November 19 Arts recovery added an entry. The reviewed December 1 Council item then brought the feed to eight and preserved the other seven. Its story distinguishes the first-reading airport lease vote from the separate donation approval. Both new public audio downloads matched their approved masters. [Arts episode](https://longmont.civiccastbrief.org/episodes/2026-11-19-longmont-art-in-public-places-commission/) · [December 1 Council episode](https://longmont.civiccastbrief.org/episodes/2026-12-01-longmont-city-council/) |
| Louisville | The reviewed December 1 Council brief added one item and preserved both prior entries. Its article cites the verified public-session recording spans. The published 74.58-second audio and captions matched the approved files. [Published episode and story](https://louisville.civiccastbrief.org/episodes/2026-12-01-louisville-city-council/) |
| Lyons | The corrected November 16 Trustees brief retained its canonical URL, feed GUID, enclosure URL and previously published story. The updated origin audio matched the approved 289.13-second master and fully decoded. The page, 41 caption cues and three chapter markers were verified. The Dec 2 RSS check listed the corrected 2,313,657-byte enclosure length. The last ordinary request at 6:12:14 p.m. Mountain returned the older 2,924,086-byte Cloudflare-cached recording at the unchanged enclosure URL. End-to-end public playback of the correction remained unverified. Scott approved proceeding with 1.0.0 on Dec 2 without another Lyons playback test. [Published episode and story](https://lyons.civiccastbrief.org/episodes/2026-11-16-lyons-board-of-trustees/) |
| Nederland | The November 19 Parks and December 1 regular Trustees recoveries brought the feed to six entries and preserved the prior four. Both new public audio downloads matched their approved masters. The earlier November 18 Downtown Development Authority recovery remained present. [Nederland podcast feed](https://nederland.civiccastbrief.org/feed.xml) |
| Superior | The November 20 Historical Commission recovery was verified on the public site. The public audio was 290.72 seconds, and the chapter markers, captions and source citations were checked. [Superior city site](https://superior.civiccastbrief.org/) |

## Release delivery verification

Verify the publicly downloadable release assets after publication.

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
  installed Python and a real production engine selected in the setup guide. If Setup used a
  custom application directory or the pinned script used `-AppDir`, set `$appDir` to that
  directory. Python's `-I` flag keeps environment overrides from selecting another checkout.
  The command below limits the run to one meeting and builds a local site.

  ```powershell
  $appDir = Join-Path $env:LOCALAPPDATA 'CivicCastBrief\app'
  $py = Join-Path $appDir '.venv\Scripts\python.exe'
  & $py -I -m civiccast_brief.weekly run --city cities/erie --work runs/weekly --db desk.db --first 2026-12-01 --last 2026-12-01 --limit 1 --episodes live/episodes --media live/media --site-out live/site --base-url http://127.0.0.1:8790 --media-base-url http://127.0.0.1:8791 --audio-engine gemini --audio-fallback-engine lfm3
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
