# Changelog

All notable changes to CivicCast Brief. Versions follow the repository's release tags.

## Unreleased

- Fix: the story agent on DeepSeek (Ollama, Command Code, OpenCode Go) may now write up to
  128,000 tokens in one answer. The CLI's 32,000 default stopped a story on OpenCode Go and sent
  it to Claude.
- OpenCode Go is the third DeepSeek rung: Ollama DeepSeek, then Command Code DeepSeek, then
  OpenCode Go DeepSeek (`opencode:deepseek-v4.1-flash`, key file
  `%USERPROFILE%\.local\share\opencode\opencodego.key` or `CIVICCAST_OPENCODE_KEY_FILE`), then
  Claude. Every model step, including the story agent, tries all three DeepSeek rungs before
  Claude; a missing key file skips that rung with its reason. OpenCode Go sends one
  `x-opencode-session` id per run and User-Agent `civiccast-brief`; its key is redacted like the
  Command Code key. A failed call logged with `reason=error` now prints a short redacted detail
  with its HTTP status and message, and an out-of-credits reply from Command Code or OpenCode Go
  is counted as a usage limit. The Models screen, setup checks, status page and docs list the new
  rung, and the status page counts OpenCode Go as DeepSeek.
- **Agent-Ready Standard v1.0 (Level 2 on unreleased `main`; `v1.2.0` release assets are Level 1):**
  - Added root `install-manifest.json` pinned to verified `v1.2.0` download URLs and `SHA256SUMS.txt` (`agent_readiness_level: 1`, `unreleased_main_level: 2`), validated in CI via SHA-pinned `.github/workflows/agent-manifest.yml`.
  - Added `src/civiccast_brief/agent_ready.py` with fail-closed policy parsing (`public_agents_enabled=True`, `ai_training_allowed=False` by default), `Content-Signal`, `llms.txt`, strictly allowlisted public OpenAPI filtering, and bounded in-memory sliding-window rate limiting (`429` + `Retry-After`).
  - Added non-mutating `python -m civiccast_brief doctor --json` (with `--skip-network` and `--city`).
  - Added `/health`, `/robots.txt`, `/llms.txt`, `/api/public/info`, and `/api/public/openapi.json` (`GET`/`HEAD`) to the read-only status dashboard (keeping operator `/api/status` out of public discovery) and the single-city editor desk (all editor/publishing routes remain strictly behind human sign-in; multi-city `hub.py` continues redirecting these paths to `/sign-in`).
  - Updated generated static city sites and home site `robots.txt` to emit the `Content-Signal` directive (always keeping `Allow: /`), and generated per-city `/llms.txt`.
  - Added `docs/AGENT-API.md`, `website/llms.txt`, root `AGENTS.md`, and updated `README.md`, `docs/user-manual.md`, `docs/technical-guide.md`, `docs/architecture.md`, and `website/index.html`.
- Every model step tries a ladder: Ollama DeepSeek, then Command Code DeepSeek
  (`commandcode:deepseek/deepseek-v4.1-flash`, key file under the user profile or
  `CIVICCAST_COMMANDCODE_KEY_FILE`), then OpenCode Go DeepSeek (`opencode:deepseek-v4.1-flash`),
  then Claude. Claude is `claude-opus-5-6` for the story
  (article, roundup) and City Council, and `claude-sonnet-5-6` for the rest. A rung that is out
  (any failed call: usage limit or credits spent, 401/403, no key, unreachable, any HTTP error
  status, timeout) goes to the next; only a cut-off answer or a call that succeeded with an empty
  or bad answer does not step down. A usage limit skips a rung for a while, and a timeout skips it
  for 30 minutes. With no `models.json` the ladder is the pick; a pick in the file is tried first
  then the rest of the ladder, and an explicit `--model` tries that model first then the rest. The
  story agent uses the same ladder, and the status page counts Command Code as DeepSeek. Ollama
  HTTP 429 bodies are kept so its usage limit is recognized. Command Code keys with a BOM work,
  and retired Claude 5.5 picks are read as 5.6.
- `script write`, `check` and `repair` take `--story article.json`. The podcast script is then written from
  the finished story only, at the story's own length, and filler or talk about the show fails the check.
  `episode stage` takes the same option. With `--db` the text is the desk's, an editor's changes included.
- With `--audio`, the weekly run makes the story first and writes the podcast script from the published story,
  not from the recap. A story that failed, or is held, killed or waiting in review, gets no podcast; for the
  last three the meeting is done and the log says why. **Redraft** on such a script uses the story too.
- An episode made from a story follows it. When the story is killed, the episode leaves the site. While the
  story is held, in review, or changed since the script was made, the episode is not voiced or built, and one
  already on the site stays; for a changed story the output names `--redo VIDEO_ID --audio`.
- A story script opens with a chapter for the lead news, so the lead no longer plays under the next subject's
  title. The second reader compares such a script with the story, not with the meeting's record.
- `--db` with a path that does not exist is an error in `script write`, `check` and `repair`.
- `--redo VIDEO_ID --audio` replaces the story first. If the podcast then fails, that is reported as a failure,
  the new story stays, and the old episode keeps its text.
- Podcast audio is off. The weekly run writes and publishes the stories; `weekly run --audio` makes a
  podcast episode of each meeting as well, as before. Episodes already on the site stay there, and
  Publish on an episode still works. A meeting that is done gets no episode later when audio is turned on.
  An old podcast failure no longer fails a run or shows as a problem. `--roundups` now needs `--audio`.
- On Cloudflare, the address of an episode that was taken off goes to its story when that is on the site.
- Weekly roundups are off. `weekly run --roundups` makes them, and tries failed ones again, as before.
  Published roundups stay on the site. An old failed roundup no longer fails a run or shows as a problem.
- The weekly run transcribes a YouTube video on your machine by itself when it was posted 7 or more days
  ago and YouTube has no captions for it. A bot check or a failed read never starts this.
- A source that blocks the reader with a challenge page is a warning first: amber on the status page, and
  the run fails only from the third week in a row.

## 1.2.0 — 2026-12-26

What an editor gains:

- One desk for all cities (a desk set up earlier for one city stays as it is). It opens on **Today**, the stories that need a decision, with the reason
  each one stopped. Read a story in place, then Publish, Hold or Kill it with one press, or tick many.
- The desk updates the public site itself, starting about 30 seconds after a press, and says when a
  story is on or off the site. On Cloudflare, a killed page's address goes to the home page.
