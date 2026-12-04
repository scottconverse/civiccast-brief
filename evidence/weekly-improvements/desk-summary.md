# Per-city weekly desk summary

The Control room and Weekly job page show the latest finished weekly run. They use the station's completed weekly row or a newer finished per-city operations log under `live/logs` beside the city's desk database. Test and publish-only jobs do not replace the weekly result. The summary links new and held items, shows work waiting for evidence or audio, surfaces failure messages, and lists previously processed meetings separately. Website delivery is shown separately from desk publication.

## Dec 3 examples

Rendered both city Control rooms through a signed-in headless client using copied logs and temporary SQLite backups from read-only connections. Both returned HTTP 200 and matched the following assertions.

| City and run | Newly published on the desk | Waiting | Held | Needs attention |
| --- | --- | ---: | --- | --- |
| Longmont, 06:00 | Museum Advisory Board episode #48 and article #49 | 5 | 0 | Library Advisory Board script write failed. Weekly roundup script repair failed. |
| Boulder, 08:00 | 0 | 2 | Weekly roundup article #37 | Weekly roundup article stage failed. Its item reports a headline name absent from the cited claims. |

Longmont's Dec 1 Council ran earlier. The desk recorded its article #47 as published Dec 2 at 16:15 MST, the Dec 3 log says `done in an earlier run`, and its story file remained in the site build. The meeting appears under earlier runs and the article does not count as a new publication. Historical export skips for held or killed items do not count as current holds. Both Dec 3 runs recorded weekly exit code 1 and deploy exit code 0.

- Longmont: `C:/dev/civiccast-brief-scratch/weekly-real/live/logs/2026-12-03_0600.log` and `C:/dev/civiccast-brief-scratch/weekly-real/desk.db`.
- Boulder: `C:/dev/civiccast-brief-scratch/weekly-boulder/live/logs/2026-12-03_0800.log` and `C:/dev/civiccast-brief-scratch/weekly-boulder/desk.db`.

## Verification

- `python -m pytest tests/review/test_weekly_summary.py tests/review/test_weekly_job.py tests/review/test_desk_web.py tests/station/test_station.py -q` — 76 passed.
- Ruff passed on `review/weekly_summary.py`, `review/web.py`, `station/runner.py`, and `tests/review/test_weekly_summary.py`.
- The summary uses retained run output and desk history. It does not contact the website. The existing log limit can omit early stage lines in very long runs. Both example logs retained the stage lines needed for these results.
