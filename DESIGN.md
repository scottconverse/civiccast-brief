# CivicCast Brief editor desk - Design

## Direction

The desk is a quiet newsroom front page: warm paper, a fixed side rail, heavy ink, square controls, and one yellow action. It borrows the composure of a TownReporter-style editor desk without borrowing its product name, rules, or code.

The editor should be able to answer three questions in the first viewport: what needs me, why did it stop, and what does the reader actually see? The hub is one desk over every city; a city's existing pages stay available as a secondary row under its name.

## Visual system

### Tokens

Light is the daylight paper desk:

| Role | Token | Value |
| --- | --- | --- |
| Ground | `--ground` | `#fffdf7` |
| Side rail and quiet panels | `--side` | `#f6f2e7` |
| Primary ink | `--ink` | `#111111` |
| Secondary ink | `--ink-2` | `#3a3a3a` |
| Rules and borders | `--line` | `#d8d3c4` |
| Action fill | `--yellow` | `#ffd23f` |
| Text on yellow | `--on-yellow` | `#111111` |
| OK / published | `--ok` | `#1e6b34` |
| Warning / held | `--warn` | `#8a4b00` |
| Danger / killed | `--danger` | `#b3261e` |

Dark mode follows `prefers-color-scheme: dark` with the night values from the reference desk:

| Role | Value |
| --- | --- |
| `--ground` | `#1b1916` |
| `--side` | `#27231f` |
| `--ink` | `#e8e6e1` |
| `--ink-2` | `#bdbab3` |
| `--line` | `#3b3631` |
| `--yellow` | `#e6c35c` |
| `--on-yellow` | `#111111` |
| `--ok` | `#9fd4a8` |
| `--warn` | `#f0b27a` |
| `--danger` | `#f0998c` |

Yellow is a **fill only**, never text or a border. Black text sits on every yellow fill, including dark mode. Status always includes a word; colour is never the only signal.

### Type

- UI and headings: `"Bricolage Grotesque"` at weights 500, 700, and 800, with the system sans stack as fallback.
- Story prose and plain-language reasons: `"Literata"` at weights 400 and 500, with Georgia and a serif fallback for reading.
- Machine details: the system monospace stack, used only inside closed technical disclosures.
- Fonts are served from the desk itself as local WOFF2 files from a fixed allow-list. The CSP allows `font-src 'self'` only. There are no external font, script, or image requests. The WOFF2 files and their OFL licences ship inside the Python package alongside `desk.js`.

### Surface and form

- Square corners everywhere: `border-radius: 0`.
- 1px rules and borders only; no shadows, gradients, glass, or card chrome.
- Light pages sit on `--ground`; the sidebar and quiet panels sit on `--side`; reading sheets are bordered and unfilled.
- Buttons and links are real `<a>` and `<button>` elements. Primary actions are filled yellow; destructive actions are red-outlined; every focusable control has a visible 3px `:focus-visible` outline.
- Minimum control height is about 2.4rem. Forms keep their existing names, actions, and tokens, with labels above inputs.
- The layout is responsive from phone width up. At 48rem and below, the hub rail becomes a top navigation block, two-column rows and the story layout stack, and the fixed action bar stacks without covering the page bottom.

## Hub frame

Every signed-in hub page uses the same left rail:

1. **CivicCast Brief** with a yellow **Editor's desk** tag.
2. **Today** with the all-city waiting count (items in `review`).
3. **Held**, **Killed**, **Published**, and **Cities** with their true all-city totals.
4. A 1px line.
5. **Settings**.
6. **Sign out** at the bottom.

The current destination is marked with `aria-current="page"`. Counts come from a read-only scan of every city's `desk.db`, so a city whose desk has not been opened is still counted without starting its weekly job, publishing, or scheduling anything. A city that cannot be read is named in an alert; the readable cities and their counts still render.

On a city page, the city switcher sits above the city name and the city's existing pages sit in a plain secondary row directly under the name: Items, Weekly job, Newsletter, Sources, Roster, City, Models, Voices, and This computer. A single-city desk has no hub rail: it uses a compact top header with the same brand, tokens, typography, and working local links.

## Pages

### Today (`/`)

The date and `all N cities` sit above one headline: `N stories need you.`, `1 story needs you.`, or `Nothing needs you.` With no story waiting it says `The site needs you.` when a story's place on the site is not what the editor decided, and `Could not check every city.` when a city could not be read. The stories whose place on the site is wrong are listed above the waiting ones, under **The site does not show what you decided**.

Every `review` item from every readable city appears in one list, newest `updated_at` first, drawn with the shared story row below. The first row is shaded and tagged **Next**. When nothing is waiting, the page says so and links to Held and Published. Failed cities are named above the list without suppressing the rest.

### The story row (Today, Held, Published, Killed, and a city's Items page in the hub)

Every decision is made on the list. One macro file (`_story_row.html`) draws every row:

tick box | status tag, city, body, date | headline | plain reason | buttons at the right.

| State | Buttons |
| --- | --- |
| Waiting | **Read**, yellow **Publish**, **Hold**, **Kill** |
| Held | **Read**, yellow **Publish**, **Kill** |
| Published | **Read**, **Unpublish**, **Kill** |
| Killed | **Read** only (and no tick box) |

