import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as fs from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';

test('native client rejects out-of-scope repository, branch and source before any network operation', () => {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(),'native-relay-scope-'));
  const client = fileURLToPath(new URL('./native-relay.mjs',import.meta.url));
  const source = {version:1,repo:'scottconverse/civiccast-brief',branch:'native-relay/unit-test',
    model:'deepseek-v4.1-flash:1017-cloud',allowed_source:'DenverFinanceGovernance2025-03-25clip16783'};
  try {
    for (const bad of [{repo:'unrelated/repository'},{branch:'main'},{allowed_source:'private-input'}]) {
      const filename = path.join(folder,'session.json');
      fs.writeFileSync(filename,JSON.stringify({...source,...bad}));
      const result = spawnSync(process.execPath,[client,filename,path.join(folder,'out')],{
        env:{...process.env,GITHUB_ACTIONS:'true',GITHUB_RUN_ID:'123',GITHUB_TOKEN:'unit-test-not-a-credential',RELAY_PLATFORM:'macos'},
        encoding:'utf8',timeout:3000});
      assert.equal(result.status,1);
      assert.match(result.stderr,/scope rejected|Unapproved public case/);
      assert.doesNotMatch(result.stderr,/unit-test-not-a-credential/);
      assert.equal(fs.existsSync(path.join(folder,'out')),false);
    }
  } finally {fs.rmSync(folder,{recursive:true,force:true});}
});
