// SPDX-License-Identifier: Apache-2.0
import type { AppEnv, CityConfig } from "./env";
import { open, signToken } from "./crypto";
import { escapeHtml } from "./html";
import { LIMITS, type SenderReport } from "./app";

export interface NewsletterIssue {
  id: string;
  city: string;
  subject: string;
  html: string;
  text: string;
  publish_at: string;
  url: string;
}

/** Only the publisher-configured same-origin public archive can supply email content. */
export function parseIssues(raw: string, slug: string, city: CityConfig): NewsletterIssue[] {
  if (raw.length > 2_000_000) throw new Error("newsletter feed too large");
  const data = JSON.parse(raw);
  if (data.version !== 1 || !Array.isArray(data.issues) || data.issues.length > 100) throw new Error("invalid newsletter feed");
  const ids = new Set<string>();
  return data.issues.map((i: NewsletterIssue) => {
    if (!i || i.city !== slug || typeof i.id !== "string" || !/^[a-zA-Z0-9_-]{1,100}$/.test(i.id) || ids.has(i.id) ||
        typeof i.subject !== "string" || !i.subject.trim() || i.subject.length > 200 || /[\r\n]/.test(i.subject) ||
        typeof i.html !== "string" || !i.html || i.html.length > 200_000 ||
        typeof i.text !== "string" || !i.text || i.text.length > 100_000 ||
        typeof i.publish_at !== "string" || !Number.isFinite(Date.parse(i.publish_at)) ||
        typeof i.url !== "string") throw new Error("invalid newsletter issue");
    const url = new URL(i.url);
    if (url.protocol !== "https:" || url.origin !== new URL(city.site).origin) throw new Error("newsletter archive must be on the city site");
    ids.add(i.id);
    return { id: i.id, city: slug, subject: i.subject, html: i.html, text: i.text,
      publish_at: new Date(i.publish_at).toISOString(), url: url.href };
  });
}

