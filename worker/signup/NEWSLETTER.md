# Weekly newsletter consent and scheduled delivery

The local publisher owns the list and delivery account. The Worker reuses encrypted
address storage, signed confirmation and unsubscribe links, rate limits and the
configured EMAIL/Brevo transport. No platform payment or revenue share is added.

Apply migration `0002_newsletter.sql` before running this version. All old rows
retain `purpose=episodes`; no episode reader is enrolled in the weekly newsletter.
Add `newsletterFeed` to the city's CITIES configuration only when the publisher
is ready to offer the weekly list, for example
`https://longmont.civiccastbrief.org/newsletter/issues.json`. Omission disables
newsletter enrollment and delivery. Keep the existing cron; it invokes both senders.
No production binding, database or mail account was changed by this implementation.

An explicit weekly form posts email, city, purpose=newsletter and an empty website
honeypot to /subscribe. It receives a newsletter-specific confirmation email.
GET never confirms or unsubscribes; the signed POST does. Newsletter unsubscribe
only stops that newsletter subscription; episode alerts remain separately managed.
Omitting purpose preserves the existing episode signup behavior. Never reuse an
old episode confirmation as evidence of newsletter consent.

The publisher exports `{version:1,issues:[...]}`. Each issue has id, city, subject,
html, text, publish_at (ISO date) and url (public issue archive). The publisher's
configured HTTPS city origin must host the feed and issue URLs. Content comes only
from the configured publisher feed, never a subscriber request. Issue HTML/text
can contain `{{unsubscribe_url}}`; the worker substitutes each recipient's signed
URL. Without that placeholder it appends the newsletter unsubscribe footer.

The sender checks scheduled publish_at, sends only within seven days, and includes
only newsletter readers who confirmed by that date. It does not backfill issues
to later subscribers. Max 25 sends per cron invocation, with a database record for
each issue/recipient. Once due, an issue identity is immutable; changed content is
held and reported rather than silently replacing a queued/sent issue. Retract an
unsent scheduled issue by removing it from the exported feed. Sent email cannot
be retracted. Each cron reads the current feed before selecting recipients.

Atomic `sending` claims stop overlapping cron invocations from sending twice.
Explicit transport rejections retry at most three times. Ambiguous transport
failures, post-send persistence errors and interrupted runs retain a sending claim
with an operator reconciliation note. Inspect newsletter_deliveries and transport
logs privately, resolve whether the provider accepted the message, and only then
mark it sent or failed. Do not automatically reset sending claims: a retry after
an accepted but unacknowledged message can duplicate email. Provider delivery,
bounce handling and hosted cron are not established by mock tests.

Headless verification: `npm run typecheck` and
`npx vitest run test/newsletter.test.ts test/signup.test.ts test/sender.test.ts test/look.test.ts test/brevo.test.ts`.
These exercise the migration in local D1, separate opt-in/POST confirmation,
per-list unsubscribe, episode exclusion, scheduled dates, late-confirmation
exclusion, immutable issues, explicit retry limits, ambiguous holds and concurrent
cron deduplication. They send only to an in-memory mail sink, never a real inbox.
The coordinator owns the one final full-suite run under Scott's test rule.

Feed requests use manual redirect handling and reject non-2xx responses before parsing.
This preserves same-origin feed restrictions without following redirect targets, and works
on Workers runtimes that do not yet support `redirect: "error"`. Hosted staging reproduced
the older-runtime failure; the redirect regression verifies rejection and zero mail delivery.
