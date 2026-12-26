import { beforeEach, describe, expect, it } from "vitest";
import { handleFetch, runSender } from "../src/app";
import { feedXml, fetcherFor, form, harness, linkIn, tokenOf, type Harness } from "./helpers";

const T0 = Date.parse("2026-11-07T12:00:00Z");
const MIN = 60_000;
let h: Harness;
let items: { guid: string; title: string }[];
const fetcher = () => fetcherFor(() => feedXml(items));

beforeEach(async () => {
  h = await harness();
  items = [{ guid: "old", title: "Old meeting" }];
});

async function subscriber(email: string, now: number, ip: string) {
  await handleFetch(form("/subscribe", { email, city: "longmont" }, ip), h.env, now);
  const t = tokenOf(linkIn(h.sent[h.sent.length - 1], "/confirm"));
  await handleFetch(form("/confirm", { t }), h.env, now + 1);
  h.sent.length = 0;
}

describe("sender", () => {
  it("sends nothing on the first run, then emails each new episode once", async () => {
    await subscriber("reader@example.org", T0, "198.51.100.1");
    expect(await runSender(h.env, fetcher(), T0 + MIN)).toMatchObject({ newItems: 0, sent: 0 });
    expect(h.sent).toHaveLength(0);

    items = [{ guid: "new", title: "Council: budget" }, ...items];
    expect(await runSender(h.env, fetcher(), T0 + 15 * MIN)).toMatchObject({ newItems: 1, sent: 1, failed: 0 });
    const mail = h.sent[0];
    expect(mail.to).toBe("reader@example.org");
    expect(mail.subject).toBe("New on CivicCast Brief: Longmont: Council: budget");
    expect(mail.text).toContain("About Council: budget & more");
    expect(mail.text).toContain("https://longmont.civiccastbrief.org/e/new/");
    const unsub = linkIn(mail, "/unsubscribe");
    expect(mail.headers).toMatchObject({
      "List-Unsubscribe": `<${unsub}>`,
      "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
      "Auto-Submitted": "auto-generated",
      "List-Id": "CivicCast Brief: Longmont <longmont.signup.civiccastbrief.org>",
    });

    expect(await runSender(h.env, fetcher(), T0 + 30 * MIN)).toMatchObject({ newItems: 0, sent: 0 });
    expect(h.sent).toHaveLength(1);
  });

  it("does not send older episodes to someone who confirmed later", async () => {
    await runSender(h.env, fetcher(), T0);
    items = [{ guid: "new", title: "New" }, ...items];
    await runSender(h.env, fetcher(), T0 + 15 * MIN);
    await subscriber("late@example.org", T0 + 20 * MIN, "198.51.100.2");
    expect(await runSender(h.env, fetcher(), T0 + 30 * MIN)).toMatchObject({ sent: 0 });
  });

  it("retries a failed send up to 3 times", async () => {
    await subscriber("reader@example.org", T0, "198.51.100.1");
    await runSender(h.env, fetcher(), T0 + MIN);
    items = [{ guid: "new", title: "New" }, ...items];
    h.failWith = { code: "E_RATE_LIMIT_EXCEEDED" };
    for (let i = 1; i <= 4; i++) await runSender(h.env, fetcher(), T0 + i * 15 * MIN);
    const d = await h.env.DB.prepare("SELECT status, attempts, error FROM deliveries").first<{
      status: string;
      attempts: number;
      error: string;
    }>();
    expect(d).toMatchObject({ status: "failed", attempts: 3 });
    expect(d?.error).toContain("E_RATE_LIMIT_EXCEEDED");
  });

  it("skips readers who unsubscribed, including by one-click POST", async () => {
    await subscriber("reader@example.org", T0, "198.51.100.1");
    await runSender(h.env, fetcher(), T0 + MIN);
    items = [{ guid: "a", title: "A" }, ...items];
    await runSender(h.env, fetcher(), T0 + 15 * MIN);
    const unsub = linkIn(h.sent[0], "/unsubscribe");
    const oneClick = () =>
      new Request(unsub, {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: "List-Unsubscribe=One-Click",
      });
    expect(await (await handleFetch(oneClick(), h.env, T0 + 16 * MIN)).text()).toContain("You are unsubscribed");
    expect(await (await handleFetch(oneClick(), h.env, T0 + 17 * MIN)).text()).toContain("Already unsubscribed");
    items = [{ guid: "b", title: "B" }, ...items];
    expect(await runSender(h.env, fetcher(), T0 + 30 * MIN)).toMatchObject({ newItems: 1, sent: 0 });
  });

  /** Two confirmed readers and one new episode in the feed; nothing sent yet. */
  async function twoReadersOneEpisode() {
    await subscriber("one@example.org", T0, "198.51.100.1");
    await subscriber("two@example.org", T0, "198.51.100.2");
    await runSender(h.env, fetcher(), T0 + MIN);
    items = [{ guid: "new", title: "New" }, ...items];
  }
  const unsubscribeAll = () => h.env.DB.prepare("UPDATE subscriptions SET status = 'unsubscribed'").run();
  const deliveries = async () =>
    (await h.env.DB.prepare("SELECT status, attempts FROM deliveries").all<{ status: string; attempts: number }>()).results;

  it("records the send before it happens, so a run that dies does not send again", async () => {
    await twoReadersOneEpisode();
    let recorded: unknown;
    h.onSent = async () => {
      recorded = await deliveries();
      throw new Error("the connection dropped after the mail was accepted");
    };
    expect(await runSender(h.env, fetcher(), T0 + 15 * MIN)).toMatchObject({ sent: 0, failed: 2 });
    expect(recorded).toContainEqual({ status: "sending", attempts: 1 });
    h.onSent = null;
    expect(await runSender(h.env, fetcher(), T0 + 30 * MIN)).toMatchObject({ sent: 0, failed: 0 });
    expect(h.sent).toHaveLength(2);
    expect(await deliveries()).toEqual([
      { status: "sending", attempts: 1 },
      { status: "sending", attempts: 1 },
    ]);
  });

  it.each(["E_DAILY_LIMIT_EXCEEDED", "E_EMAIL_SENDING_NOT_READY", "E_SENDER_DOMAIN_NOT_AVAILABLE"])(
    "tries again after the clear refusal %s",
    async (code) => {
      await twoReadersOneEpisode();
      h.failWith = { code };
      expect(await runSender(h.env, fetcher(), T0 + 15 * MIN)).toMatchObject({ sent: 0, failed: 2 });
      h.failWith = null;
      expect(await runSender(h.env, fetcher(), T0 + 30 * MIN)).toMatchObject({ sent: 2 });
    },
  );

  it("does not try again when the service failed without saying what happened to the mail", async () => {
    await twoReadersOneEpisode();
    h.failWith = { code: "E_INTERNAL_SERVER_ERROR" };
    await runSender(h.env, fetcher(), T0 + 15 * MIN);
    h.failWith = null;
    expect(await runSender(h.env, fetcher(), T0 + 30 * MIN)).toMatchObject({ sent: 0 });
  });

  it("reports the mails nobody can say went out, once they are old", async () => {
    await twoReadersOneEpisode();
    h.failWith = { code: "network_timeout" };
    expect(await runSender(h.env, fetcher(), T0 + 15 * MIN)).toMatchObject({ failed: 2, unsettled: 0 });
    expect(await runSender(h.env, fetcher(), T0 + 30 * MIN)).toMatchObject({ unsettled: 0 });
    expect(await runSender(h.env, fetcher(), T0 + 90 * MIN)).toMatchObject({ unsettled: 2 });
  });

  it("sends once when two runs overlap", async () => {
    await twoReadersOneEpisode();
    await Promise.all([runSender(h.env, fetcher(), T0 + 15 * MIN), runSender(h.env, fetcher(), T0 + 15 * MIN)]);
    expect(h.sent.map((m) => m.to).sort()).toEqual(["one@example.org", "two@example.org"]);
  });

  it("does not mail a reader who unsubscribes while the run is under way", async () => {
    await twoReadersOneEpisode();
    h.onSent = async () => void (await unsubscribeAll());
    expect(await runSender(h.env, fetcher(), T0 + 15 * MIN)).toMatchObject({ sent: 1, failed: 0 });
    expect(await deliveries()).toEqual([{ status: "sent", attempts: 1 }]);
  });

  it("stops mailing an episode that was taken off the site", async () => {
    await twoReadersOneEpisode();
    h.failWith = { code: "E_RATE_LIMIT_EXCEEDED" };
    await runSender(h.env, fetcher(), T0 + 15 * MIN);
    h.failWith = null;
    const [withdrawn, ...rest] = items;
    items = rest;
    expect(await runSender(h.env, fetcher(), T0 + 30 * MIN)).toMatchObject({ sent: 0, failed: 0 });
    // Put back, it goes out.
    items = [withdrawn, ...rest];
    expect(await runSender(h.env, fetcher(), T0 + 45 * MIN)).toMatchObject({ sent: 2 });
  });

  it("holds the mail while the feed cannot be read", async () => {
    await twoReadersOneEpisode();
    h.failWith = { code: "E_RATE_LIMIT_EXCEEDED" };
    await runSender(h.env, fetcher(), T0 + 15 * MIN);
    h.failWith = null;
    const down = async () => new Response("no", { status: 500 });
    expect(await runSender(h.env, down, T0 + 30 * MIN)).toMatchObject({ sent: 0, failed: 0 });
    expect(await runSender(h.env, fetcher(), T0 + 45 * MIN)).toMatchObject({ sent: 2 });
  });

  it("mails the corrected title, not the first one it saw", async () => {
    await twoReadersOneEpisode();
    h.failWith = { code: "E_RATE_LIMIT_EXCEEDED" };
    await runSender(h.env, fetcher(), T0 + 15 * MIN);
    h.failWith = null;
    items[0] = { guid: "new", title: "Corrected" };
    await runSender(h.env, fetcher(), T0 + 30 * MIN);
    expect(h.sent.map((m) => m.subject)).toEqual(Array(2).fill("New on CivicCast Brief: Longmont: Corrected"));
  });

  it("reports a feed that cannot be read and keeps going", async () => {
    const r = await runSender(h.env, async () => new Response("no", { status: 500 }), T0);
    expect(r.feedErrors).toEqual(["longmont: HTTP 500"]);
  });
});