Rows are compact, with the buttons on one line on a wide screen and under the text on a phone. The reason is one line, and wraps on a phone or when the row is open. Single presses do not ask first.

**Read in place.** **Read** and the headline reload the same list with `?read=slug:id` and land on that row, with the whole story open under it from the same partial the story page uses (`_story.html`). The open row's **Close**, **Edit** (the story page's edit form), and decision buttons stay in view in a sticky bar while the story scrolls. One story is open at a time. An unknown value opens nothing.

**The strip over a list** stays at the top while scrolling: **Select all shown**, `N selected`, then the presses that fit that list (waiting: Publish, Hold, Kill; held: Publish, Kill; published: Unpublish, Kill). Bulk Publish, Unpublish, and Kill ask first, naming the count and what happens. With nothing ticked, the desk says `Tick at least one story first.`

**After a press** the desk returns to the same list (tab, city, and length) at the next row, with nothing open, and a message that stays at the bottom of the window: `Killed: <headline>.` or `Killed 94 stories.` Each story that could not be changed is named with its reason in an alert; the others still go through. A story whose state changed since the page was shown is left alone. The message is kept by the desk; the address carries only a random key.

List presses are `POST /stories/{publish|hold|kill|unpublish}`. Each story goes through its own city's desk, exactly as the story page's button does, and each city whose public pages changed is told once.

### Story (`/c/<slug>/items/<id>`)

The top bar has a square back button named for the list the story belongs to: **<- Today**, **<- Held**, **<- Published**, or **<- Killed**. When the item is waiting for review, it also shows `Story N of M · City` in Today order.

The page is two columns:

- **Left:** `Why it stopped` in plain language, the meeting body and date, and closed native `<details>` for raw check text, item data, and history. Raw logs, file paths, and IDs never appear in the main view.
- **Right:** the story as readers will see it, in Literata on a bordered reading sheet. Articles show headline, dek, sections, and paragraphs. Episodes keep the recap, speakers, and a closed Podcast script disclosure.

A fixed bottom bar keeps the decision in view: yellow **Publish**, **Edit**, **Hold**, and red-outlined **Kill** for a waiting story. The short note beside them keeps the existing `publishes_now` wording: either the desk starts publishing about 30 seconds later, or the item goes out with the next weekly run. **Edit** opens the existing edit form in place (`?edit=1`). Redraft appears only when a writer is connected. Episodes keep their audio regeneration action and audio request history.

### Waiting-story actions

From a waiting story in the hub, Publish, Hold, or Kill opens the next waiting story in Today order. A short notice at the top says `Published: <headline>.` (or `Held:` / `Killed:`) and links back to the item so a wrong click can be reversed. After the last waiting story, the desk returns to Today with the same notice.

A press on a list returns to that list, as above. An item that was already held or published stays on its own page after an action. Errors stay on the story, show the error, and keep typed edit text. A `next` value is an allow-listed word (`""`, `next`, or `today`), never a URL.

### Held, Published, and Killed (`/held`, `/published`, `/killed`)

Each is one list over all cities, newest first, with plain GET city-filter links that work without JavaScript, drawn with the shared story row. Held adds tabs with counts: **All**, **Did not run**, **Held**, **Old stories**. The tab and the city are both in the address and combine. All keeps the three kinds in that order under their headings.

A page shows at most 200 rows, states `Showing X of Y.`, and offers a working **Show more** link until every matching item is visible. Counts and paging are never silently truncated.

### Cities (`/cities`) and Settings (`/settings`)

The Cities page lists every city with its waiting-for-review, held, and published counts. The whole row is the link to the city. **Add a city** is a closed disclosure below the list.

The hub Settings page is a plain index: Set up, This computer, and each city's settings links. The city route `/c/<slug>/settings` keeps its existing Models page and does not collide with the hub `/settings` route.

### Sign-in and remaining pages

Sign-in, the setup wizard, Weekly job, run output, newsletter, sources, roster, city, models, voices, and single-city screens all extend the same base. The base supplies the tokens, fonts, square controls, notices, forms, tables, disclosures, and focus states; existing routes, field names, actions, and tokens remain intact.

## Copy and reasons

Plain-language reason mapping lives in `review/plain.py`. The codes seen on the desk map to sentences an editor can act on:

- `headline name: name 'X' is not in the cited claims` -> the headline names a person not in the cited claims.
- `news_lead` -> the headline, dek, or first paragraph does not state the meeting's biggest news.
- `record_term` -> a name, number, or item does not match the meeting documents.
- `uncited_page` -> a paragraph from a document brief does not cite a document page.

An unknown report code gets an honest general sentence, with the raw report preserved in the closed Check details. The desk never says a check passed when `checks_passed` is false, and never attributes a system/automatic hold to Scott. Manual holds say the editor set the item aside.

## Accessibility and interaction

- Skip link, visible focus, keyboard-reachable links and native controls, and semantic headings.
- All primary flows work without `desk.js`; the script supplies busy-state feedback, **Select all shown**, the `N selected` count and labels, and the confirmation before a bulk press. Without it, ticked presses still work but do not ask first.
- Native `<details>` keep technical material closed until asked for; summaries name what they open.
- Status uses text plus colour; notices use `role="status"` or `role="alert"` as appropriate.
- No raw IDs, file paths, command names, or log text in the main reading and decision view.
- Reduced-motion preferences disable smooth scrolling and animation.
