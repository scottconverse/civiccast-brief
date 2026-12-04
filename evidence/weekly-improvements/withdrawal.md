# Last published story withdrawal

At base b092be5, the desk's Unpublish action changed the only article to Held. The regular weekly publisher removed the story input JSON but stopped at "no episode is published yet." The prior index stayed at its old timestamp, and the original story still had a generated page. Both operations scripts require an index written during the run before deploying. The site builder also rejected approved-empty input.

The fix lets a generated output folder rebuild with zero approved items. The output marker proves that the site builder owns the folder. The marker remains in place while rebuilding so an interrupted rebuild can be retried. The normal build removes stale pages and writes a new home page, search index, sitemap and feed. The weekly publisher still skips an empty site that has never been built. The wrapper freshness conditions need no code change.

## Isolated local delivery

Used the Dec 1 Longmont Council article from the desk after querying the live database read only. Copied the city configuration, run records and cached image into an isolated case with a fresh desk and only that article. A signed-in FastAPI client submitted the authentic Publish and Unpublish actions. The real `python -m civiccast_brief.weekly publish` CLI ran after each action. Python's loopback HTTP server served the copied output and was stopped when the test ended.

| Observed check | Never published | Published | After withdrawal |
| --- | --- | --- | --- |
| Publisher exit | 0 | 0 | 0 |
| Home | 404, no index written | 200 | 200, empty message |
| Original story URL | N/A | 200, story headline present | 404 |
| Search index | N/A | One result | 200, zero results |
| RSS feed | N/A | Zero items for the story-only baseline | 200, zero items |
| Sitemap | N/A | N/A | Old story path absent |

Original path on staging was `/stories/2026-12-01-longmont-city-council/`. The actual index modification time was later than the publisher start. PowerShell parsed and exercised the real freshness condition in both `ops/weekly-city.ps1` and `ops/publish-city.ps1`. Each accepted the fresh index and rejected a stale index. The hosted Test setup uses a shared city branch and a full copy of that city's working state. No separately isolated hosted branch was verified, so transport acceptance is loopback HTTP only. The production checkout and city folders were untouched.

Local evidence under `C:/dev/civiccast-brief-stage/withdrawal-20261203/` includes `verify.py`, `http-result.txt`, stage logs, and `case-5qvuf9vm` with the final output.

## Automated checks

- At b092be5, `tests/weekly/test_weekly_withdrawal.py` reproduced the stale index after a successful desk withdrawal and successful JSON pruning.
- After the fix, `python -m pytest tests/weekly/test_weekly_withdrawal.py tests/weekly/test_weekly_run.py tests/site/test_build.py -q --tb=short` passed all 95 tests.
- After retaining the output marker throughout a rebuild, `python -m pytest tests/weekly/test_weekly_withdrawal.py tests/site/test_build.py -q --tb=short` passed all 15 affected tests. The loopback delivery and both wrapper condition checks above ran against this final implementation.
- Ruff lint and format checks passed for the three changed Python files. Full-suite execution is owned by the coordinator.
