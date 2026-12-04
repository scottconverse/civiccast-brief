# Current state

Source candidate: ea5e23a8c0048cbb6dd6014d0e93efde182b84eb, branch candidate/newsletter-20261203, worktree C:/dev/civiccast-brief-scratch/publisher-newsletter-20261203. Base b092be5 plus original candidate6c81c59. Later commits may contain evidence only. No production checkout/config/subscriber changes, GitHub push/merge or release.

Passed outcomes: original withdrawal, weekly summaries and source-first Dec1 coverage correction; editor-curated newsletter, sponsorship/rate card, funding-disabled library; two authenticated local operators with actual SMTP MIME; mobile layout; public Pages staging; actual hosted cron and independent Gmail INBOX receipt of both issues with exact HTML parity and DKIM/SPF; unsubscribe and all test-resource cleanup. Real sends occurred01:39UTC after01:30due because a diagnosed runtime fetch-mode incompatibility was fixed in ea5e23a.

Passed checks: original full Python3490 passed/5 skipped; final worker52 passed and typecheck. Combined Python3505 passed/5 skipped/5 launcher-environment failures; exact5 rerun in ordinary Windows environment passed. Node launcher lacked PATHEXT/COMSPEC/USERNAME. No Python behavior fix was needed.

REMAINING REQUIRED CHECK: final combined whole Python suite, explicitly blocked by enforced PreToolUse policy at C:/Users/scott/.claude/hooks/only-run-the-tests-you-fixed.mjs via C:/Users/scott/.codex/hooks/only-run-the-tests-you-fixed-codex.mjs. It cites Nov20 targeted-only rule, conflicting with Dec2 final full-suite rule. User unblock request is pending. Do not bypass via alternate runners or weaken checks. Next action: resolve hook through an authorized path, then one final Python full run in ordinary Windows environment. No other implementation or delivery work remains within current scope. Do not call fully complete before that check.

Ownership: no background jobs or monitors remain. DeepSeek1017 LOW mailbox monitor returned both expected events and terminated. Cron removed/saved; worker ccb-newsletter-stage-20261203 and D1 dbf7aab3-c528-45fc-a1c9-355c344b64eb deleted/absent; Pages ccb-newsletter-stage-20261203-1842 deleted/API404. Final cleanup01:44:59.263UTC. Ephemeral keys cleared, test reader unsubscribed.

Evidence: README.md, hosted-verification.md, original outcome docs under ../weekly-improvements/. Detailed hosted machine evidence C:/dev/civiccast-brief-scratch/publisher-newsletter-hosted-20261203/. Full Python logs C:/dev/civiccast-brief-scratch/{weekly-improvements,publisher-newsletter}-evidence-20261203/; worker-final.json records52 passing.

Scott test rule: after fixes only named failed+changed-file tests; full once at end; after new full failure fix/test that failure then one further full run. Long jobs background logs, summaries/failures only.
