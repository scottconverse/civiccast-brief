# QuorumRelay in CivicCast Brief

The candidate pins `quorumrelay==0.1.0.dev11` to the included wheel, SHA-256 `93c1736ab71bc1310c371d44a2a01d56425621625f012c8e4bc0ef4eddc25551`, built from core commit `b71e9450b1742c1f87d5c7cdcb5cf212381cebed`. The lockfile records that exact hash. The package retains 31 provider families and 34 baseline source/input pairs; those counts are parsing coverage, not a claim that every provider has complete live discovery, native search, export or writes.

## Account read fields and limits

CivicPlus Essential uses provider `municode-meetings`, origin `https://meetingsgov.devmunicode.com` (the documented dev host only), and an explicit application-owned namespace. TelVue uses provider `telvue`, origin `https://connect.telvue.com`, and an explicit account namespace. Leave their source `options` empty unless configuring an existing SDK-supported download origin; do not put credentials in source options, saved files, fetch forms or request JSON.

Essential fetch fields are `api_resource: meeting|item|multimedia` with a supplied `external_id`, or `api_resource: collection` with explicit nonnegative `offset` and exact `filters`: `Words`, `CreatedMeetingFromDate` and `CreatedMeetingToDate` (each `{Day, Month, Year}` integers), `ArchivedState` (`-1`, `0`, `1` or `2`), and `MeetingTypeIds` string array. No offset stride or response envelope is guessed. Meeting/item/collection responses whose schema is undocumented remain exact raw partial captures without inferred normalized meetings. Multimedia preserves the documented structure and supplied parent meeting relationship. No exact native text-search semantics are claimed for Words.

TelVue fetch fields are `api_resource: media|videos|playlists`; only media and playlists accept an optional decimal `external_id`. The SDK preserves transcript text, chapters, provider IDs, source metadata and unknown fields. API listing pagination/end conditions and account visibility remain unverified. A media upload date is not inferred to be a meeting date.

Trusted Essential credential configuration is keyed by `municode-meetings` and requires `origin`, `tenant`, exact `namespace` (or `allowed_namespaces` list), and `token`. TelVue is keyed by `telvue`, with the same binding fields plus `access_key` and `secret_passphrase`. `tenant` must exactly match this application's context tenant described below. Both APIs fail closed for mismatched origin, tenant, namespace, revoked grants and redirects. No token is issued by these consumers, and no test account credentials are included.

Wistia uses `https://api.wistia.com/modern/medias`, its existing SDK-derived namespace, optional source `options.page_size` and `options.folder_id`, and private `wistia_token`. The SDK offers media listing/detail, supplied captions, and bounded native media/transcript-excerpt search; consumer search screens described here search captured local records. Neither complete transcript availability nor live account acceptance is implied. Legistar read credentials use `legistar_token`; Repository v2 reads use `laserfiche_token`. Provider write credentials are separate provider dictionaries governed by server policy.

## Evidence boundaries

Synthetic fixtures verify shared parsing, identity/state handling and consumer integration without mutating a live vendor. Account credentials, tenant-specific permissions/enums and live write/readback acceptance remain absent. Keep partial results, unknown bodies/dates, unavailable attachments and raw captures visible; do not call them complete catalogs or successful content generation. Human review and existing publication controls remain required. This branch is a draft integration candidate, not a release or publication request.

## Configure and use Brief

Run `uv sync --locked` from this repository. The vendored wheel is installed in the project environment; no shared service or Townlight Runtime is started. Start the existing local review desk with `uv run python -m civiccast_brief.review serve --db PATH --city CITY_FOLDER`. The Sources page offers kind `connector`, provider, URL, optional namespace, supported baseline or additional SDK-advertised saved input format, city-relative capture, bodies, and validated options JSON. Source configuration remains in the city's `sources.json`; connector state/evidence lives under `.connectors/state.db`. Saved captures must resolve inside the city folder, including junction checks. Normal source bodies/date windows remain consumer selections rather than completeness claims.

The Connectors page supports discovery into the existing weekly/producer pipeline, exact local phrase search, evidence export and separate explicit write planning/commit/receipts. Its Authorized account fetch form accepts only the documented `api_resource`, `external_id`, `offset` and `filters` fields above. Account captures without a known meeting/date remain evidence; they do not invent a completed meeting recap.

