# Publisher weekly newsletter and funding

This guide describes **CivicCast Brief 1.1.0**. The newsletter is an editor-curated edition assembled from published local reporting; the publisher owns its masthead, list and revenue. Brief takes no platform cut.

## Before your first edition

Open a signed-in **city desk**, not just the multi-city overview. Publish the local articles or episodes you intend to include, then use the normal publisher to export/build them. Configure **Website** with the real reader base URL. The newsletter page reads trusted site inputs, normally `<desk folder>/site/episodes`, falling back to existing `live/episodes` or `site-in` layouts when appropriate. If it says **No published inputs available**, approving a desk item alone has not produced those inputs yet.

A newsletter draft does not publish unapproved reporting. Changes or withdrawals to selected published inputs require a fresh edition rather than silently mailing stale content. Check the source links before sending.

## A first Longmont edition, with funding off

These steps also work for a library or another local publication. Use your own currently published reporting rather than an old exported example.

1. Open **Newsletter**. Leave **Enable sponsorship and public rate card** unchecked in **Publisher funding settings**.
2. Enter **Local publication masthead**, **Edition subject / title** and **Editor's introduction**. For example, describe what you chose for this week's Longmont readers and why, using facts supported by the selected articles.
3. Under **Choose published local items**, check **Include** for each item. Follow **Read published item** and its evidence links. Set **Reading order (1 = lead)**; position 1 is the main story. Do not describe an older published article as newly published this week.
4. Press **Save edition**. Open **Open mobile-friendly email preview**. Check the introduction, lead order, article links and evidence on a narrow/mobile view. With funding disabled, no sponsor or commercial placement is rendered.
5. Use the controlled local test described below and inspect the received message. Preview and email use the same renderer; real subscriber delivery adds that subscriber's unsubscribe URL.
6. Once the publisher's site and delivery Worker are configured, choose **Delivery date and time (this computer's timezone)** and press **Schedule confirmed newsletter subscribers**. Scheduling freezes the edition. Create a new draft to change it afterward.
7. Use **Export due editions and funding pages locally**, or the normal site publishing job. The isolated export goes to `<desk folder>/newsletter-export`; exporting is not deploying. The normal publisher reads the editions from the desk database when it builds the site.
8. Verify the public issue page, archive and delivery feed, then verify a controlled subscriber's actual message after the configured schedule fires. Saving a time does not demonstrate a send.

The individual edition page is public as soon as an exported scheduled edition is deployed, even before its delivery time. The archive listing and delivery wait for the due time. `/newsletter/` is the archive; `/newsletter/issues.json` is the Worker's delivery feed. Retained archive issues are separate from the bounded recent/upcoming delivery feed. If the queue exceeds delivery size/count limits, the desk flags affected editions for attention; export again closer to delivery, or create a shorter edition if that issue itself is oversized.

## What Send test to self actually does

The 1.1 desktop adapter requires a local SMTP mail capture. It does **not** connect directly to an external SMTP account or deliver to Gmail simply because a Gmail address is entered. `NEWSLETTER_TEST_TO` must exactly match the controlled address entered in the form. The sink must be loopback (`127.0.0.1`, `localhost` or `::1`). `NEWSLETTER_FROM` is the publisher's test sender.

An operator can use any suitable local SMTP capture. One option is the optional aiosmtpd debugging server, which prints the received MIME message in its terminal. Its [command-line documentation](https://aiosmtpd.aio-libs.org/en/stable/cli.html) and [debugging handler](https://aiosmtpd.aio-libs.org/en/stable/handlers.html) describe this capture; it is separate from Brief's packaged dependencies:

```sh
uv tool run --from aiosmtpd aiosmtpd -n -l 127.0.0.1:1025
```

Leave that capture running. In another terminal set the variables **before starting the desk**. For Mac or Ubuntu:

```sh
export NEWSLETTER_TEST_TO='editor@example.test'
export NEWSLETTER_FROM='publisher@example.test'
export NEWSLETTER_SMTP_HOST='127.0.0.1'
export NEWSLETTER_SMTP_PORT='1025'
# Ubuntu:
civiccast-brief desk
# Mac, instead:
# '/Applications/CivicCast Brief.app/Contents/MacOS/civiccast-brief' desk
```

On Windows PowerShell, set the same names with `$env:NEWSLETTER_TEST_TO='editor@example.test'` and the other values, then launch the installed `desk.cmd` from that same PowerShell session. A Start-menu process opened separately will not inherit terminal-only settings.

Enter `editor@example.test` as **Controlled test inbox** and press **Send test to self**. Inspect the sink's received MIME/HTML, not just the success notice. Stop the capture with Ctrl+C afterward. This address is an illustrative local capture recipient, not an external mailbox. External subscriber delivery uses the separately configured Worker transport in [Email sign-up](email-signup.md).

## Add an optional, labeled sponsor

First complete an editorial-only edition so the reporting and links are settled.

1. Open **Publisher funding settings (optional)**. Check **Enable sponsorship and public rate card**.
2. Enter the locally set **Placement name**, public description and price, including currency and period. Add **Booking/request contact** instructions. The first release exposes one editable rate-card placement.
3. If you want a site placement too, enter its sponsor details, check **Also show this site placement during its dates**, enter timezone-aware start/expiry timestamps and explicitly approve it. Save funding settings.
4. In a new newsletter draft, fill **Sponsor name**, message and website URL. Enter start/expiry timestamps and check **I approve this labeled placement**. The chosen delivery time must lie inside that interval.
5. Save and preview. Readers must see **Paid sponsorship**. The edition's public page is proof of that placement. Sponsor approval and dates are separate from editorial approval.

A timestamp example is `2026-12-10T09:00:00-07:00`; use the correct zone/offset for your actual placement. Never leave dates ambiguous. The optional **Publisher's invoice or payment link** belongs to the publisher's own billing service. **Open publisher invoice/payment link** is a private editor reference; it is not included in the public edition or reader email. Brief does not collect payment, book sponsors, send invoices or contact anyone automatically.

Rate cards export at `/sponsorship/`; approved active site placement is at `/sponsorship/placements.html`. Deploy updated exports to change public pages. Disabling funding and exporting removes commercial pages; it does not rewrite an already delivered email. A library can assemble the same selected editorial content with funding disabled and no commercial elements.

## Subscriber consent and delivery

Newsletter and episode alerts have distinct subscription purposes. A reader must separately request and confirm the weekly newsletter. Opening the emailed confirmation link is not enough; the reader presses **Confirm my sign-up**. Existing episode-alert readers are never silently added.

The configured Worker reads only its city-origin HTTPS newsletter feed, admits due frozen issues, checks consent and atomically claims deliveries before sending. It honors later unsubscribe and excludes readers confirmed after an issue's scheduled date. Do not resend a delivery left in an ambiguous `sending` state without reconciling provider and mailbox evidence.

The OS weekly job collects meetings. The Worker's trigger sends email. A local capture, an actual local scheduled invocation, a provider acknowledgement and an external inbox receipt prove different things. See [technical setup](email-signup.md), [architecture](architecture.md#newsletter-and-optional-funding) and [acceptance boundaries](release-1.1-acceptance.md).
