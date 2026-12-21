# CivicCast Brief editor desk — Design

## Direction

1. The desk is a **blue-line reading copy**: an ordered, cool-toned newsroom proof for one editor to read and clear, not a control panel or a wall of cards.
2. A deep cobalt-navy shell sits over a pale blue-grey ground; stories sit on a white reading sheet, while amber, green, red, and blue carry only state meaning.
3. System sans sets the desk, Georgia sets the story itself, tabular numerals hold the facts, and monospace is reserved for commands and logs.
4. Reader first: an item opens with a plain “why this is waiting” callout, then the story at a readable measure, then a decision bar that says what each action does.
5. The signature move is the **docket strip**: a compact ruled metadata row repeated across cities, queues, and items so the editor always sees the meeting, body, date, kind, and check state being judged.

## Direction contract

**THESIS:** The editor should read a civic story like a reader before deciding its fate. This replaces the incumbent admin-table presentation—compact rows, raw state words, and edit fields ahead of the story—without turning the desk into a faux newspaper or a generic card dashboard.

**OWN-WORLD:** Restrained cool palette with committed navy/cobalt chrome: `#0d3048` brand ink, `#0b5bab` action blue, `#eaf0f4` blue-grey ground, `#ffffff` reading sheet, `#13252f` ink, and semantics for review (blue), held (amber), published (green), and killed (red). Type is system sans for the desk, Georgia for story prose, tabular numerals for metadata, and monospace only for commands/logs. Components have square-ish 6px corners, full borders (never side stripes), generous reading measure, and a docket strip as the recognizable move.

**STORY:** “I can see what needs me, why it is waiting, and what it actually says. I can then publish, hold, or kill with no guesswork, and every other page uses the same calm vocabulary.”

**FIRST VIEWPORT:** A full-width navy brand bar with a plain city switcher and desk navigation; below it, the city queue leads with “Waiting for you” cards and their plain-language reasons. On an item, the top of the viewport is the docket strip and a full-width “Why this is waiting” callout, followed immediately by the story sheet at 68ch; the decision bar follows the story with labelled outcomes.

**FORM:** Code-led Operate surface. Candidate 6 of 7 own grounded directions (the blue-line reading desk). `seed:f6394e9e3e1e09d6`.

**FINISH:** “unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance”

## World weighing

- **Darkroom exposure record:** declined for product clarity—the hatching and exposure scale would make a civic story harder to read. Kept discipline: state is encoded by label and rule, never by colour alone.
- **Pocket timetable:** competitive on density, but a single type size and raked rack fight long-form reading. Kept discipline: a tight, tabular metadata rhythm for the docket strip.
- **Airport wayfinding:** competitive on action clarity, but signage scale is too loud for a private desk. Kept discipline: actions state the next step in plain words and stay visually distinct.
- **Warm consumer app surface:** declined for distinctiveness; rounded cards and a bottom bar do not fit a desktop editor. Kept discipline: friendly labels and one dependable action accent.
- **Streaming catalog wall:** declined—poster-wall focus patterns turn a reading task into browsing. Kept discipline: one clear primary focus per view.
- **Cassette J-card:** declined—handwritten ephemera and side-flip theatre hurt legibility and trust. Kept discipline: a clear front-to-back rhythm from story to decision.

## Surface rules

### Light and dark

Light is the cool daylight desk (pale blue-grey ground, white story sheet). Dark follows `prefers-color-scheme: dark` with an ink-blue ground, lighter blue-black panels, pale ink, and the same semantic roles. Body text and placeholders hold at least 4.5:1 contrast; focus is visible at 3:1 or better. Selection and caret use the accent palette.

### Type

- UI and headings: `"Segoe UI", system-ui, -apple-system, BlinkMacSystemFont, sans-serif`, fixed rem scale from 0.875rem to 2rem, never fluid.
- Story prose: `Georgia, "Times New Roman", serif`, 1.125rem / 1.7, maximum 68ch. Georgia is used for reading copy, not as a display costume.
- Metadata and quantities: `font-variant-numeric: tabular-nums`.
- Code, paths, commands, and run logs: `ui-monospace, "Cascadia Mono", Consolas, monospace`, used only where the content is code or machine output.

### Colour and state

- Action blue is for primary actions, links, focus, and selection only.
- `review` is blue: waiting for an editor decision.
- `held` is amber: set aside, not on the site.
- `published` is green: live and exportable.
- `killed` is red: excluded until edited or redrafted.
- Errors use the red family; successful notices may use green; informational notices use blue-grey.
- Status badges always carry words, so colour is never the only signal.

### Layout and components

- One page shell, max 76rem; prose column max 68ch; story sheet 3rem maximum padding at desktop and 1rem on narrow screens.
- Header: navy bar with brand block, city switcher (keeps the visible `City:` label and exact `All cities` link), desk navigation, and sign-out.
- Docket strip: full-width bordered metadata row using `<dl>` or a compact list; no decorative numbers or kickers.
- Callouts and notices: full border, tinted ground, 6px corners; no left border or inset stripe.
- Buttons: one shared family; primary is filled action blue; destructive actions use the red family; all have hover, active, focus-visible, busy/disabled states. Standard HTML controls remain standard controls.
- Forms: labels above controls, 1rem separation, bordered fieldsets with a clear legend, 40px minimum control height, full-width fields where the typed value is long.
- Tables: wrapped in a horizontal scroll container, clear header row, tabular numbers, quiet row rules; not every table needs a card around it.
- Detail disclosures: use native `<details>` for secondary editing, diagnostics, and long metadata; summaries name the content.
- Responsive: structural changes at 48rem—header nav wraps, decision bar stacks, form rows become columns, tables scroll; type does not shrink fluidly.

### Copy

Use the editor's own plain English: “Waiting for you”, “Why this is waiting”, “What went out”, “Edit text”, “Decision”, “This holds the item off the site”, “This removes it from export until you bring it back”. Keep existing notices and tested labels where they carry facts, and state the effect of each decision before the button.
