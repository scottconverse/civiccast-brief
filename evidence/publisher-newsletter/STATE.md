# Delivery state

This delivery contains the combined newsletter/sponsorship candidate and the original withdrawal, weekly desk summary and council coverage fixes. Application source was locally verified at ea5e23a8c0048cbb6dd6014d0e93efde182b84eb. The original local branch and detailed private operational evidence are preserved separately.

Passed behavior: authenticated desk withdrawal and normal local publisher; actual city-log summary replays; source-first local editorial correction; two-operator newsletter assembly; actual SMTP and mobile acceptance; hosted Pages; real hosted cron delivery to a separately confirmed owned test inbox; received HTML parity, SPF/DKIM, sponsor isolation and unsubscribe. All temporary cron, worker, database and hosting resources were removed.

Local validation: original full Python suite 3490 passed/5 skipped; final worker suite52 passed and typecheck. Combined Python run3505 passed/5 skipped with5 launcher-environment failures; those exact5 passed in the ordinary Windows environment. The required final combined full Python validation will use authorized PR CI on Windows and Linux; the local legacy targeted-test hook remains unchanged.

Public evidence omits owned inbox identifiers, private message links, internal database identifiers and machine process details. Detailed originals remain private. No tag or release is part of this delivery. Production subscriber, DNS and hosted application configuration remain unchanged.

Scott test rule: after a fix run only named failed and changed-file tests. Required CI may provide the final full suite. If the final suite finds a new failure, fix it, run that test, then one further final full suite. Long jobs use logs and summary/failure inspection.
