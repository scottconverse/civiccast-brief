// Loopback-only actual Ollama chat transport to the authorized workstation.
// Application prompts and responses cross GitHub only inside authenticated encryption.
import * as http from 'node:http';
import * as fs from 'node:fs';
import * as path from 'node:path';
import {randomUUID} from 'node:crypto';
import {gunzipSync} from 'node:zlib';
import {generateKeys,seal,open,sha256} from './relay-crypto.mjs';

const [sessionPath,out] = process.argv.slice(2);
const session = JSON.parse(fs.readFileSync(sessionPath,'utf8'));
const repo = 'scottconverse/civiccast-brief';
const platform = process.env.RELAY_PLATFORM;
const runId = process.env.GITHUB_RUN_ID;
const token = process.env.GITHUB_TOKEN;
delete process.env.GITHUB_TOKEN;
if (process.env.GITHUB_ACTIONS !== 'true' || !token || !/^\d+$/.test(runId || '') ||
    !['macos','ubuntu24'].includes(platform) || session.version !== 1 || session.repo !== repo ||
    !/^native-relay\/[a-zA-Z0-9_-]{6,80}$/.test(session.branch) ||
    session.model !== 'deepseek-v4.1-flash:1017-cloud') throw new Error('Relay session scope rejected');
if (session.allowed_source !== 'DenverFinanceGovernance2025-03-25clip16783') throw new Error('Unapproved public case');
const keys = generateKeys(); // memory only; never uploaded or persisted
const records = [], pending = new Set();
fs.mkdirSync(out,{recursive:true});
let count = 0;
const base = `https://api.github.com/repos/${repo}/contents/`;
const sleep = ms => new Promise(resolve => setTimeout(resolve,ms));
function save() {fs.writeFileSync(path.join(out,'relay-provenance.json'),JSON.stringify({
  topology:'Native installed application -> loopback encrypted job/file relay -> existing authorized Windows Ollama DeepSeek -> encrypted response -> native validation/audio',
  repo,branch:session.branch,run_id:runId,platform,source:session.allowed_source,
  model:session.model,effort:'low',no_personal_credentials_exported:true,requests:records},null,2));}
