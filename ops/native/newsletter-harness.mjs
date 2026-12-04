// Native acceptance adapters only: actual SQLite, HTTPS archive and loopback mail capture.
import { DatabaseSync } from 'node:sqlite';
import * as fs from 'node:fs';
import * as path from 'node:path';
import * as https from 'node:https';
import * as http from 'node:http';
import { pathToFileURL } from 'node:url';

const [mode, configPath] = process.argv.slice(2);
const config = JSON.parse(fs.readFileSync(configPath, 'utf8'));
const worker = (await import(pathToFileURL(config.bundle).href)).default;
const sql = new DatabaseSync(config.database);
sql.exec('PRAGMA journal_mode=WAL; PRAGMA busy_timeout=10000;');
if (mode === 'serve') {
  for (const migration of config.migrations) sql.exec(fs.readFileSync(migration, 'utf8'));
}
function prepared(statement, values = []) {
  return {
    bind(...args) { return prepared(statement, args); },
    async run() { const r = sql.prepare(statement).run(...values); return {success: true, meta: {changes: Number(r.changes), last_row_id: Number(r.lastInsertRowid)}}; },
    async first(column) { const r = sql.prepare(statement).get(...values); return r ? (column ? r[column] : r) : null; },
    async all() { return {success: true, results: sql.prepare(statement).all(...values)}; },
  };
}
const database = {
  prepare: prepared,
  async batch(statements) {
    sql.exec('BEGIN');
    try { const results = []; for (const s of statements) results.push(await s.run()); sql.exec('COMMIT'); return results; }
    catch (e) { sql.exec('ROLLBACK'); throw e; }
  },
};
let sinkUrl;
const env = () => ({DB: database, EMAIL_KEY: config.emailKey, TOKEN_KEY: config.tokenKey,
  FROM_EMAIL: 'publisher@example.test', PUBLIC_URL: config.base,
  CITIES: {[config.city]: {title: 'Native local community weekly', site: config.base,
    feed: config.base + '/feed.xml', newsletterFeed: config.base + '/newsletter/issues.json'}},
  EMAIL: {async send(mail) {
    const response = await fetch(sinkUrl || config.sink, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(mail)});
    if (!response.ok) throw new Error('Local capture rejected email');
    return await response.json();
  }},
});
if (mode === 'dispatch') {
  const started = new Date().toISOString();
  const work = [];
  await worker.scheduled({scheduledTime: Date.now(), cron: 'native-clock'}, env(), {waitUntil(p) {work.push(p);}});
  await Promise.all(work);
  const result = {started, completed: new Date().toISOString(), pid: process.pid,
    ledger: sql.prepare('SELECT city,issue_id,status,attempts,at,message_id FROM newsletter_deliveries ORDER BY issue_id').all()};
  const response = await fetch(config.event, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(result)});
  if (!response.ok) throw new Error('Could not record native clock event');
  sql.close();
} else if (mode === 'serve') {
  const received = [], events = [], waiters = [];
  const writeState = () => fs.writeFileSync(path.join(config.out, 'capture-state.json'), JSON.stringify({received,events}, null, 2));
  function notify() {
    if (events.length >= 2) for (const response of waiters.splice(0)) {response.writeHead(200, {'Content-Type':'application/json'}); response.end(JSON.stringify({received, events}));}
  }
  const sink = http.createServer(async (request, response) => {
    const url = new URL(request.url, 'http://localhost');
    if (url.pathname === '/wait') {
      waiters.push(response); notify();
      const timer = setTimeout(() => {if (!response.writableEnded) {response.writeHead(504); response.end('Native clock did not complete two invocations');}}, 90000);
      response.on('close', () => clearTimeout(timer)); return;
    }
    if (url.pathname === '/state') {response.end(JSON.stringify({received, events})); return;}
    if (request.method !== 'POST') {response.writeHead(404); response.end(); return;}
    let body = ''; for await (const chunk of request) body += chunk;
    if (url.pathname === '/mail') {
      const mail = JSON.parse(body), at = new Date().toISOString(), messageId = 'local-capture-' + crypto.randomUUID();
      received.push({at, messageId, mail});
      const number = received.length;
      fs.writeFileSync(path.join(config.out, `received-${number}.json`), JSON.stringify(received.at(-1), null, 2));
      fs.writeFileSync(path.join(config.out, `received-${number}.html`), mail.html);
      writeState(); response.setHeader('Content-Type','application/json'); response.end(JSON.stringify({messageId}));
    } else if (url.pathname === '/event') {events.push(JSON.parse(body)); writeState(); response.end('ok'); notify();}
    else {response.writeHead(404); response.end();}
  });
  await new Promise(resolve => sink.listen(0, '127.0.0.1', resolve));
  sinkUrl = `http://127.0.0.1:${sink.address().port}/mail`;
  const server = https.createServer({key: fs.readFileSync(config.key), cert: fs.readFileSync(config.cert)}, async (request, response) => {
    try {
      const target = new URL(request.url, config.base);
      if (['/subscribe','/confirm','/unsubscribe'].includes(target.pathname)) {
        const parts = []; for await (const part of request) parts.push(part);
        const body = Buffer.concat(parts);
        const req = new Request(target, {method: request.method, headers: request.headers,
          ...(body.length ? {body} : {})});
        const answer = await worker.fetch(req, env());
        response.writeHead(answer.status, Object.fromEntries(answer.headers)); response.end(await answer.text());
      } else if (target.pathname === '/feed.xml') {
        response.setHeader('Content-Type','application/rss+xml'); response.end('<?xml version="1.0"?><rss version="2.0"><channel><title>Native acceptance</title><link>' + config.base + '</link><description>Isolated newsletter capture</description></channel></rss>');
      } else {
        const relative = decodeURIComponent(target.pathname).replace(/^\/+/, '');
        const filename = path.resolve(config.archive, relative || 'index.html');
        if (!filename.startsWith(path.resolve(config.archive) + path.sep)) throw new Error('Invalid archive path');
        response.setHeader('Content-Type', filename.endsWith('.json') ? 'application/json' : 'text/html');
        response.end(fs.readFileSync(filename));
      }
    } catch (error) {response.writeHead(500); response.end(String(error));}
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  config.base = `https://localhost:${server.address().port}`;
  config.sink = sinkUrl; config.event = sinkUrl.replace('/mail','/event');
  fs.writeFileSync(configPath, JSON.stringify(config), {mode:0o600});
  fs.writeFileSync(path.join(config.out,'ready.json'), JSON.stringify({base:config.base,sink:sinkUrl,event:config.event}));
  process.on('SIGTERM', () => {server.close(); sink.close(); sql.close(); process.exit(0);});
} else throw new Error('Unknown harness mode');
