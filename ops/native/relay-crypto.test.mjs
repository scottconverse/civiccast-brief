import {test} from 'node:test';
import assert from 'node:assert/strict';
import {generateKeys,seal,open,sha256} from './relay-crypto.mjs';

test('X25519 peers authenticate request and actual response without replay across request IDs', () => {
  const native = generateKeys(), workstation = generateKeys();
  const payload = Buffer.from('{"model":"deepseek-v4.1-flash:1017-cloud","think":"low"}');
  const aad = {repo:'scottconverse/civiccast-brief',branch:'native-relay/test',run_id:'123',
    platform:'macos',request_id:'id1',request_sha256:sha256(payload),kind:'request',created_at:new Date().toISOString(),model:'deepseek-v4.1-flash:1017-cloud'};
  const request = seal({privateKey:native.privateKey,recipientPublicKey:workstation.publicKey,aad,plaintext:payload});
  assert.deepEqual(open({privateKey:workstation.privateKey,expectedSenderPublicKey:native.publicKey,aad,envelope:request}),payload);
  const responseAAD = {...aad,kind:'response'};
  const response = seal({privateKey:workstation.privateKey,recipientPublicKey:native.publicKey,aad:responseAAD,plaintext:Buffer.from('actual stream')});
  assert.equal(open({privateKey:native.privateKey,expectedSenderPublicKey:workstation.publicKey,aad:responseAAD,envelope:response}).toString(),'actual stream');
  assert.throws(() => open({privateKey:workstation.privateKey,expectedSenderPublicKey:native.publicKey,aad:{...aad,request_id:'id2'},envelope:request}));
  assert.throws(() => open({privateKey:workstation.privateKey,expectedSenderPublicKey:generateKeys().publicKey,aad,envelope:request}));
  const corrupt = structuredClone(request); corrupt.ciphertext = Buffer.alloc(Buffer.from(corrupt.ciphertext,'base64').length).toString('base64');
  assert.throws(() => open({privateKey:workstation.privateKey,expectedSenderPublicKey:native.publicKey,aad,envelope:corrupt}));
});