Pass private credentials through an operator-selected environment variable using `--connector-credentials-env NAME` on the desk or `--credentials-env NAME` on `python -m civiccast_brief.connectors`. The environment variable contains the trusted SDK credential JSON object. Brief derives its account context tenant as SHA-256 of the case-folded resolved city-folder path; operators can inspect `CivicSources(city).context.tenant` locally before configuring the exact credential binding. Do not share or commit the credential values. `CivicSources(city, credentials=...)` is the equivalent in-process integration.

The connector CLI supports discover/search/export/plan/commit/receipt; account fetch is available through the local desk and `CivicSources.fetch_account`, not a guessed CLI command. Discovery requires source ID, explicit first/last dates and review DB. Exports use `--out` and refuse to overwrite existing files. ZIP/JSON/JSONL retain exact captures and consumer evidence; CSV/iCalendar are projections with losses. Document extraction, captions, metadata-only evidence, source failures and producer edits keep their existing distinctions. Supplied recording bytes are retained as evidence and in attachment-inclusive exports; recording-only input does not imply a transcript or completed recap. A captured attachment on another origin requires an explicit `options.download_origins` list of exact HTTP(S) origins.

Provider writes are disabled unless the operator explicitly enables the separate controls (`--connector-writes` on the desk or `--enable-writes` on the connector CLI) with suitable private server policy. Planning does not mutate; commit requires the exact reviewed plan hash, and ingestion does not call commit. Receipt retrieval uses the same explicitly enabled write controls and current provider credential authorization. A configured synthetic native-adapter check covers plan, producer/hash guards, commit/readback, duplicate suppression and receipt retrieval; live test-tenant acceptance remains not run. Source evidence enters review with checks incomplete; approval and existing publication flows are unchanged.

The local dev11 test package retains the original formats and adds bounded current public layouts/search forms, with 42 additive parser hooks and 15 native-search handlers. These apply to evidenced source routes and preserve partial coverage, unknown fields and mixed record kinds; they do not establish complete upstream catalogs or live vendor write acceptance. The unchanged application review, durable record, restart and export workflows retain their earlier acceptance evidence; the exact dev11 installed checks are recorded separately.

Dev8 corrects stale implementation labels for already-implemented routes. Executable SDK modules equal dev7 except the version label and capability data; existing dev7 application-workflow evidence is reused with targeted installed version/capability checks. This metadata correction does not promote complete catalog or live write acceptance.

## Current application source: supplied text without files

An explicit SDK `unsupported` attachment result is retained separately from retryable
attachment failures, with its declared link and explanation. Evidence remains partial
and unapproved. When no usable supplied captions remain, the weekly run saves an
evidence-only result rather than requesting retries or starting a recap from a player
link. Usable supplied captions can continue through the existing review workflow;
other attachment failures retain their existing retry behavior.

The review stage uses supplied SDK text segments when no downloaded document has readable paragraphs. Each excerpt keeps its supplied citation, or the record's citations when the segment has none; native prose does not receive an invented PDF page number. The full segment provenance remains in connector evidence. Only records with neither readable document paragraphs nor supplied text receive the metadata-only message. These excerpts remain unapproved review evidence with checks incomplete, and producer edits remain protected.

This application-source correction does not change the historical pinned dev8 wheel. Source-only verification used a saved Novus MeetingView capture with native text and no document files: the existing review item was updated, reopened and retried without duplication or publication. It is separate from installed-candidate acceptance and from transcription or generated reporting.

The dev11 pin is a local test candidate, not a published release or full-provider completion claim. Its installed-pin connector/review evidence is recorded separately from the historical dev8 and source-only observations. Vendor-documented synthetic execution satisfies the covered provider outcomes; it does not claim live transactions.

Current application source validates connector choices against the running library's provider catalog while preserving previously accepted baseline formats. With the integrated reader source, the Sources screen can select, save and reopen Cablecast sources using its advertised saved formats. The preserved dev11 wheel does not advertise Cablecast; changing this application source does not upgrade that wheel or establish a Cablecast producer-review/media workflow.

Current-source verification also replays captured Cablecast show 746 through `CivicSources.discover`, application-owned SQLite persistence and reopening, cited metadata search and ZIP readback with provider network denied. The exact capture and supplied recording link survive; no recording bytes, transcript or producer-review item are created by this saved metadata check. The case explicitly skips with the older package that lacks Cablecast, and remains separate from installed-package acceptance.

The [unsupported-attachment verification receipt](verification/unsupported-attachments-2026-11-14.json) records the focused reproduction, actual weekly/review workflow checks and local required Python suite. It distinguishes current-source checks from installed-package acceptance.
