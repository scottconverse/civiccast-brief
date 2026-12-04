// Acceptance transport scope, derived only from an authenticated public-case
// script write and its actual delivered response. This changes no product check.
import {summarizeProviderStream} from './relay-model.mjs';

const WRITE_PREFIX = 'You write the script for a two-host audio episode about one city council meeting.';
const CLAIMS_MARKER = 'Claims (the only facts you may use):\n';
export const CHECK_PREFIX = 'You check one line of a podcast script against the source claims.\n\nSource claims (the only facts the script may state):\n';
const CHECK_SUFFIX = '\n\nAnswer with one JSON object and nothing else:\n' +
  '{"states_fact": true or false, "supported": true or false, "problem": "..."}\n' +
  '- states_fact: false only when the line is a reaction, a question or a pleasantry that states no fact about the meeting.\n' +
  '- supported: true only when the cited claims state every fact in the line, including every number, date, name, vote and outcome. A changed number, or a name the claims do not use, makes it false.\n' +
  '- problem: the unsupported words in the line, or an empty string.\n';
const SPEAKERS = {S1:'Pat',S2:'Alex',CHAPTER:'the chapter title'};

export function scriptCheckScope(requestPlain, rawResponse, model) {
  const request = JSON.parse(requestPlain);
  const prompt = request.messages?.[0]?.content;
  if (typeof prompt !== 'string' || !prompt.startsWith(WRITE_PREFIX)) return [];
  const at = prompt.lastIndexOf(CLAIMS_MARKER);
  if (at < 0 || !/(Denver|Finance|Governance)/i.test(prompt)) return [];
  const claims = JSON.parse(prompt.slice(at + CLAIMS_MARKER.length));
  if (!Array.isArray(claims) || claims.some(c=>typeof c.id!=='string'||typeof c.text!=='string')) throw new Error('Authenticated script claims are malformed');
  const known = new Map(claims.map(c=>[c.id,c.text]));
  const {chunks,final} = summarizeProviderStream(rawResponse,model);
  if (!final?.done || chunks.some(c=>c.error)) throw new Error('Script scope requires a successful completed actual response');
  const answer = chunks.map(c=>c.message?.content || '').join('');
  const lines = answer.split(/\r?\n/).map(s=>s.trim()).filter(s=>s&&!s.startsWith('```')).map(s=>JSON.parse(s.replace(/,$/,'')));
  if (!lines.length || lines.length > 100 || lines.some(line=>
      !Object.hasOwn(SPEAKERS,line.speaker)||typeof line.text!=='string'||!line.text.trim()||!Array.isArray(line.claim_ids)||
      line.claim_ids.some(id=>typeof id!=='string'||!known.has(id)))) throw new Error('Actual delivered script line format/claim scope rejected');
  return lines.map(line=>{
    const facts = line.claim_ids.length ? line.claim_ids.map(id=>`[${id}] ${known.get(id)}`).join('\n') : 'none (no claim is cited)';
    const text = line.text.trim();
    return {speaker:line.speaker,text,claim_ids:line.claim_ids,
      prompt:CHECK_PREFIX + facts + `\n\nScript line, spoken by ${SPEAKERS[line.speaker]}: "${text}"` + CHECK_SUFFIX};
  });
}

export function promptScope(prompt, knownScriptPrompts) {
  if (prompt.startsWith('You check one line of a podcast script against the source claims.')) {
    if (!knownScriptPrompts.has(prompt)) throw new Error('Script model-check prompt does not exactly match the authenticated delivered script');
    return 'authenticated_script_line_check';
  }
  if (!/(Denver|Finance|Governance)/i.test(prompt)) throw new Error('Prompt lacks approved public-case context');
  return 'approved_public_case';
}

export function assertLineCheckBudget(required, clientLimit) {
  if(!Number.isInteger(clientLimit)||clientLimit<1||clientLimit>128)throw new Error('Invalid bounded native client request limit');
  if(required>clientLimit)throw new Error(`Relay client budget ${clientLimit} cannot complete ${required} authenticated script line checks; no further inference attempted`);
}
