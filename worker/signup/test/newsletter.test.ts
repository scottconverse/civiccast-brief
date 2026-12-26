import { beforeEach, describe, expect, it } from "vitest";
import { handleFetch, runSender } from "../src/app";
import { runNewsletterSender, parseIssues, type NewsletterIssue } from "../src/newsletter";
import { form, get, harness, linkIn, tokenOf, feedXml, type Harness } from "./helpers";
const T = Date.parse("2026-12-03T12:00:00Z");
let h: Harness;
let issues: NewsletterIssue[];
beforeEach(async () => {
  h = await harness();
  h.env = {...h.env, CITIES: {...h.env.CITIES, longmont: {...h.env.CITIES.longmont,
    newsletterFeed: "https://longmont.civiccastbrief.org/newsletter/issues.json"}}};
  issues = [{id:"dec-3", city:"longmont", subject:"Longmont this week", html:'<html><body><h1>Longmont</h1><p>Intro and evidence</p><a href="{{unsubscribe_url}}">Unsubscribe</a></body></html>',
    text:"Intro and evidence\nUnsubscribe: {{unsubscribe_url}}", publish_at:new Date(T + 60_000).toISOString(),
    url:"https://longmont.civiccastbrief.org/newsletter/dec-3/"}];
});
const fetcher = async () => new Response(JSON.stringify({version:1, issues}));
async function subscribe(email = "reader@example.org", purpose = "newsletter", now = T) {
  await handleFetch(form("/subscribe", {email,city:"longmont",purpose}), h.env, now);
  const token = tokenOf(linkIn(h.sent.at(-1)!, "/confirm"));
  await handleFetch(form("/confirm", {t:token}), h.env, now+1000);
  h.sent.length=0;
}
describe("weekly newsletter purpose", () => {
  it("requires separate confirmation, survives scanner GET and only unsubscribes this purpose", async () => {
    await subscribe("reader@example.org", "episodes");
    await handleFetch(form("/subscribe", {email:"reader@example.org",city:"longmont",purpose:"newsletter"}),h.env,T+2000);
    expect(h.sent[0].subject).toContain("weekly newsletter");
    expect(h.sent[0].text).toContain("editor-curated weekly newsletter");
    const link = new URL(linkIn(h.sent[0], "/confirm"));
    expect(await (await handleFetch(get(link.pathname+link.search),h.env,T+3000)).text()).toContain("editor-curated weekly newsletter");
    expect((await h.env.DB.prepare("SELECT purpose,status FROM subscriptions ORDER BY purpose").all()).results)
      .toEqual([{purpose:"episodes",status:"confirmed"},{purpose:"newsletter",status:"pending_confirmation"}]);
    expect((await runNewsletterSender(h.env,fetcher,T+120000)).sent).toBe(0);
    await handleFetch(form("/confirm", {t:tokenOf(link.href)}),h.env,T+4000);
    h.sent.length=0;
    expect((await runNewsletterSender(h.env,fetcher,T+120000)).sent).toBe(1);
    const unsub = linkIn(h.sent[0], "/unsubscribe");
    expect(await (await handleFetch(new Request(unsub),h.env,T+130000)).text()).toContain("weekly newsletter");
    await handleFetch(new Request(unsub,{method:"POST"}),h.env,T+130000);
    expect((await h.env.DB.prepare("SELECT purpose,status FROM subscriptions ORDER BY purpose").all()).results)
      .toEqual([{purpose:"episodes",status:"confirmed"},{purpose:"newsletter",status:"unsubscribed"}]);
  });
  it("refuses unknown purposes or disabled newsletter enrollment", async () => {
    expect((await handleFetch(form("/subscribe",{email:"r@example.org",city:"longmont",purpose:"ads"}),h.env,T)).status).toBe(400);
    delete h.env.CITIES.longmont.newsletterFeed;
    expect((await handleFetch(form("/subscribe",{email:"r@example.org",city:"longmont",purpose:"newsletter"}),h.env,T)).status).toBe(400);
    expect(h.sent).toHaveLength(0);
  });
  it("does not send episode alerts to newsletter-only subscribers", async () => {
    await subscribe();
    await runSender(h.env,async()=>new Response(feedXml([])),T+10000);
    expect((await runSender(h.env,async()=>new Response(feedXml([{guid:"new",title:"New"}])),T+120000)).sent).toBe(0);
  });
});
describe("scheduled newsletter sender", () => {
  it("rejects redirect responses without requiring the newer Workers redirect-error flag", async () => {
    await subscribe();
    let calls = 0;
    const oldRuntimeFetch = async (_url: string, init?: RequestInit) => {
      calls++;
      if (init?.redirect === "error") throw new TypeError("Invalid redirect value. Use follow or manual.");
      expect(init?.redirect).toBe("manual");
      return new Response("", {status:302, headers:{Location:"https://untrusted.example/issues.json"}});
    };
    const report = await runNewsletterSender(h.env,oldRuntimeFetch,T+120000);
    expect(report.feedErrors).toEqual(["longmont: HTTP 302"]);
    expect(calls).toBe(1);
    expect(h.sent).toHaveLength(0);
    expect(await h.env.DB.prepare("SELECT COUNT(*) AS n FROM newsletter_issues").first()).toEqual({n:0});
  });
  it("delivers curated issue when due once, with per-list unsubscribe and no unresolved placeholder", async () => {
    await subscribe();
    expect((await runNewsletterSender(h.env,fetcher,T+10000)).sent).toBe(0);
    expect((await runNewsletterSender(h.env,fetcher,T+120000)).sent).toBe(1);
    expect(h.sent[0].subject).toBe("Longmont this week");
    expect(h.sent[0].html).toContain("Intro and evidence");
    expect(h.sent[0].html).not.toContain("{{unsubscribe_url}}");
    expect(h.sent[0].text).not.toContain("{{unsubscribe_url}}");
    expect(h.sent[0].headers?.["List-Id"]).toContain("newsletter.longmont");
    expect((await runNewsletterSender(h.env,fetcher,T+180000)).sent).toBe(0);
    expect(h.sent).toHaveLength(1);
  });
  it("never enrolls episode readers or backfills to later confirmers", async () => {
    await subscribe("alerts@example.org","episodes");
    await subscribe("late@example.org","newsletter",T+120000);
    expect((await runNewsletterSender(h.env,fetcher,T+180000)).sent).toBe(0);
    expect(h.sent).toHaveLength(0);
  });
  it("caps failed retries at three", async () => {
    await subscribe();
    h.failWith={code:"E_RATE_LIMIT_EXCEEDED"};
    for(let i=0;i<4;i++) await runNewsletterSender(h.env,fetcher,T+120000+i*1000);
    expect(await h.env.DB.prepare("SELECT status,attempts FROM newsletter_deliveries").first()).toEqual({status:"failed",attempts:3});
    expect(h.sent).toHaveLength(0);
  });
  it("holds ambiguous transport failures for reconciliation instead of retrying", async () => {
    await subscribe();
    h.failWith={code:"network_timeout"};
    expect((await runNewsletterSender(h.env,fetcher,T+120000)).failed).toBe(1);
    h.failWith=null;
    expect((await runNewsletterSender(h.env,fetcher,T+180000)).sent).toBe(0);
    expect(await h.env.DB.prepare("SELECT status,attempts FROM newsletter_deliveries").first()).toEqual({status:"sending",attempts:1});
  });
  it("holds edited issue identities and ignores stale entries", async () => {
    await subscribe();
    await runNewsletterSender(h.env,fetcher,T+120000);
    issues[0].subject="Changed";
    expect((await runNewsletterSender(h.env,fetcher,T+180000)).feedErrors[0]).toContain("changed after scheduling");
    issues[0].id="old"; issues[0].publish_at=new Date(T-8*86400000).toISOString();
    expect((await runNewsletterSender(h.env,fetcher,T+180000)).sent).toBe(0);
    expect(h.sent).toHaveLength(1);
  });
  it("leaves no unsettled claim for a reader who unsubscribes while the run is under way", async () => {
    await subscribe("one@example.org");
    await subscribe("two@example.org");
    h.onSent = async () => void (await h.env.DB.prepare("UPDATE subscriptions SET status = 'unsubscribed'").run());
    expect((await runNewsletterSender(h.env,fetcher,T+120000)).sent).toBe(1);
    expect((await h.env.DB.prepare("SELECT status FROM newsletter_deliveries").all()).results).toEqual([{status:"sent"}]);
  });
  it("claims concurrent runs atomically", async () => {
    await subscribe();
    await Promise.all([runNewsletterSender(h.env,fetcher,T+120000),runNewsletterSender(h.env,fetcher,T+120000)]);
    expect(h.sent).toHaveLength(1);
  });
  it("rejects untrusted archive links and malformed feeds, surfaces fetch failures", async () => {
    issues[0].url="https://evil.example/";
    expect(()=>parseIssues(JSON.stringify({version:1,issues}),"longmont",h.env.CITIES.longmont)).toThrow("city site");
    expect(()=>parseIssues(JSON.stringify({version:2,issues}),"longmont",h.env.CITIES.longmont)).toThrow("invalid newsletter feed");
    expect((await runNewsletterSender(h.env,async()=>new Response("bad",{status:503}),T+120000)).feedErrors).toEqual(["longmont: HTTP 503"]);
  });
});
