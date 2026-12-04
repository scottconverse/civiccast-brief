# Dec 1 Longmont source-first coverage result

## Scope and source independence
Read the official agenda, and the existing time-aligned local Whisper small transcript end to end by agenda action blocks before opening article.json, recap.json or story-recap.json. The inventory was saved first in dec1-source-inventory.md. This was an independent evidence reading, not fresh audio listening or a new transcription. The agenda was fetched afresh over HTTP 200. The actual public story was fetched HTTP 200 and matches the local article. Source snapshots are outside the repository at C:/dev/civiccast-brief-scratch/weekly-improvements-evidence-20261203.

## What actually occurs
| Source decision | Published coverage | Local correction |
|---|---|---|
| 2027 budget and appropriations | Present, below airport and flag | Lead; separate motion/outcome excerpts |
| Waste ordinance first reading, container amendment, sunset rejection, evaluation direction | Main ordinance and evaluation present; container amendment omitted; sunset cited only to incomplete motion | Include container amendment and explicit failed sunset vote, preserve first reading |
| Housing 12A/12B postponement | Present; 6-1 | Retain; cite motion and outcome, no enacted zoning claim |
| Floodplain first reading with resident communication direction | Present; linked motion only | Add unanimous outcome at 8365s |
| Airport leases first reading and donation resolution | Present and lead | Retain distinction, place after citywide budget/rate/housing decisions |
| Flag adoption | Present; 5-1 | Retain with outcome citation |
| Construction standards, electrical code, utility billing fund, pensions, massage checks | Absent | Add short factual treatment in Also section |
| PEG contract, Carnegie lease, pay plan/financial policies, Briarwood agreement | Absent | Add concise consent description, cite approval excluding D/E/F/J |
| Improvement district budget | Absent | Add short adoption item |

No unsupported budget total added: ASR loses the amount at 4982s. Source transcript says “Christ”; official packet spells the member Crist. The correction avoids relying on ASR spelling for that attribution. Ranking the airport first is an editorial choice, not itself a proven factual defect. This draft prioritizes the citywide budget and rate decisions.

## Responsible layers and implemented correction
Current saved recap/story-recap hold only 16 claims; summary.json says the earlier machine run kept 268. Original 268-claim content and transformation history are not in this run directory. Omissions occur in the current editorial evidence set as well as the story; attribution to the automatic writer is unproven. Corrected the bounded local editorial draft and evidence excerpts, not a speculative writer overhaul. prepare_dec1_draft.py reproduces it from the untouched source meeting directory.

The source-first draft exposed a real deterministic ranking defect: a quote ending “items removed from consent agenda” ranked as an official removal (100) and forced the massage-check paragraph above the budget. Reproduced with test_items_removed_from_consent_do_not_rank_as_an_official_removal; narrowed the removal expression to exclude agenda procedure. Genuine removals from office/council/board/seat still score 100. No grounding, name, number, source or publication check was weakened.

## Verification
- tests/article/test_article_writer.py and tests/article/test_skill_checks.py: 84 passed after targeted fix.
- Reproduce draft: PYTHONPATH=src; python evidence/weekly-improvements/prepare_dec1_draft.py C:/dev/civiccast-brief-scratch/weekly-real/runs/weekly/2026-12-01-city-council-g4k0dhs02mc
- Existing check_article with real transcript caption windows and official packet: PASS, 7 sections, 14 paragraphs, 380 words, 30 exact contiguous source excerpts. Source transcript, agenda and documents hashes and per-excerpt start/end recorded in dec1-draft/source-manifest.json. Every excerpt claim is the actual source words, not a generated factual paraphrase.
- No item was staged/published and no live artifacts or desk database modified.

## Limits
Deterministic checks validate references, names and numbers; they are not semantic entailment proof. Facts and motion/result relationships were manually traced against the inventory and source excerpts. No new model judge, independent human review, fresh audio listening, or production replacement was done. The editable draft is prepared and deterministically checked, not approved for publication.
