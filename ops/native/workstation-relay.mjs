// Authorized public-case inference bridge. No personal credential leaves Windows.
import * as fs from 'node:fs';
import * as path from 'node:path';
import {execFileSync} from 'node:child_process';
import {gzipSync,gunzipSync} from 'node:zlib';
import {open,seal,sha256} from './relay-crypto.mjs';
import {summarizeProviderStream} from './relay-model.mjs';

const configPath = process.argv[2];
const cfg = JSON.parse(fs.readFileSync(configPath,'utf8'));
const root = path.dirname(configPath);
const recovery = process.argv[3] === '--recover' ? process.argv[4] : null;
const repo = 'scottconverse/civiccast-brief';
const helper = 'C:\\Users\\scott\\.codex\\github-pat.ps1';
if (cfg.repo !== repo || !/^native-relay\/[a-zA-Z0-9_-]{6,80}$/.test(cfg.branch) ||
    !/^\d+$/.test(String(cfg.run_id)) || cfg.model !== 'deepseek-v4.1-flash:1017-cloud')
  throw new Error('Workstation relay scope rejected');
const state = {owner_pid:process.pid,started_at:new Date().toISOString(),repo,branch:cfg.branch,
  run_id:String(cfg.run_id),model:cfg.model,effort:'low',status:'running',requests:[],errors:[]};
