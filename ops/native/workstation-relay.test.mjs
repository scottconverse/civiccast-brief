import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as fs from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';

test('workstation bridge rejects wrong repo, main branch, run or model before any credential/API access',()=>{
  const root=fs.mkdtempSync(path.join(os.tmpdir(),'native-workstation-scope-'));
  const script=fileURLToPath(new URL('./workstation-relay.mjs',import.meta.url));
  const valid={repo:'scottconverse/civiccast-brief',branch:'native-relay/scope-test',run_id:'123',
    model:'deepseek-v4.1-flash:1017-cloud'};
  try{
    for(const bad of [{repo:'other/repo'},{branch:'main'},{run_id:null},{model:'unapproved-model'}]){
      const config=path.join(root,'config.json');fs.writeFileSync(config,JSON.stringify({...valid,...bad}));
      const r=spawnSync(process.execPath,[script,config],{encoding:'utf8',timeout:3000});
      assert.equal(r.status,1);assert.match(r.stderr,/scope rejected/);
      assert.equal(fs.existsSync(path.join(root,'state.json')),false);
    }
  }finally{fs.rmSync(root,{recursive:true,force:true});}
});