/** Due issues only; no backfill to readers who confirmed after the issue's scheduled date. */
export async function runNewsletterSender(
  env: AppEnv,
  fetcher: (url: string, init?: RequestInit) => Promise<Response> = fetch,
  nowMs = Date.now(),
): Promise<SenderReport> {
  const now = new Date(nowMs).toISOString();
  const cutoff = new Date(nowMs - LIMITS.deliverWindowDays * 86_400_000).toISOString();
  const report: SenderReport = { newItems: 0, sent: 0, failed: 0, feedErrors: [] };
  let attempted = 0;
  for (const [slug, city] of Object.entries(env.CITIES)) {
    if (!city.newsletterFeed) continue;
    let issues: NewsletterIssue[];
    try {
      const url = new URL(city.newsletterFeed);
      if (url.protocol !== "https:" || url.origin !== new URL(city.site).origin) throw new Error("newsletter feed must be on the city site");
      // Do not follow redirects. Older Workers runtimes reject redirect:"error" itself;
      // manual mode plus the non-2xx check below fails closed on the initial response.
      const response = await fetcher(url.href, { redirect: "manual" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      issues = parseIssues(await response.text(), slug, city);
    } catch (error) {
      report.feedErrors.push(`${slug}: ${(error as Error).message}`);
      continue;
    }
    for (const issue of issues) {
      if (issue.publish_at > now || issue.publish_at < cutoff) continue;
      const content = JSON.stringify(issue);
      const inserted = await env.DB.prepare("INSERT OR IGNORE INTO newsletter_issues (city, id, content, publish_at) VALUES (?, ?, ?, ?)")
        .bind(slug, issue.id, content, issue.publish_at).run();
      report.newItems += inserted.meta.changes ?? 0;
      const stored = await env.DB.prepare("SELECT content FROM newsletter_issues WHERE city = ? AND id = ?").bind(slug, issue.id).first<{content: string}>();
      if (stored?.content !== content) {
        report.feedErrors.push(`${slug}: issue ${issue.id} changed after scheduling; delivery held`);
        continue;
      }
      if (attempted >= LIMITS.maxSendsPerRun) continue;
      const recipients = await env.DB.prepare(`SELECT s.id, s.email_sealed FROM subscriptions s
        LEFT JOIN newsletter_deliveries d ON d.city = s.city AND d.issue_id = ? AND d.subscription_id = s.id
        WHERE s.city = ? AND s.purpose = 'newsletter' AND s.status = 'confirmed' AND s.confirmed_at <= ?
          AND (d.status IS NULL OR (d.status = 'failed' AND d.attempts < ?)) ORDER BY s.id LIMIT ?`)
        .bind(issue.id, slug, issue.publish_at, LIMITS.maxAttempts, LIMITS.maxSendsPerRun - attempted)
        .all<{id: string; email_sealed: string}>();
      for (const recipient of recipients.results) {
        const claimed = await env.DB.prepare(`INSERT INTO newsletter_deliveries (city, issue_id, subscription_id, status, attempts, at)
          VALUES (?, ?, ?, 'sending', 1, ?) ON CONFLICT (city, issue_id, subscription_id) DO UPDATE SET
          status = 'sending', attempts = newsletter_deliveries.attempts + 1, at = excluded.at
          WHERE newsletter_deliveries.status = 'failed' AND newsletter_deliveries.attempts < ?`)
          .bind(slug, issue.id, recipient.id, now, LIMITS.maxAttempts).run();
        if (!claimed.meta.changes) continue;
        attempted++;
        // Honor a withdrawal of consent between selection and claiming.
        const active = await env.DB.prepare("SELECT id FROM subscriptions WHERE id = ? AND status = 'confirmed' AND purpose = 'newsletter'")
          .bind(recipient.id).first();
        if (!active) continue;
        let acceptedMessageId: string | null = null;
        try {
          const to = await open(env.EMAIL_KEY, recipient.email_sealed, recipient.id);
          const token = await signToken(env.TOKEN_KEY, {subscription_id: recipient.id, action: "unsubscribe", issued_at: Math.floor(nowMs / 1000)});
          const unsubscribe = `${env.PUBLIC_URL}/unsubscribe?t=${encodeURIComponent(token)}`;
          const footer = `<p style="font:14px/1.5 sans-serif">You confirmed the weekly newsletter from ${escapeHtml(city.title)}. <a href="${escapeHtml(unsubscribe)}">Unsubscribe from the weekly newsletter</a>.</p>`;
          const html = issue.html.includes("{{unsubscribe_url}}") ? issue.html.replaceAll("{{unsubscribe_url}}", escapeHtml(unsubscribe)) :
            /<\/body>/i.test(issue.html) ? issue.html.replace(/<\/body>/i, `${footer}</body>`) : issue.html + footer;
          const sent = await env.EMAIL.send({to, from: {email: env.FROM_EMAIL, name: city.title}, subject: issue.subject,
            html, text: `${issue.text.replaceAll("{{unsubscribe_url}}", unsubscribe)}\n\nYou confirmed the weekly newsletter from ${city.title}.\nUnsubscribe: ${unsubscribe}`,
            headers: {"List-Unsubscribe": `<${unsubscribe}>`, "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
              "List-Id": `${city.title.replace(/[<>"]/g, "")} weekly newsletter <newsletter.${slug}.${new URL(env.PUBLIC_URL).hostname}>`,
              "Auto-Submitted": "auto-generated"}});
          acceptedMessageId = sent.messageId;
          await env.DB.prepare("UPDATE newsletter_deliveries SET status = 'sent', message_id = ?, error = NULL WHERE city = ? AND issue_id = ? AND subscription_id = ?")
            .bind(sent.messageId, slug, issue.id, recipient.id).run();
          report.sent++;
        } catch (error) {
          // A transport timeout, missing acknowledgement or post-send DB failure is ambiguous.
          // Preserve the sending claim for reconciliation instead of risking a duplicate.
          const rejection = error as {status?: number; code?: string};
          const explicitlyRejected = !acceptedMessageId && (
            (typeof rejection.status === "number" && rejection.status >= 400 && rejection.status < 500 && rejection.status !== 408) ||
            ["E_RATE_LIMIT_EXCEEDED", "E_RECIPIENT_NOT_ALLOWED"].includes(rejection.code ?? ""));
          await env.DB.prepare("UPDATE newsletter_deliveries SET status = ?, message_id = ?, error = ? WHERE city = ? AND issue_id = ? AND subscription_id = ?")
            .bind(explicitlyRejected ? "failed" : "sending", acceptedMessageId,
              explicitlyRejected ? "delivery rejected" : "delivery ambiguous; operator reconciliation required", slug, issue.id, recipient.id).run();
          report.failed++;
        }
      }
    }
  }
  return report;
}