- A separate model check, always DeepSeek, reads every line of the story and the audio script against
  the meeting's record. When DeepSeek wrote the text, the same model checks it in a separate call. A line without proof is repaired or cut, or the story is held.
- When Claude is at its limit or signed out, the work goes on with DeepSeek.
- A status page on this PC shows every city's runs, problems and backups, each with its reason.

### A killed page stays down

- On Cloudflare, the address of a page that left the site now goes to the home page: an episode, transcript or
  story that was taken off, and a board, topic or month page that went with its last item. Before, Cloudflare could show its old copy of the page for up to a week.

### Problems are reported

- New: a status page. `python -m civiccast_brief status` serves it at `http://127.0.0.1:8770`. It
  shows the city jobs, a ranked list of problems with the reason and the log line each came from, the
  machine, model use, output and backups. It changes nothing in the cities.
  `ops/register-status-task.ps1` starts it at logon. It is made for the eight-city run PC. See
  `docs/status-dashboard.md`.
- eScribe: one meeting whose video page cannot be read no longer hides the county's other meetings.
  That meeting is named as a source problem and the rest are listed.
- A source that fails no longer looks like one with no meetings. A CivicWeb meeting whose document
  list does not answer, a CivicPlus Agenda or Archive Center that fails, a board's meeting page or a
  Drive file or folder that does not open is named, and the rest is listed. A
  CivicPlus site with neither center, a CivicClerk or eScribe answer with no meeting list in it, and
  a Granicus page that is not the meeting list are named too. Each is a `partial source problem`
  line in the report and amber on the status page; the run itself still succeeds.
- A listed packet, agenda or minutes that could not be fetched is a `DOCUMENT PROBLEM` line in the
  run's report, also when the meeting failed, and an amber problem on the status page. The meeting
  still runs on what there is. A document that came but has no text to read stays a note.
- A site build that stops part way can no longer be deployed. The build removes the home page first
  and writes it last, and every deploy looks for the home page.
- The status page reports a failed website update, a change made on the desk that did not reach the
  website, a weekly run that never finished, and a desk
  database or run logs it could not read. Before, these were in the city's card at most, or nowhere.
- After a restart the status page shows each panel as soon as it is read, and says which is still
  being read, instead of waiting minutes for the slowest.
- The nightly backup also saves the desk accounts database and cities added on the desk. A second
  run on one day replaces that day's copy only when it worked. No city folder, or no accounts
  database, is now a failed backup. The scheduled task runs its own copy of the script, which must
  be replaced for this to take effect.
- A Granicus or Cablecast page cut off on the way is reported as that page not fetched, and a cut-off
  Cablecast caption part is asked for again. A cut-off thumbnail is not kept as a story's picture.
- A recording that is transcribed here is measured against the length its media states. One that is
  more than a minute and more than 5% short is refused when there were read errors or a second try
  ends somewhere else; the meeting is reported as failed and the next run fetches it again. A
  complete recording with less sound than picture is used; that is an `AUDIO PROBLEM` line in the
  report and amber on the status page. When the media states no length, the log says so and the run goes on.

### Story checking

- A meeting story no longer proves itself. Before, the source list the writer made was taken as the
  evidence, so a story with an invented vote or accusation could pass. Now a separate model
  check, always DeepSeek, reads the headline, the line under it and every sentence beside the captions,
  document pages and recorded votes, and must copy the words that prove each one.