const seen = new Set(), counts = {macos:0,ubuntu24:0};
let stopping = false, controller;
process.on('SIGTERM',()=>{stopping=true;controller?.abort();});
process.on('SIGINT',()=>{stopping=true;controller?.abort();});
const sleep = ms=>new Promise(resolve=>setTimeout(resolve,ms));
function save(){fs.writeFileSync(path.join(root,recovery?'recovery-state.json':'state.json'),JSON.stringify(state,null,2));}
function api(endpoint, body){
  let temp;
  try {
    const args=['-NoProfile','-NonInteractive','-File',helper,'gh','api',endpoint];
    if(body){temp=path.join(root,'encrypted-put.json');fs.writeFileSync(temp,JSON.stringify(body));args.push('--method','PUT','--input',temp);}
    return JSON.parse(execFileSync('powershell.exe',args,{encoding:'utf8',maxBuffer:20*1024*1024,
      windowsHide:true,timeout:90000,stdio:['ignore','pipe','pipe']}));
  } finally {if(temp)fs.unlinkSync(temp);}
}
function rawBlob(sha){
  const blob=api(`repos/${repo}/git/blobs/${sha}`);
  if(blob.encoding!=='base64'||blob.size>4*1024*1024)throw new Error('Relay blob encoding/size rejected');
  return Buffer.from(blob.content.replace(/\s/g,''),'base64');
}
function validate(envelope,filename){
  const aad=envelope.aad;
  if(aad.repo!==repo||aad.branch!==cfg.branch||aad.run_id!==String(cfg.run_id)||
     !['macos','ubuntu24'].includes(aad.platform)||aad.kind!=='request'||aad.model!==cfg.model||
     !/^[a-f0-9-]{36}$/.test(aad.request_id)||!filename.endsWith(`/${aad.platform}/${aad.request_id}.json`)||
     !/^[a-f0-9]{64}$/.test(aad.request_sha256)||!Number.isFinite(Date.parse(aad.created_at))||
     Date.parse(aad.created_at)>Date.now()+300000||Date.now()-Date.parse(aad.created_at)>2400000)
    throw new Error('Request routing/age rejected');
  const plain=open({privateKey:cfg.private_key,expectedSenderPublicKey:envelope.sender_public,aad,envelope});
  if(plain.length>2*1024*1024||sha256(plain)!==aad.request_sha256)throw new Error('Request size/hash rejected');
  const body=JSON.parse(plain);
  if(body.model!==cfg.model||body.think!=='low'||body.stream!==true||!Array.isArray(body.messages)||
     body.messages.length!==1||body.messages[0].role!=='user'||typeof body.messages[0].content!=='string'||
     body.options?.num_ctx>131072||body.options?.num_predict>32000)throw new Error('Actual provider request settings rejected');
  const prompt=body.messages[0].content;
  if(/-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|sk-(?:proj-)?[A-Za-z0-9_-]{25,}/.test(prompt))
    throw new Error('Potential secret material rejected before inference');
  if(!/(Denver|Finance|Governance)/i.test(prompt))throw new Error('Prompt lacks approved public-case context');
  if(++counts[aad.platform]>32)throw new Error('Per-platform request budget reached');
  return {aad,plain};
}
async function infer(envelope,filename){
  const {aad,plain}=validate(envelope,filename);
  const folder=path.join(root,aad.platform,aad.request_id);fs.mkdirSync(folder,{recursive:true});
  fs.writeFileSync(path.join(folder,'request.json'),plain);
  fs.writeFileSync(path.join(folder,'request-envelope.json'),JSON.stringify(envelope));
  const record={platform:aad.platform,request_id:aad.request_id,request_sha256:aad.request_sha256,
    queued_at:aad.created_at,started_at:new Date().toISOString(),status:'inferencing',model:cfg.model,effort:'low'};
  state.requests.push(record);save();
  controller=new AbortController();const deadline=setTimeout(()=>controller.abort(),1800000);
  let status,raw;
  try{
    const response=await fetch('http://127.0.0.1:11434/api/chat',{method:'POST',redirect:'error',
      headers:{'Content-Type':'application/json'},body:plain,signal:controller.signal});
    status=response.status;
    const parts=[];let size=0;
    for await(const part of response.body){size+=part.length;if(size>64*1024*1024)throw new Error('Provider stream exceeded bound');parts.push(part);}
    raw=Buffer.concat(parts);
  } finally {clearTimeout(deadline);controller=undefined;}
  const completed=new Date().toISOString();
  fs.writeFileSync(path.join(folder,'response.ndjson.gz'),gzipSync(raw));
  await publishResponse(envelope,folder,record,raw,status,completed,'actual_upstream_stream_completion');
}
async function publishResponse(envelope,folder,record,raw,status,completed,completionEvidence,
  statusEvidence='actual_upstream_http_response_status'){
  const aad=envelope.aad,responseHash=sha256(raw);
  const {chunks,final,actual_model,actual_models}=summarizeProviderStream(raw,cfg.model);
  Object.assign(record,{completed_at:completed,
    upstream_http_status:statusEvidence==='actual_upstream_http_response_status'?status:null,
    relay_response_status:status,upstream_status_evidence:statusEvidence,response_sha256:responseHash,
    actual_model,actual_models,completion_evidence:completionEvidence,
    prompt_tokens:final?.prompt_eval_count,output_tokens:final?.eval_count,done_reason:final?.done_reason,
    api_errors:chunks.filter(c=>c.error).map(c=>String(c.error)),status:'response_ready'});save();
  const payload={status,body_encoding:'gzip+base64',body_base64:gzipSync(raw).toString('base64'),
    response_sha256:responseHash,model:cfg.model,actual_model,actual_models,
    completion_evidence:completionEvidence,upstream_status_evidence:statusEvidence,
    started_at:record.started_at,completed_at:completed,
    request_sha256:aad.request_sha256,provider:'existing-authorized-workstation-ollama'};
  const responseAAD={...aad,kind:'response',created_at:new Date().toISOString()};
  const reply=seal({privateKey:cfg.private_key,recipientPublicKey:envelope.sender_public,
    aad:responseAAD,plaintext:Buffer.from(JSON.stringify(payload))});
  const target=`responses/${aad.platform}/${aad.request_id}.json`;
  fs.writeFileSync(path.join(folder,'response-envelope.json'),JSON.stringify(reply));
  const responseCommit=api(`repos/${repo}/contents/${target}`,{branch:cfg.branch,
    message:`Authentic encrypted native inference ${aad.platform} ${aad.request_id}`,
    content:Buffer.from(JSON.stringify(reply)).toString('base64')});
  record.response_commit=responseCommit.commit.sha;record.status='delivered';save();
}
async function recoverSavedResponse(){
  if(!/^(macos|ubuntu24)\/[a-f0-9-]{36}$/.test(recovery))throw new Error('Recovery request identity rejected');
  const original=JSON.parse(fs.readFileSync(path.join(root,'state.json'),'utf8'));
  if(!['failed','stopped','deadline_reached'].includes(original.status)||!original.finished_at)
    throw new Error('Recovery requires a terminal original worker');
  try{process.kill(original.owner_pid,0);throw new Error('Original worker PID is still present; recovery refused');}
  catch(error){if(error.code!=='ESRCH')throw error;}
  const [platform,id]=recovery.split('/');
  const folder=path.join(root,platform,id);
  const envelope=JSON.parse(fs.readFileSync(path.join(folder,'request-envelope.json'),'utf8'));
  const {aad,plain}=validate(envelope,`requests/${recovery}.json`);
  const originalRequest=fs.readFileSync(path.join(folder,'request.json'));
  if(!plain.equals(originalRequest))throw new Error('Recovery request bytes differ from authenticated request');
  const prior=original.requests.find(r=>r.platform===platform&&r.request_id===id&&r.request_sha256===aad.request_sha256);
  if(!prior?.started_at)throw new Error('Original inference start record is required');
  const responseFile=path.join(folder,'response.ndjson.gz');
  const raw=gunzipSync(fs.readFileSync(responseFile),{maxOutputLength:64*1024*1024});
  const completed=fs.statSync(responseFile).mtime.toISOString();
  const record={...prior,recovered_without_new_inference:true,recovery_started_at:new Date().toISOString(),
    original_worker_pid:original.owner_pid,original_terminal_at:original.finished_at};
  // The original state.json remains untouched. Recovery evidence has its own state file.
  state.requests.push(record);save();
  const summary=summarizeProviderStream(raw,cfg.model);
  if(!summary.final?.done||summary.chunks.some(c=>c.error))throw new Error('Saved stream does not prove successful completed inference');
  await publishResponse(envelope,folder,record,raw,200,completed,
    'saved_authentic_response_file_mtime_not_original_finish_timestamp',
    'original_http_status_not_persisted_successful_completed_ollama_stream_relayed_as_200');
  state.status='recovered_same_call';
}
save();
try{
  const run=api(`repos/${repo}/actions/runs/${cfg.run_id}`);
  if(run.head_sha!==cfg.source_commit||run.head_branch!=='candidate/native-operator-20261203'||
     run.name!=='Native public meeting with authorized writer relay')throw new Error('Unapproved workflow run/head');
  if(recovery){await recoverSavedResponse();}
  let lastHead='';
  while(!recovery&&!stopping&&Date.now()<Date.parse(cfg.deadline)){
    if(fs.existsSync(path.join(root,'STOP'))){stopping=true;break;}
    const ref=api(`repos/${repo}/git/ref/heads/${cfg.branch}`);
    if(ref.object.sha!==lastHead){
      lastHead=ref.object.sha;
      const tree=api(`repos/${repo}/git/trees/${lastHead}?recursive=1`);
      if(tree.truncated)throw new Error('Relay tree truncated');
      const files=tree.tree.filter(x=>x.type==='blob'&&/^requests\/(macos|ubuntu24)\/[a-f0-9-]{36}\.json$/.test(x.path));
      const replies=new Set(tree.tree.filter(x=>x.path.startsWith('responses/')).map(x=>x.path.replace('responses/','requests/')));
      for(const file of files){
        if(seen.has(file.path)||replies.has(file.path))continue;
        seen.add(file.path);
        await infer(JSON.parse(rawBlob(file.sha)),file.path);
        if(stopping)break;
      }
    }
    if(!stopping)await sleep(15000);
  }
  if(!recovery)state.status=stopping?'stopped':'deadline_reached';
}catch(error){state.status='failed';state.errors.push({at:new Date().toISOString(),type:error.name,message:error.message});}
state.finished_at=new Date().toISOString();save();
if(state.status==='failed')process.exitCode=1;
