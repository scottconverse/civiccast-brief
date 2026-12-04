# Publisher newsletter acceptance

`acceptance.py` executes the publisher workflow headlessly against real approved Longmont publication input. It creates two independent desk databases and owner accounts: a funded publisher and a library with funding disabled. Existing production input is copied read-only, JSON hashes are compared before and after, and no production settings are changed.

Each operator uses the authenticated desk's real form endpoints to choose the December 1 council story as lead and the November 17 council story second, enter the same local masthead and introduction, preview, send a test, schedule, and export. A real owned loopback SMTP server receives the actual multipart MIME message. A normal `build_site(... publisher_db=...)` exports the edition, and owned loopback HTTP servers deliver the issue archive, selected story URLs, rate card and placement pages. Editorial article HTML must match exactly among preview, received MIME, worker feed and public edition. The separate operators' item payloads and intro must match after normalizing their isolated local site addresses.

The funded publisher adds an explicitly approved, date-bound labeled sponsor, a publisher-set $75 rate, booking contact and publisher invoice URL. The library follows the same editorial workflow with sponsorship disabled and no commercial placement or proof-of-placement language. Each edition retains 118 evidence links. Newsletter signup uses explicit separate newsletter purpose and confirmation wording. No episode-alert subscriber is imported by this acceptance script.

Run with the candidate's source on the Python path and a fresh output folder:

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) src
C:/dev/civiccast-brief/.venv/Scripts/python.exe evidence/publisher-newsletter/acceptance.py --out C:/dev/civiccast-brief-scratch/newsletter-acceptance-UNIQUE *> C:/dev/civiccast-brief-scratch/newsletter-acceptance-UNIQUE.log
```

The output retains each operator's `received.eml`, `reader.html`, `preview.html`, `public-edition.html`, isolated desk DB, local static output and funded `rate-card.html` / `placement.html`. `report.json` records source hashes, candidate module hashes, ordered items, recipient identities, MIME hashes and assertions. `ownership.json` records process identity, start time, loopback SMTP port, disk headroom, expected terminal result and cancellation method. `terminal.json` confirms all owned listeners closed. The output folder can contain copied local source artifacts and is deliberately outside the repository.

## Executed result

PASS on candidate `489b06361a1751a4ec5662f1b6efeea6a2674fd8` at 2026-12-04 00:55 UTC (December 3 local). The run completed with two independently authenticated operators, two real captured SMTP messages and all assertions passing. Source and candidate module hashes remained unchanged during execution. Exact machine-readable evidence is retained in `result.json` and the local artifact directory `C:/dev/civiccast-brief-scratch/newsletter-acceptance-20261203-d/`. Both HTTP servers and the SMTP server closed; the script exited zero. Runtime disk headroom was over 38 GB.

The funded MIME SHA-256 is `51a08b9c496d9eb819a19b417107b00c67b2d742e9230b27382c8979adc7590c`; library MIME is `49be0f44653764c1821a3bda54ec240370519ee0de2f996fda3ac62dd7a0f64f`.

Ruff check passed for `evidence/publisher-newsletter/acceptance.py`. No full test suite ran in this workstream.

## Verification and limits

- Actual authenticated UI request handling is exercised with in-process ASGI TestClient. This proves the forms and backend flow; it is not an observed novice usability study or visible-browser layout evaluation.
- Test-to-self uses real SMTP sockets and stored MIME, entirely within the owned local sink. No external provider or real inbox is contacted.
- Scheduling and the normal publisher feed handoff are executed. The build clock advances five minutes to verify the due archive. Confirmed-subscriber delivery, separate purpose consent and transport behavior are covered by the signup worker tests; this script does not claim a real scheduled provider send.
- Official evidence URLs are preserved and compared. The script does not fetch external recordings or documents to reconfirm availability.
- The already-published local site is established before newsletter editing. The explicit newsletter-only export also has its own separate output directory, so it cannot seed an unmarked normal site build folder.
- No production deployment, publication, sponsor contact, payment, real subscriber email, release, merge or push occurs.

Scott's test rule: after a fix, run only named failed tests and changed-file tests. The coordinator runs the full suite once at the end, with another full run only after fixing a new final-suite failure. Long jobs run with a log; inspect summary and failures only. This acceptance script does not run the full suite.

## Scheduled archive listing correction

The initial exporter omitted future edition links from the archive index. That left the archive listing stale after scheduled delivery until another build, despite the public edition page existing. Reproduced with `test_future_archive_entry_can_appear_without_another_export` before fixing it. Future edition links are now exported hidden with their publication timestamp. A self-hosted `assets/archive.js` reveals them on initial load or at the scheduled time without changing the static file. Already due entries remain visible, invalid dates stay hidden, and a no-JavaScript fallback explicitly identifies scheduled editions and dates. Both the normal builder and standalone newsletter export include the asset. Newsletter email/article rendering is unchanged; existing SMTP and reader parity evidence remains applicable.

Named affected checks: `tests/review/test_newsletter.py`, `tests/review/test_newsletter_desk.py`, and `tests/site/test_publisher.py`. Deterministic Node fake-clock coverage verifies hidden-before-due, automatic reveal at due, and later reload visibility. The coordinator also performed actual headless Chrome DOM acceptance, retained at `C:/dev/civiccast-brief-scratch/archive-clock-acceptance-20261203/result.json`, without a static rebuild. Final full-suite ownership remains with the coordinator.

## Authorized hosted follow-on

[Hosted verification](hosted-verification.md) records actual Cloudflare cron delivery and independent external Gmail inbox receipt of both funded and library editions, source/version correlation, the runtime redirect fix, unsubscribe and completed temporary-resource cleanup. The local SMTP evidence above remains valid for unchanged editorial rendering. The final combined Python rerun remains blocked by an older enforced test hook; see STATE.md for the exact remaining action.
