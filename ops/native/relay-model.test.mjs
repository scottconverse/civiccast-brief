import {test} from 'node:test';
import assert from 'node:assert/strict';
import {summarizeProviderStream} from './relay-model.mjs';

test('exact authorized cloud-route alias is recorded without altering response bytes',()=>{
  const raw=Buffer.from('{"model":"deepseek-v4.1-flash:1017","message":{"content":"actual"}}\n{"model":"deepseek-v4.1-flash:1017","done":true,"eval_count":8}\n');
  const before=Buffer.from(raw);
  const summary=summarizeProviderStream(raw,'deepseek-v4.1-flash:1017-cloud');
  assert.equal(summary.actual_model,'deepseek-v4.1-flash:1017');
  assert.equal(summary.final.eval_count,8);
  assert.deepEqual(raw,before);
});
test('other models and approximate alias spellings are rejected',()=>{
  for(const model of ['deepseek-v4.1-flash:1017-other','deepseek-v4.1-flash:1018','qwen3.5:4b']) {
    assert.throws(()=>summarizeProviderStream(Buffer.from(JSON.stringify({model,done:true})),'deepseek-v4.1-flash:1017-cloud'),/identity differs/);
  }
  assert.throws(()=>summarizeProviderStream(Buffer.from('{"model":"deepseek-v4.1-flash:1017","done":true}'),'another-route'),/identity differs/);
});