- What code checks: the copied words are in the record that model was shown. The desk's own labels
  and notes never count, and the meeting header and the list of names count only for a line that
  says no more than who and when. A line that only says a record was not available ("Official minutes
  were not available for this story.") is answered by code, from the files the desk held. What the
  model judges: that the copied words prove the line. Code does not check that judgment.
- A line is judged where it stands: a sentence with everything its section prints before it (the last
  4,000 characters, with a note of how much is left out), the headline with the line under it. When a
  cut or a move changes that text the line is read again, so "It passed 6 to 1." cannot come to be
  about something else. A line whose "it" or "the motion" is not clear there is refused.
- When the documents give two versions of a number, date or name, a line that follows either one is
  accepted. Before a line is called wrong, code looks for its exact figure or name in the whole
  record and shows those places to the checking model. The "wrong" is taken back only for words that
  hold the disputed figure, date, name or whole vote count: "Item 6, Section 1" does not prove
  "6 to 1". When the finding says what the record has instead ("$300,000"), only the quoted words of
  that kind are in dispute, not everything the finding quotes. That goes for amounts, dates and vote
  counts. A name or a plain number in the finding narrows nothing.
- A headline over 200 characters, or a line under it over 400, fails the story's own check. The site
  refuses them.
- What was decided last counts. A grant amended at the meeting from $500,000 to $300,000 was approved
  at $300,000, also when only the captions have the amendment.
- What a person said at the meeting is a fact only as "a resident said". The flat statement is
  refused unless the record states it another way.
- A story that fails its check is written a second time, and the writer is told the exact words that
  fail. If neither draft passes, every sentence that fails is cut, and what is left is read again
  until nothing more fails. A whole paragraph goes when no sentence of it stands, and so does a
  heading or the line under the headline. The story is held, and the desk says why, when the fault is
  in the headline, the line under it or the first paragraph, when a story of more than two paragraphs
  has only one left, or when the cutting takes too many calls.
- When the checking model cannot be reached, does not answer in time or cannot answer about a line,
  the story is held as "could not be checked", not as wrong, and the writer is not asked again. The
  weekly run tries it again like any unfinished meeting: in every run while its date is in the run's
  window. After that it is tried only until 21 days from the first run that left it unfinished, and
  only if it has had fewer than 3 attempts, the ones in the window included. A later try cuts what
  fails and publishes the story if it passes.
- A person's Publish still wins. A held story published on the desk goes to the site whole. A
  paragraph the record does not back is printed there without a source link.
- The evidence printed with a story now shows the record's words, not the writer's. Every finding is
  saved in `story-check.json` beside the story.
- The weekly roundup uses the same check: older stories are read before they go in, and so is its
  title.
- A source line that calls a packet an agenda, gives the document's address, or says "document, page
  2" now links to the right pages.

### Audio scripts

- Every line and chapter title of a script that passes the older checks is now read by the same second
  model against the same record as the story. Those checks could not see "voted down" said of a motion
  that passed, or a note about writing the script spoken on air. A line may state no fact only when
  code agrees with the model: it cites no claim, and it is a short reaction or a link to the next
  point made of a few plain words. The intro and the sign-off may add the meeting's name and date,
  the hosts, the show and where to watch. A "no", "not" or "never" may go unproven only as the answer
  to a question that states nothing itself. Any other line must be proven or it is cut.
- A line that fails goes back to the script writer with its words and the record's. What still fails
  is cut, and the rest is read again. An intro or sign-off that still fails gives way to a plain one
  that code builds from the meeting's name and date, the host and where to watch.
- A roundup's line is read against the records of the meetings it cites.
- When a script could not be checked, `script write`, `check` and `repair` exit 4. The weekly run does
  not ask for another script then; the meeting is unfinished, and the next run checks the saved
  script before it asks for a new one.
- Only proven lines are kept from an earlier run. A line that was refused or not read is read again
  (`script check --ask-again` does the same by hand).
- Redraft on the desk does the same check before it says a script's checks passed, and the story's
  check before it says a story's did. A redraft that could not be checked says so. A new
  script that no longer states a fact from the meeting is refused, and nothing is changed.
- A redrafted story keeps the claims it was written from and its check, in the desk database, and an
  edit of it keeps them too. Its page showed the evidence of the story it replaced, or the site
  refused it. An older text with none saved keeps the facts of its run when it is that run's story.
  Else, if a person published it, it shows only claims it cites itself, never another story's, and a
  paragraph with none is printed without a source. A vote or quote with none is left out.
- `script check` and `script repair` take `--city`, for the rosters. Findings are saved in
  `script-check.json` beside the script.

### Weekly run

- A roundup that fails a check is repaired: paragraphs that fail are dropped, then other lead stories
  are tried. A story that still fails is held as **Did not run**, with the reason, and does not wait for
  an editor. Anything an editor edited, held, killed or published is left alone.
- A failed roundup is tried again by the next runs, for 21 days and at most 3 attempts.
- A meeting's documents that come without a file type are recognised by their content. A listed document
  that cannot be read is noted, and a meeting with none that can be read is "not run", not a failure.
- With `--document-briefs`, no brief is written from a list of emails or memos.
- A page name that would be longer than the site allows is shortened instead of stopping the site build.
- An old title that no longer passes its check no longer fails the episode; the dated title is used.
- No program the weekly run starts opens a console window, and a long run no longer runs out of them.
- The Cloudflare account id already set in the city's script is kept when `CIVICCAST_CF_ACCOUNT_ID` is
  not set.
- The city search and the weekly run's document reader no longer follow a link or a redirect to an
  address that is not on the public internet, such as this computer or a device on its network. A
  web proxy set on the computer still works.
- A Word file that unpacks to far more than it says is refused before it can fill the memory.
- A meeting's video or caption address from CivicClerk, eScribe or Vimeo is opened only when it is
  http or https, never a file or a network path, also for a story's picture. A caption file over 50 MB, or a recording over 24
  hours, stops that meeting with the reason. So does a caption file cut off on the way, which is not
  saved.
- A script that fails or cannot be checked no longer holds the meeting's story, and a roundup's story
  that fails no longer holds its episode. The story is published without audio; the meeting stays
  unfinished, with the reason, and only the script is tried again. A roundup's story has no page of
  its own, so it waits for its episode, and the run log says so. A `--redo` whose script fails still
  replaces nothing.
- One story the site cannot use costs that story only, not the whole site build, also when it is
  inside its episode's file. The log names it, and the desk says it is not on the site and why. When
  the episode's page still shows an older version, the log and the desk say that. A long
  paragraph that rests on one source no longer makes such a file: its source text is cut after a
  whole sentence.
- One episode file the site cannot use costs that episode's page only, not the whole site build. Its
  story still has a page of its own. The log names the episode, with why, as a failure of the run,
  the desk says it is not on the site, and every publish first builds such a file again, with its
  first publish date. A file that cannot be read at that moment, such as a locked one, is tried again for
  a second and then stops the build, so the site stays as it is. `site build` lists a left-out file
  in `--left-out` as `episodes/<file>`. When no page at all would be left, the old
  site stays online, the run says which files are damaged, and the next publish builds them again.
  Only something withdrawn on the desk overrides that, until a deploy without it has worked: a
  killed item always leaves the site (`site build --allow-empty`).
- A meeting that failed, was still waiting, or was cut off by the time budget is no longer dropped
  when its date leaves the run's window. The next runs look for it again until 21 days after the run
  that first left it unfinished, while it has had fewer than 3 attempts (waiting is not an attempt).
  Inside the window it is tried in every run. Then the log
  says `GAVE UP`, with the last problem and the video's link, and the run exits 1. This
  includes failures already in `weekly-state.json`. A scheduled live event that never aired is
  dropped with one plain line instead, and is not a failure.
- A meeting posted as several videos is run once, also when the videos turn up in different weeks. A
  failed video or document brief is settled when a video of the same meeting is done.
- An unexpected error in one meeting or roundup is that meeting's or roundup's failure, with its
  details in the log. The run goes on with the other meetings, the roundup and the site.
- A meeting done late goes in the roundup of the week it was done, or in the next one if that week
  made none. A roundup leaves out a second video of a body and day an earlier roundup covered.
- Of several videos of one meeting, the one tried least often goes first, so a broken portal video no
  longer blocks a good upload.
- A Claude call that hangs is now really stopped at its time limit (45 minutes for a story, 30 for
  the rest), with every program it started. Before, the run could wait for ever on a program the
  stopped one had left behind, and other cities' runs waited for its turn. The meeting it was
  working on fails and is tried again next run, which keeps the recap parts already done. The run
  goes on with the next meeting. An answer is no longer lost when a program Claude started stays
  open after it, and that program is stopped too. Waiting for another city's turn still has no
  time limit.
- A roundup whose title could not be written, because the model did not answer or could not be
  reached, keeps its dated title. Before, that error failed the whole roundup. `article write` reports the
  same errors in one line too.
- A `--redo` works in a new folder under `redo/` and replaces the earlier run only when it ends well.
  One that fails or is cut off leaves the earlier run and its "done" record as they were.
- A crash while `weekly-state.json` is being saved no longer damages it. A state file that cannot be
  read, or that another program keeps open, stops the run with a message and is left as it is.
- A Vimeo meeting's media and caption links are asked for again just before the meeting runs, so a
  long run no longer fails on a link that expired.
- When the step that adds a story to an episode fails, the finished audio still goes on the site
  without it, and the run log says so. Every later run tries the story again.

### Podcast script

- An ordinary word at the start of a sentence ("Still", "By", "Public") is no longer taken for a name.
- "Did not recall" is no longer ranked as the recall of an official. A word the captions print in lower
  case is no longer replaced by a similar name, and names in a story's own claims are not flagged.
- When the script answer runs past the model's output limit, the second try gives the model at most
  60 of the recap's claims (more only when votes and dollar amounts alone are more) and asks for a
  shorter script. Before, it sent every claim again and could fail the same way. This also works
  when DeepSeek is standing in for Claude.
- The script check now reads questions: one that carries a name, a number or a fact needs a claim.
- A name or number in a chapter title must be in that chapter's claims. A title that fails is
  replaced with the topic of one of those claims.
- A code said digit by digit ("nine one one", "House Bill twenty-six ten oh five") passes the check
  when a cited claim prints it (9-1-1, 26-1005).
- A vote count said in the wrong order, in a line or a chapter title, fails the check.

### Writer models

- When Claude is at its usage limit, the step runs on DeepSeek through Ollama, and Claude is skipped
  until the limit resets. The log and receipt say `reason=usage_limit`.
- The story writer is locked in its run folder. It reads meeting text from the internet, so words in
  that text could try to steer it. Before, it could run any program and saw every variable of the PC,
  keys included. Now it reads and writes only in its folder, cannot change the skill's own files,
  runs the skill's check script, has no web tools and no MCP servers, and gets only the variables it
  needs to start and sign in. The CLI still runs commands it counts as read-only: some list the
  folder, and some describe the PC, such as `whoami`, `tasklist`, `ipconfig /all`, `netstat -an` and
  `Get-ComputerInfo`. `git` is refused, because it can show files outside the folder. Anything else
  is refused at once, not asked. Your own Claude settings are not read or changed. The lock is a set of rules in the `claude`
  CLI, not a wall in Windows, and it does not stop words in a meeting from changing what the story
  says: the checks after the writer are for that. It needs Claude Code 2.1.259 or later.
- The skill's files are compared with the hashes in `PIN.json` before each story. When one was
  changed, no story is written and the error names the folder. A run folder with a file open in
  another program fails that meeting with one clear reason.
- When Claude is signed out or its login has expired, the step now runs on the DeepSeek backup,
  as it does at a usage limit. The log and receipt say `reason=signed_out`;
  `claude auth login` fixes the sign-in. Claude is tried again at the next step.
- The DeepSeek writer model is now `deepseek-v4.1-flash:1214-cloud` (run
  `ollama pull deepseek-v4.1-flash:1214-cloud`). Picks already saved in `models.json` are not changed.

### Editor desk

- One desk serves all the cities, also those that run from their own Windows task. It never starts the
  weekly job of such a city. When two folders hold the same city, it uses the one with the newest items.
- The desk has a new look, light and dark, on every page, and says why a story stopped in plain words.
- The desk opens on **Today**: every story that waits for an editor, in every city. A desk set up
  earlier for one city stays a single-city desk and opens on that city's Items page.
- The desk can answer to its own name behind a web server: set `CIVICCAST_DESK_HOSTS` to that name
  (several with commas). `127.0.0.1` and `localhost` always work and need no setting. The status page
  now refuses other names too, so a web page cannot read it through a name of its own; a status page
  started on another address with `--host` answers to any name, as before.
- The limit on sign-in tries from one address can no longer be avoided by sending a made-up address
  in a header, or by sending many tries at once. A request with a broken Content-Length gets a plain
  refusal instead of a server error. The 2 MB limit on a form now also holds for one sent without its
  size.
- Publish, Unpublish, Kill, and Save on a published item now update the public site about 30 seconds
  later, for every city with a website. Before, a live city's site kept the page until its next
  weekly run. A live city's settings are read from its own `weekly-<city>.ps1`; restart the desk
  after updating.
- The desk says "Taking it off the site now", then "Off the site" only after the deploy worked, or
  "NOT off the site" with the reason. A failed update is tried again, also after a desk restart.
- That line follows the site when the weekly run changes it too: a failure goes away once the site is
  right, and "This version is on the site" goes away when it no longer is. While another run is using
  the city, the line says it is waiting for that run.
- Publish and Save refuse when the text changed after the page was opened, and show the new text.
  Save also refuses when the item was published, unpublished or killed meanwhile. A refused Save keeps
  all that was typed.
- A story killed or unpublished while an update runs is left out of that update if its deploy has not
  started.
- An item killed before this version is no longer called off the site until a deploy shows it is.
- Lists and bulk presses say which cities change only with their next weekly run. The Held lists show
  a failed check beside Publish, also on a story a person set aside.
- A press and the note that the site must follow it are saved together, so a crash cannot lose one.
- Two meetings of one body on one day keep their own page names, also when one meeting's files cannot
  be read. A killed video's shared page comes off before the other video's audio is made.
- Killing or unpublishing an episode also removes its audio, chapters and transcript from the public
  media storage. Publishing it again puts them back.
- A killed page comes off the site before the audio of any new episode is made.
- An episode whose page address changes no longer leaves its old page and audio on the site. "Off
  the site" is now said only when no page of that meeting is left in the built site.
- A desk updates a live city's site only on the computer that has an enabled scheduled task for that
  city's weekly script, so an old copy of the folder cannot put old pages over the live site. When
  it cannot update the site, the desk says why and keeps the press in sight.
- An upload or deploy that hangs is stopped after 15 minutes and reported.
- Killing only an episode's story now takes the story off the episode's page, and an edit to a
  roundup's story now reaches the roundup's page.
- A story an editor publishes goes out even when it failed its automatic check. The check still
  decides for a story no person published.
- The desk and the weekly run can no longer publish the same city at the same time.
- Every decision is made on the list. Each row on Today, Held, Published, and a city's Items page
  has its own Publish, Hold, Kill, or Unpublish buttons, with tick boxes and "Select all shown"
  for doing many at once.
- **Read** opens the whole story in place under its row, with the buttons kept in view.
- After a press the desk returns to the same list at the next story and says what happened.
- A new **Killed** page lists killed stories.
- Held has tabs (All, Did not run, Held, Old stories), and a list page shows up to 200 rows.
- The story page's back button names the list the story belongs to.

### Email, install and supply chain

- Episode emails: each one is recorded before it is sent, so a run that stops halfway cannot send
  it twice. If the mail service gives no clear answer, the email is not tried again. This needs the
  new database step `0003_delivery_claims.sql` before the sign-up Worker is deployed.
- An episode taken off the site is no longer mailed to readers still waiting for it, a corrected
  title goes out as corrected, and mail waits while a city's feed cannot be read. A reader who
  unsubscribes during a run gets nothing more from that run.
- The sign-up form's size limit counts bytes, not characters.
- Putting the site in a web folder never writes or deletes outside that folder, even when the file
  list there was changed or a folder in it is a link to somewhere else.
- The sign-up Worker's build tools and the `wrangler` used to deploy are updated (`wrangler` 4.177.0).
  `npm audit` now finds no known problem; it found five.
- A change to the story skill (`report-local-news/SKILL.md`) now starts the tests. Changes to
  documents only still do not. Every GitHub action is fixed to one exact commit.
- Installing again over an earlier copy no longer deletes files you put in the program folder. Only
  files the installer put there, and you did not change, are replaced. A program file you changed, or
  a file of yours in the way of the new code, is moved, not deleted. An install from before this change is moved to a folder
  beside it, `app-before-<date>`, which you can delete.
- The installer gets one fixed version of uv and checks it against its SHA-256. It no longer runs a
  setup script from the web.
- The script check no longer cuts a true line for a plain word it took for a name: "Ordinances" when
  the source says "ordinance", a street or project the source's topic names ("At Seward", "the
  Bikeway design"), or a date the captions ran together ("31527" for March 15, 2027). It also stops
  accepting a wrong name whose first letter alone differs ("Seaver" for "Weaver").
- The manual, README and product page now describe the desk as it is (Today, Held, Killed,
  Published, Cities), say that the default writing model needs an Ollama account, and name the folder
  the one-line install uses.
- The desk starter works when the Windows user name has letters such as é. Its path to Python was
  written with "?" in their place.

- The installer makes its own checksums, so it also works when it is started from PowerShell 7.

## 1.1.1 — 2026-12-07

Upgrading with Setup now stops the running editor desk first, so the desk restarts on the new
version.

## 1.1.0 — 2026-12-07

### Publishing

- Publishers can assemble a standalone weekly newsletter from published local reporting: choose
  lead order, add a masthead and introduction, preview the reader HTML, send a controlled test,
  and schedule delivery to separately confirmed subscribers. Public editions keep their evidence
  links and form an archive. Optional approved, dated sponsorship adds locally set rates, a
  booking contact, site placement and the publisher's own invoice or payment link; publishers
  that take no funding keep the same editorial workflow.
- Withdrawing the latest story works again through the normal publisher. Each city's weekly desk
  summary separates current work from earlier publications, and removing an agenda item is no
  longer ranked as removing an official.
- The weekly run handles the failures from the Dec 3 runs: a model that cannot be reached is
  named instead of looking like an empty draft, a roundup's own meeting count counts as header
  text, a cut-off script answer is asked for once more, a number printed in a claim's topic
  counts as evidence, a title is checked against the story's evidence, and a Cloudflare
  challenge page is named at once instead of after a timeout.
- `weekly run --redo VIDEO_ID` runs a meeting again even when `weekly-state.json` marks it done,
  keeps the previous run folder, and replaces the content of that meeting's episode and article
  desk items instead of skipping them. `ops/weekly-city.ps1` takes `-Redo` with `-First` and
  `-Last`.

### Writing

- `weekly run --document-briefs` writes a short brief for a meeting that has documents but no
  video, built only from that meeting's own minutes or agenda. Every paragraph must cite a
  document page, and an agenda-only brief cannot say anything was decided.
- The diarizer uses the pinned models folder when `HF_HOME` is unset, so a good weekly run no
  longer fails on an empty model cache.
- The script checker stops failing good scripts: chapter titles are headings, ordinary
  capitalised sentence openers are not names, place and program names match cited claims across
  case, possessive and plural, and "one" as an indefinite pronoun and a leading "point" decimal
  are not number errors. A person, number or fact still outside the cited claims still fails.

### City sites

- The episode player starts at 1x instead of 1.2x. The speed button still offers 1.2x, 1.5x,
  1.8x and 2x.

### Operations

- Apply worker migration `0002_newsletter.sql` before deploying the worker revision, and enable
  each city's newsletter feed explicitly.

## 1.0.0 — 2026-12-02

### Windows installer

- The release includes a signed Windows Setup that installs the pinned version and adds
  the CivicCast Brief desk shortcut. The pinned script ZIP remains available.
- Release acceptance verifies the signed Setup's hash, publisher and timestamp before
  running the Windows install and uninstall checks on that exact executable.

### Writing

- Vimeo meeting citations use the permanent watch page with a playback timestamp.

- The recap claim judge checks nearby transcript for qualifications that change the
  meaning of a clipped quote. The listener's cited quote must still support the claim.
- The recap checks caption-only given names at the start of personal actions against
  official spellings, as it does for named people later in the sentence.

- Podcast scripts recognise cited place and project labels as labels. Chapter headings can
  use a cited agenda code such as `3B` without treating it as a numeric claim. Person names
  and factual numbers still need evidence.
- The name check no longer turns a place, program or company into a person. A single capitalised
  word with no title in front now matches a record name only by exact spelling, or by a fuzzy
  surname: a school named "Apex" is no longer printed as the Board of Education member "Alex". A
  lone surname that only sounds like a record name also stays as written when the words around it
  make it a place ("at Brownton", "in Brownton", "Brownton trail"), and an exact run the meeting's
  documents print is always kept before any fuzzy match.
- A misheard name is no longer silent. A lone word that only sounds like a record name is still
  printed as written, but it now gets a `name check:` report naming the near record person ("may
  be a place or a misheard name"), so a person can check it. A near-exact surname in a place's
  surroundings ("the Larson plan", "in Larson's view") is still corrected to the record spelling,
  as before, unless a place, body or company word follows it.
- A lone misheard name in a person context now loses the name like any other: an earlier mention
  that became a label ("Dana Alix" ... "Alix"), "a resident named Alec", a person noun in
  apposition ("Alec, a resident,") or a verb only a person does ("Alec asked") makes the word a
  person, so it takes the story's role label ("A resident spoke", "The vote pleased the
  resident"). The rewrite is grammatical, or the check blocks it. A lone word followed by a verb
  an institution may also do ("Apex said it will open in May") is left as printed and blocked for
  a person to check, never turned into a record name. A word with no person context keeps the
  behaviour above, and a name inside a quotation is still reported and never rewritten.

### Home page

- `site home --count-live` counts each live city's meetings from its public feed and writes the
  note ("11 meetings since Sept. 22"). A meeting is counted once, the story and the audio of one
  meeting are one meeting, and weekly roundups are left out. A feed that cannot be read or lists
  no meetings keeps that city's typed note and says so on stderr. Without the flag the page is
  byte-identical to before.

### Operations

- `python -m civiccast_brief.site live-check --cities cities.json` (read only) reports each live
  city whose newest weekly or publish run did not reach its site: an old run with no deploy, a
  run that says nothing deployed, a failed upload, a failed deploy, items in the local feed that
  the live feed lacks, or an unreadable live feed. A run's age comes from its log name's start
  time (local time), and the newest log is the one that started last. A run still going is not a
  problem: it ends at a "deploy exit code", "nothing deployed" or "upload failed" line, or, after a
  "weekly run exit code" or "publish exit code" line, once it has not written for 60 minutes (the
  wrapper uploads and deploys after that line); a stitching error line does not end it. A later
  hand deploy that put every item on the site is accepted.
- `ops/live-check.ps1` runs that check, shows one Windows notification when a city has a
  problem, and rebuilds and deploys the home page (with `--count-live`) only when it changed.

### The weekly run

- An empty recap reply gets one immediate retry. If it is still empty, rerunning the same
  meeting retries the missing window and reuses the successful windows for the same model.
- Superior Historical Commission keeps its Town YouTube recording and adds the CivicClerk
  agenda to that same meeting. Other CivicClerk bodies in the city retain their video settings.
- Episodes use the meeting's roster when they enter the desk. Automatic runs report failed
  publication checks as run failures. The explicit review-only test keeps drafts in review.
- Site builds verify the approved desk export before assembling an episode. The export
  reports a published item that fails verification and exits with an error.
- A channel video titled with only a month and year ("Callahan House Advisory Meeting -
  November 2026") now joins that body's one listed meeting in that month on or before the day
  the video was posted, instead of being skipped as having no meeting day. A PrimeGov meeting
  before the run's first day is now read as a join candidate too, and the run reaches back two
  months so the whole month is seen.
- Two sources listing the same meeting on one day count as one day, not two matches, so a
  month title can still join it; two meetings of the body on that day block the join only when
  their titles name different kinds of sitting.
- A run with no month-title video keeps the normal two-day lookback and does not fetch two
  months of documents.
- A PrimeGov meeting from before the run is kept apart from the run's meetings, so widening the
  lookback can no longer drop a channel video or mark an in-run video a duplicate. Its agenda and
  documents now go to the video a month title joins to it.
- A title that writes a body's "&" as nothing ("Parks, Recreation Open Space") now names the
  same body ("Parks, Recreation & Open Space").
- A title that leaves out which of two bodies it means ("Longmont Housing Authority Board" for
  the Advisory Board or the Board of Commissioners) matches neither, and its line names both
  bodies instead of guessing.

## 0.6.1 — 2026-11-28

### Install

- Each GitHub release now carries `install.ps1` (pinned to that release's tag, so it downloads
  that exact version), `install.cmd`, `civiccast-brief-install-v0.6.1.zip` (both files) and
  `SHA256SUMS.txt`. Download the zip from the latest release, unpack it and double-click
  `install.cmd`. The one-line `irm .../main/install.ps1 | iex` command still works and installs
  the newest code on `main`.

### The weekly run

- `weekly run --time-budget-hours HOURS` sets how long a run may keep starting new meetings.
  The default is 6, and `0` means no budget. Once it has passed, each meeting left is listed with
  a "not started" line and runs next time; the roundup and the site build still run.
- A run starts nothing more, saves its state and skips the rest when the Windows scheduled task
  that started it has ended. It checks before each meeting and before the site build, so a
  meeting already in progress finishes first.
- The batch weekly run sets `CIVICCAST_CLAUDE_TURNS=1`, so two cities' runs on one PC take turns
  for each `claude -p` call, one Claude run at a time. The waiting run prints
  `claude: waiting for another Claude run on this PC to finish`. Desk buttons and the sign-in
  check do not wait.

### Writing

- A story's lead is the meeting's decision. A speaker's statement, a staff recommendation, a recap
  of an earlier meeting's act, procedure, or a bare result with no subject is ranked low, so the
  decision comes first when the meeting made one.
- A middle initial in a document sentence is kept whole.

### The manual

- New part 2, **How to set up**: what you need, install from a release zip or with one command,
  the desk and setup wizard, a first city, Test and Every week, and a flowchart. The later parts
  are renumbered, and their links follow.
- The weekly run, the architecture diagram and the story check now describe the changes above.

### Versions

- `civiccast_brief.__version__` and `civiccast_brief.record.__version__` now match the version in
  `pyproject.toml` (0.6.1), and a test checks both against `pyproject.toml`.

## 0.6.0 — 2026-11-26

### Tooling

- Removed the VerdictLite config (`vlite.json`). VerdictLite is no longer used here.

### The desk

- The setup wizard ends on **Everything works**: one page reads this computer, the Windows task,
  and each city's sources, rosters, test brief, weekly schedule and website, and shows OK or Needs
  work with one sentence and a link to the page that fixes it. The home page opens the wizard on a
  new install (no city yet) and stays the city list once a city exists.
- A **Set up** wizard on the cities desk walks a new install through this computer, the cities
  (typed or pasted, one per line), finding and checking their sources, rosters, and models and
  voices, for one city or a whole county's towns. Each step's progress comes from the city folder's
  files.
- A **Website** step in the setup wizard: each city's site goes nowhere, into a folder on this
  PC, or to Cloudflare in your own account, and the desk's job builds and deploys it after each
  weekly run and after you publish.
- Two more setup wizard steps: **Test** runs each city's newest meeting through its real models,
  one city at a time, leaving everything for review; **Every week** sets one schedule for every
  city and registers one Windows scheduled task (`CivicCast Brief weekly`, current user, no admin,
  no stored password) that runs `review run-due --cities DIR` every hour and at sign-in, so the
  weekly job runs with the desk closed and catches up a missed week.
- One desk can hold several cities: `review serve --cities DIR` mounts a desk per city folder
  (`DIR\<slug>\city\`, `desk.db`, `runs\weekly\`) behind one sign-in, with a city switcher and an
  **Add a city** form on the home page. A single-city desk is unchanged.
- New **This computer** page: one table says whether ffmpeg, yt-dlp, Chrome, Ollama (with the
  writer model), Claude Code and a voice engine are ready, with the fix for anything missing and
  a button to check Claude sign-in.
- The Items page shows a **Set up your city** checklist until the desk is set up: city, sources,
  check, roster, models, voices, a test meeting and the weekly schedule. Each tick is read from
  the city folder's files and the run records; the panel goes away when every required step is
  done.
- The plain desk (`desk.cmd`) has a **Weekly job** page: set the weekly run's schedule (saved in
  `weekly.json` in the city folder), see the work folder and command, and press **Run now**. The
  desk's job finds the week's meetings, publishes each brief that passes its checks on the desk,
  and leaves the rest for review.
- The Weekly job page has **Test one meeting**: it runs the newest meeting the same way the weekly
  job does (captions, recap, story and script). Everything it makes waits in Items for review,
  even if it passes its checks; nothing is published, and the website is not built or deployed
  (`weekly run --limit 1 --review-only`). A broken `weekly.json` no longer stops the desk from
  starting.
- The plain desk has a **Voices** page: choose the voice engine, the engine to retry with and each
  host's voice, saved in the city folder's `voices.json`. `weekly run` and `publish` take
  `--voices PATH` and use it for the audio step (the `--audio-engine` flags still win).

### Setup wizard fixes

- No console window opens from a task or job the desk starts.
- Find sources: fields and bodies are clearer, a title naming "Town Board of Trustees" offers one
  body, and a board page titled Committee is read as the portal's Commission.
- Rosters: a board's members are read from its own box on a page that lists every board; old
  videos and old titles, police chiefs and vacant seats are no longer read as members; every roster
  file stores the state's full name ("Colorado", not "CO").
- The Roster page has an **Add** form: add a member by hand with the link to where the name is
  printed. Removing the last hand-entered member removes its empty roster.
- The Sources page asks before it removes a source.
- The Weekly job page says whether the run puts the website online. The weekly Windows task runs on
  battery, warns before it replaces another desk's task, and leaves an open desk's running run
  alone. **Everything works** says when the Windows task runs another desk's cities.
- The Test and Rosters steps' failures found on the Larimer County walk are fixed.

### Finding meetings and records

- A Granicus or Cablecast meeting with no captions is transcribed from its audio.
- The audio fetch names CivicCast Brief, so Granicus serves the video.
- A Granicus meeting gets its HTML agenda, so the claim check has the agenda's words.
- A CivicClerk document filed under another category (Erie files a study session under
  "General") joins its meeting by the event's name.
- Laserfiche: a year folder named with the year last ("MINUTES ... 2026") is read.
- An episode on the site moves to the city's current media address.

### Names and checks

- The city's own name is never replaced as a person's name, and the episode build finds the city
  folder from a body roster too.
- The script check reads "Council", "City", "During" and "Looking" at the start of a sentence, and
  the city's own name, as no invented name.

### Known limits

- The story check tests a story's names and numbers against the story's own CLAIMS AND SOURCES
  lines, the document pages those lines cite, the roster and the official record. It does not test
  a story claim against what the meeting captions say at its time stamp, and a paragraph that
  matches no claim is checked against the closest claim. A story that passes still needs an
  editor's read.
- Setup can miss a town's agenda packets: in Estes Park it found the Laserfiche minutes folder but
  not the "Town Board Packets" and "Planning Commission Packets" folders in the same repository,
  and the town's website refuses automated readers.

## 0.5.0 — 2026-11-24

### The podcast

- Episodes are mastered at -18 LUFS (was -16) so the limiter no longer turns speech down by more
  than 3 dB; one constant gain is applied to the whole episode.

### Names and transcripts

- The script check treats a sentence-opening "Tonight" as an opener, not a name.
- The script check also accepts "Take", "We'll", "We've", "You'll", "You've", "They'll",
  "They've", "I'll" and "I've" as sentence openers, not names.

### The site

- A second meeting of the same body on the same day now gets its own episode id instead of being
  left off the site.

### Running it

- A meeting whose video is a scheduled live stream or premiere that has not started yet is
  reported as "not run: the video is a live event that has not started yet" (no longer a failure
  or exit 1) and is picked up again on a later week once it has aired.
- CivicClerk video and document requests try three times, waiting 5 s and then 15 s, before the
  weekly run gives up, so one brief server error no longer makes it miss a city's meetings.

### Staging

- A change can run on a copy of a city before the live sites. `ops\stage.ps1` runs a Dev stage (a
  copy on this PC, served on `127.0.0.1` only, with test-tone audio unless `-RealVoice`) and a
  Test stage (real voices, media under `test/<city>/` in R2, deployed to the private
  `civiccast-brief-test` Pages project). Neither tier can write the live folder. See
  [docs/staging.md](docs/staging.md).
- The Test stage finds the Cloudflare account id from the `CIVICCAST_CF_ACCOUNT_ID` environment
  variable, a `CLOUDFLARE_ACCOUNT_ID` already in the environment, or a `weekly-*.ps1` in the city
  folder, and stops before uploading anything if it finds none (the variable is empty on this PC).
- A wrangler warning on stderr no longer stops the Test stage after a good deploy.

## 0.4.0 — 2026-11-21

### The podcast

- The hosts are Pat (speaker S1) and Alex (speaker S2). A saved script that still names the old
  hosts, or carries the old spoken line, still passes the check; that line is dropped before the
  checks, the audio and the pages.
- New voice engines. Gemini TTS is the weekly run's first engine (voices Bodi and Sola), with
  Gemini Flash-Lite TTS as its own fallback model, then LFM3 through llama.cpp on the PC. The
  `audio` command takes `--engine` and `--fallback-engine`; Dia2 is still the default when no
  engine is named.
- Finished episodes land at -16 LUFS integrated and under -1.5 dBTP true peak. An MP3 whose
  decoded peak overshoots is re-mastered, and the episode's length and the chapter and transcript
  times do not move.

### Stories

- Meeting stories are written the TownReporter way: the report-local-news skill runs in its own
  folder with the record supplied, and its draft is checked claim by claim. The story leads with
  the news, prints a name only when a roster or a document holds it, and may cite document pages
  as well as video moments.
- A story can cite "p." page ranges, and a run of document pages gets one link rather than one
  link per page. One link per run of video moments works the same way.
- The check keeps true vote lines, drops a link to a video moment that does not say what the
  sentence claims, and judges each retry draft against the claims that draft was written with.
- A weekly roundup story is built from the week's meeting stories (`article from-stories`), and a
  roundup title is printed only when it passes the same check.

### Names and transcripts

- Each body's roster fills itself from the meeting's own records (the roll call in the minutes, a
  member list on the agenda) before any speaker is named, and each member keeps the record that
  printed them.
- Speaker naming fixes: a voice is not named after a member it refers to by title; a mention is
  counted separately from a named turn; the diarizer's misfiled hand-off does not take a member's
  name; a stray diarized line does not take a voice's name; a lone surname that sounds like a
  sitting member is not matched; a plural title stays in front of a checked name; a seat holder
  prints once; a meeting's name fixes apply only to its own pages.
- A portal record joins the channel video for the same meeting, and a document that failed to
  fetch is retried on the next run.

### The site

- Every story card has a picture: a frame from the meeting's own media at the story's lead cited
  moment, or an original topic graphic when there is no video. A broken download or a missing
  ffmpeg leaves the graphic and never fails the build.
- The episode player has a volume slider and a mute button, and the level is kept for the next
  episode.

### Running it

- The weekly run scripts and the live cities' settings are in `ops/`, with a nightly backup script
  and restore notes.
- Weekly runs can cap publish retries, keep finished episodes, rebuild audio that is not whole,
  and keep the right story when a meeting was posted twice.
- VerdictLite config in `vlite.json`: it records each commit's verification and never blocks a
  commit (observe mode).

### Known limits

- 56 of the 57 published caption files still label the hosts with the old names; the audio and
  episode data use Pat and Alex.
- Speaker-label checks could be replayed on only 3 of 46 published meetings, because the others
  kept no voice data.

## 0.3.0 — 2026-11-17

Eight Colorado town sites are live on [civiccastbrief.org](https://civiccastbrief.org): Longmont,
Boulder, Louisville, Lafayette, Lyons, Nederland, Superior and Erie.

### New meeting sources

- CivicClerk, eScribe and Vimeo video readers. Each reads a source's public listing, resolves the
  meeting's direct media address (MP4 or HLS), and captures the meeting from it.
- The readers are wired into the weekly finder, and `vimeo` is a new source kind.
- `meeting run` takes `--media-url`, `--captions-url` and `--title`, so a meeting from the source's
  own media address can be run directly. Video ids that begin with a dash are passed to the
  meeting command safely.

### Captions or transcription

- When the source publishes a caption file (CivicClerk's closed-caption URL, eScribe's iSiLive
  `.vtt`, a Vimeo text track), that file is the transcript.
- When it lists media but no captions (Erie and Superior's CivicClerk MP4s), the audio is fetched
  with ffmpeg and transcribed on this machine. No hosted model is called.

### Finding meetings

- Lyons Board of Trustees videos are read with a Trustees keyword, "&" is read as "and", and
  dateless videos are joined to agendas by title word and then by elimination.
- A dateless video may now join an agenda within a two-day lookback window.

### Titles and the site build

- Meeting dates written with ordinals ("1st", "15th") are read from video titles, and body names
  drop a trailing date.
- The weekly publish copies `city.json` into the episodes folder, so a city site builds from the
  run every week.

### Home page

- Boulder, Louisville, Lafayette, Lyons, Nederland, Superior and Erie were added to the home page
  alongside Longmont.

## 0.2.0 — 2026-11-14

The Longmont site is live at https://longmont.civiccastbrief.org, with an editor desk and a weekly
run that finds, writes and publishes meetings on its own.

### What's new since 0.1.0

- **Hosted site and audio.** The weekly publish builds the site and deploys it to Cloudflare Pages,
  with audio and media on R2. The front page is laid out story first, and each story stands on its
  own page.
- **Editor desk.** Sign-in, a control room with Problems, What went out and Unpublish, and a
  Redraft button. A story edited and published on the desk replaces the copy its episode was built
  with. Auto-publish holds anything that fails its checks.
- **Weekly run.** It reads each meeting's packet and minutes, and stories can cite document pages.
  It resumes after a stop, and runs two videos of one meeting only once. Undated and future videos
  wait. An episode unpublished or killed on the desk leaves the site.
- **More meeting sources.** PrimeGov, Laserfiche, CivicPlus, CivicClerk, eScribe, CivicWeb
  (iCompass), Cablecast (Reflect), OneDrive and Drive shares, web pages, and YouTube's own pages
  when other readers fail. `city find` finds a new city's sources without a model.
- **Speakers and rosters.** Board rosters come from the town's own records (PrimeGov member lists,
  board pages and meeting documents). More speakers are named, still only from printed records.
- **Voice.** Dia2 is the default voice. Step-Audio-EditX is removed.
- **Install on another Windows PC.** `install.ps1` / `install.cmd` installs everything in one step
  and writes `desk.cmd`. A fresh Windows runner on GitHub tests it.
- **Station and PC worker.** The station runs the desk at `/desk` and the weekly job on a schedule.
  A Windows PC worker can fetch captions and make audio for a cloud station.
- **Email sign-up worker** (`worker/signup`, double opt-in) is built and tested. It is not on the
  Longmont site and not connected to a sending account yet.
- **Docs and landing page.** A user manual for new users, editors and technical users, with
  architecture diagrams, and a project page at https://scottconverse.github.io/civiccast-brief/.
  The README is rewritten.

### Not in this release

- No Apple Podcasts or Spotify listing and no Brevo sending account yet.
- `docs/run-on-hostinger.md` has not been run on a Linux server.

## 0.1.0 — 2026-11-07

First release: a public meeting video in, a cited recap, a two-host podcast episode and a static
city site out.

### What it does

- **Capture and transcript.** Pulls a meeting (YouTube or Granicus) through TownRecord and makes a
  transcript with speaker turns. Speakers are named only from an exact roll-call match; everyone
  else stays "unknown".
- **Cited recap.** Every claim carries a verbatim quote and a time in the meeting video. A checker
  drops claims it cannot match.
- **Two-host script.** Maya and Theo talk through the recap. A no-new-claims checker refuses lines
  the recap does not support.
- **Audio.** Step-Audio-EditX is the default voice; Dia2 is the backup, and Chatterbox is also
  available. Output: MP3 at -16 LUFS, chapters, and a VTT transcript.
- **Producer screen.** A local page where a person reads, edits and approves each episode. Only
  approved episodes can be exported.
- **Site and feed.** A static site per city (episode pages, transcripts, search, corrections,
  sitemap) and a podcast RSS feed.

### Not in this release

- Hosting the site and audio online, Apple Podcasts and Spotify listings, and email sign-up are not
  built yet.
