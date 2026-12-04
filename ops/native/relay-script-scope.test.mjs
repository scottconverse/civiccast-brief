import {test} from 'node:test';
import assert from 'node:assert/strict';
import {scriptCheckScope,promptScope,assertLineCheckBudget} from './relay-script-scope.mjs';

test('normal line checks are scoped to exact delivered script text, speaker and cited claims',()=>{
  const request=JSON.stringify({messages:[{content:'You write the script for a two-host audio episode about one city council meeting.\nMeeting: Denver.\nClaims (the only facts you may use):\n'+JSON.stringify([{id:'c01',text:'The motion passed.'}])}]});
  const script=[{speaker:'CHAPTER',text:'The motion',claim_ids:['c01']},{speaker:'S1',text:'The motion passed.',claim_ids:['c01']},{speaker:'S2',text:'The recording is linked below.',claim_ids:[]}];
  const raw=Buffer.from(JSON.stringify({model:'deepseek-v4.1-flash:1017',message:{content:script.map(l=>JSON.stringify(l)).join('\n')},done:true})+'\n');
  const scope=scriptCheckScope(request,raw,'deepseek-v4.1-flash:1017-cloud');
  assert.equal(scope.length,3);
  const known=new Set(scope.map(s=>s.prompt));
  for(const line of scope) assert.equal(promptScope(line.prompt,known),'authenticated_script_line_check');
  for(const changed of [scope[1].prompt.replace('The motion passed.','An unrelated private fact.'),scope[1].prompt+'extra instructions',scope[1].prompt.replace('spoken by Pat','spoken by Alex')])
    assert.throws(()=>promptScope(changed,known),/exactly match/);
  assert.equal(promptScope('Summarize the public Denver Finance meeting.',known),'approved_public_case');
  assert.throws(()=>promptScope('Summarize an unrelated private meeting.',known),/public-case/);
});

test('non-script responses, unknown claims and incomplete streams cannot broaden scope',()=>{
  assert.deepEqual(scriptCheckScope('{"messages":[{"content":"Denver recap request"}]}',Buffer.from('{}'),'deepseek-v4.1-flash:1017-cloud'),[]);
  const request=JSON.stringify({messages:[{content:'You write the script for a two-host audio episode about one city council meeting.\nDenver\nClaims (the only facts you may use):\n[]'}]});
  const raw=Buffer.from(JSON.stringify({model:'deepseek-v4.1-flash:1017',message:{content:'{"speaker":"S1","text":"New fact","claim_ids":["unknown"]}'},done:true}));
  assert.throws(()=>scriptCheckScope(request,raw,'deepseek-v4.1-flash:1017-cloud'),/claim scope/);
});

test('51 actual script checks fail before inference under 32 and fit the bounded 128 client',()=>{
  assert.throws(()=>assertLineCheckBudget(51,32),/no further inference attempted/);
  assert.doesNotThrow(()=>assertLineCheckBudget(51,128));
  for(const invalid of [NaN,0,129])assert.throws(()=>assertLineCheckBudget(51,invalid),/Invalid bounded/);
});