async function github(method, filename, body) {
  if (!/^(requests|responses)\/(macos|ubuntu24)\/[a-f0-9-]{36}\.json$/.test(filename)) throw new Error('Invalid relay file path');
  if (!filename.startsWith(`requests/${platform}/`) && !filename.startsWith(`responses/${platform}/`)) throw new Error('Cross-platform file access rejected');
  const url = base + filename.split('/').map(encodeURIComponent).join('/') +
    (method === 'GET' ? '?ref=' + encodeURIComponent(session.branch) : '');
  const response = await fetch(url,{method,redirect:'error',signal:AbortSignal.timeout(60000),
    headers:{Authorization:`Bearer ${token}`,Accept:method === 'GET' ? 'application/vnd.github.raw+json' : 'application/vnd.github+json',
      'X-GitHub-Api-Version':'2022-11-28','Content-Type':'application/json'},
    ...(body ? {body:JSON.stringify(body)} : {})});
  if (method === 'GET' && response.status === 404) return null;
  if (!response.ok) throw new Error(`Relay GitHub ${method} HTTP ${response.status}`);
  return response.json();
}
async function relay(body,res) {
  const value = JSON.parse(body);
  if (value.model !== session.model || value.think !== 'low' || value.stream !== true ||
      !Array.isArray(value.messages) || value.messages.some(m => typeof m.content !== 'string') ||
      (value.options?.num_ctx && value.options.num_ctx > 131072) ||
      (value.options?.num_predict && value.options.num_predict > 32000)) throw new Error('Unapproved model/request settings');
  if (++count > Math.min(session.max_requests_per_platform || 32,128)) throw new Error('Relay request limit reached');
  const id = randomUUID(), created = new Date().toISOString();
  const requestHash = sha256(body);
  const aad = {repo,branch:session.branch,run_id:runId,platform,request_id:id,
    request_sha256:requestHash,kind:'request',created_at:created,model:session.model};
  const envelope = seal({privateKey:keys.privateKey,recipientPublicKey:session.public_key,aad,plaintext:body});
  const record = {request_id:id,request_sha256:requestHash,created_at:created,status:'queued'};
  records.push(record); save();
  await github('PUT',`requests/${platform}/${id}.json`,{branch:session.branch,
    message:`Encrypted native relay request ${platform} ${id}`,
    content:Buffer.from(JSON.stringify(envelope)).toString('base64')});
  // Empty NDJSON lines contain no fabricated model data and keep urllib's read
  // timeout alive while the actual inference completes at the workstation.
  res.writeHead(200,{'Content-Type':'application/x-ndjson','Cache-Control':'no-store'});
  res.write('\n');
  const heartbeat = setInterval(() => {if (!res.destroyed) res.write('\n');},15000);
  try {
    const deadline = Date.now() + 1800000;
    while (Date.now() < deadline) {
      if (res.destroyed) throw new Error('Application closed inference connection');
      const reply = await github('GET',`responses/${platform}/${id}.json`);
      if (reply) {
        const responseAAD = reply.aad;
        for (const field of ['repo','branch','run_id','platform','request_id','request_sha256','model']) {
          if (responseAAD[field] !== aad[field]) throw new Error('Response routing mismatch');
        }
        if (responseAAD.kind !== 'response' || !Number.isFinite(Date.parse(responseAAD.created_at)) ||
            Date.parse(responseAAD.created_at) < Date.parse(created) - 1000 ||
            Date.parse(responseAAD.created_at) > Date.now() + 300000 ||
            Date.now() - Date.parse(responseAAD.created_at) > 2400000) throw new Error('Response age/kind rejected');
        const payload = JSON.parse(open({privateKey:keys.privateKey,expectedSenderPublicKey:session.public_key,
          aad:responseAAD,envelope:reply}).toString('utf8'));
        let stream = Buffer.from(payload.body_base64 || '', 'base64');
        if (payload.body_encoding === 'gzip+base64') stream = gunzipSync(stream,{maxOutputLength:64*1024*1024});
        if (payload.model !== session.model || payload.request_sha256 !== requestHash ||
            payload.response_sha256 !== sha256(stream) || !payload.started_at || !payload.completed_at) throw new Error('Response provenance failed');
        const started = Date.parse(payload.started_at), completed = Date.parse(payload.completed_at);
        if (!Number.isFinite(started) || !Number.isFinite(completed) || completed < started ||
            started < Date.parse(created) - 300000 || completed > Date.parse(responseAAD.created_at) + 300000)
          throw new Error('Inference timestamps failed provenance validation');
        record.status = payload.status === 200 ? 'received' : 'upstream_error';
        Object.assign(record,{received_at:new Date().toISOString(),started_at:payload.started_at,
          completed_at:payload.completed_at,response_sha256:payload.response_sha256,
          upstream_status:payload.relay_error?null:payload.status,relay_response_status:payload.status,
          actual_model:payload.actual_model||null,inference_performed:payload.inference_performed!==false,
          relay_error:payload.relay_error===true});
        save();
        if (payload.status !== 200) throw new Error(payload.relay_error ?
          String(payload.error||'Authorized relay configuration rejected before inference') :
          `Authorized workstation inference HTTP ${payload.status}`);
        res.end(stream); return;
      }
      await sleep(5000);
    }
    throw new Error('Authorized workstation response exceeded 30-minute bound');
  } catch(error) {record.status='failed'; record.error=String(error.message); save(); throw error;}
  finally {clearInterval(heartbeat);}
}
const server = http.createServer(async(req,res) => {
  if (req.method === 'GET' && req.url === '/relay-health') {res.end(JSON.stringify({ready:true,model:session.model,transport:'encrypted-file-relay'})); return;}
  if (req.method !== 'POST' || req.url !== '/api/chat') {res.writeHead(404);res.end('Only actual chat calls are relayed');return;}
  let body = Buffer.alloc(0);
  try {
    for await (const chunk of req) {body=Buffer.concat([body,chunk]);if(body.length>2000000)throw new Error('Request exceeded public-case limit');}
    const work = relay(body,res); pending.add(work);
    try {await work;} finally {pending.delete(work);}
  } catch(error) {
    if (!res.headersSent) res.writeHead(502,{'Content-Type':'application/x-ndjson'});
    res.end(JSON.stringify({error:String(error.message)})+'\n');
  }
});
server.listen(11434,'127.0.0.1',() => {save();fs.writeFileSync(path.join(out,'relay-ready.json'),JSON.stringify({port:11434,pid:process.pid,run_id:runId,platform,model:session.model}));});
server.on('error',error => {console.error('Relay listener failed:',error.code);process.exit(1);});
process.on('SIGTERM',() => {save();server.close();process.exit(pending.size ? 2 : 0);});
