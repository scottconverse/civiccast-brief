# Email sign-up and subscriber delivery

This documents **CivicCast Brief 1.1.0**. The desktop and static city site do not deliver subscriber email by themselves. The TypeScript Worker in `worker/signup` owns consent, delivery and unsubscribe, with D1 storage and a publisher-configured transport.

## Episode alerts and the weekly newsletter

There are two distinct subscription purposes:

| Purpose | Reader requests | Delivery source |
|---|---|---|
| `episodes` | An alert when a new episode appears | City's public podcast feed |
| `newsletter` | The editor-curated weekly edition | City's public `/newsletter/issues.json` |

Existing subscriptions default to episode alerts. They are never silently enrolled in newsletters. For either purpose the reader submits an address, receives a signed confirmation link and presses **Confirm my sign-up**. Opening the link alone does not confirm, because mail scanners open links. The confirmation expires after seven days.

The sender excludes episodes already present on its first baseline read, and sends only eligible later items to confirmed readers. Newsletter delivery additionally requires a reader confirmed by the edition's scheduled time. Each message has its purpose-specific unsubscribe link. The binding transport preserves the application's unsubscribe headers; the Brevo adapter omits standard headers that Brevo's API does not accept, while retaining the body unsubscribe link.

## Prepare your own deployment

Use your own Worker, D1 database, city host and sender. The checked-in `wrangler.jsonc` describes an existing installation; copying its account/domain/database IDs does not authorize deployment to that publisher.

1. Create/configure the intended D1 database and Worker binding `DB`. Apply both migrations: `0001_init.sql` creates subscriptions/delivery state; `0002_newsletter.sql` adds purpose separation, immutable issues and newsletter claims. Back up existing data before an upgrade.
2. Set `PUBLIC_URL` to this Worker's actual HTTPS origin and `FROM_EMAIL` to your authorized sender. Add each city to `CITIES` with `title`, `site` and `feed`. For newsletters also set `newsletterFeed` to that same city origin, normally `https://your-city.example/newsletter/issues.json`.
3. Supply Worker secrets privately: `TOKEN_KEY` and `EMAIL_KEY` (32 random bytes, base64). Changing `EMAIL_KEY` makes existing stored addresses unreadable. Changing `TOKEN_KEY` invalidates existing links and keyed subscription identities; do not casually rotate either without a migration plan.
4. Configure an authorized mail transport: Cloudflare's `EMAIL` binding, or the existing Brevo adapter via `BREVO_API_KEY`. Follow the provider's verified sender/domain and recipient requirements. No provider credentials belong in a city JSON file or public repository.
5. Deploy the Worker with its scheduled trigger. The checked-in trigger is `*/15 * * * *`; this is separate from the desktop's weekly city job.
6. Configure the city's sign-up URL and publish the website. For episode alerts the city uses `signup_url` plus `email_signup`; newsletter consent needs a form posting to `/subscribe` with `city=<slug>` and **`purpose=newsletter`**. Leaving the purpose out requests episode alerts.
7. Export/build/deploy the newsletter archive and HTTPS delivery feed. The sender rejects a newsletter feed or archive URL outside the configured city's HTTPS origin and rejects redirects/non-success feed responses.
8. Sign up a controlled recipient separately for the newsletter, confirm through the actual message/button, schedule an edition and wait for the real hosted trigger. Inspect the provider event, immutable issue/recipient ledger and independently received mailbox message. Do not use production readers as test recipients.

A city configuration example (use your own host):

```json
{
  "title": "Local community weekly",
  "site": "https://your-city.example",
  "feed": "https://your-city.example/feed.xml",
  "newsletterFeed": "https://your-city.example/newsletter/issues.json"
}
```

Normal deployment commands, **only after configuring your own authorized target**, are:

```sh
cd worker/signup
npm ci
npx wrangler secret put TOKEN_KEY
npx wrangler secret put EMAIL_KEY
npx wrangler d1 migrations apply YOUR_DATABASE_NAME --remote
npx wrangler deploy
```

These commands change hosted resources. A local preview or export does not perform them. Keep development, staging and production configurations distinct.

## Provider compatibility and receipt

Cloudflare Email Service can send to verified destination addresses on Workers Free; arbitrary recipient sending requires the appropriate paid capability and sender onboarding. Verify the current [send binding configuration](https://developers.cloudflare.com/email-service/configuration/send-bindings/) and [sending setup](https://developers.cloudflare.com/email-service/get-started/send-emails/) for your account. A verified test destination is useful for a controlled check, not evidence that an unrestricted public mailing is configured.

Setting `BREVO_API_KEY` selects the existing transactional adapter. Its `FROM_EMAIL` sender must be authorized in that account. Use the [Brevo transactional API documentation](https://developers.brevo.com/reference/send-transac-email) for account/domain authentication, applicable quotas and API access policy. Do not assume an old free-plan quota is your current allowance, and do not weaken account security to make a test pass. Remove the Worker secret to return to the configured Cloudflare binding.

A provider returning a message ID shows acceptance at that interface. It does not prove final mailbox receipt or spam-folder placement. Correlate the due issue, actual scheduled invocation, ledger, provider event and independently received content before claiming delivered acceptance for your deployment.

## Privacy, retry and recovery

Addresses are AES-GCM sealed before D1 storage. IDs and rate-limit keys are keyed hashes. Episode and newsletter purpose are stored explicitly. The default application limits sign-up requests to five per hour per client key, confirmation mail to three per day, and sends to 25 per sender run with bounded attempts. Provider quotas may be tighter.

Newsletter issues are immutable after admission. Atomic `sending` claims prevent concurrent jobs from duplicating delivery. A known explicit rejection can enter the bounded retry path; an ambiguous timeout or post-send database failure remains claimed for reconciliation. Check provider and mailbox evidence before an operator resend. Do not simply delete a claim and hope.

Sign-up pages support the site's fonts and Cloudflare Web Analytics; emails carry no analytics. Protect D1 backups and keys separately. See [newsletter operation](publisher-newsletter.md) and [architecture](architecture.md) for local data and public-output boundaries.

The native acceptance harness demonstrated actual native-clock invocation of the candidate Worker, real SQLite migrations, an HTTPS feed and independent **local capture**. That is not proof that a publisher's hosted cron, account configuration or external inbox is working.
