// Public-case relay envelope. No application/provider settings or credentials are changed.
import {generateKeyPairSync, createPublicKey, createPrivateKey, diffieHellman, hkdfSync,
  createHash, randomBytes, createCipheriv, createDecipheriv, timingSafeEqual} from 'node:crypto';

export const sha256 = data => createHash('sha256').update(data).digest('hex');
export function generateKeys() {
  const pair = generateKeyPairSync('x25519');
  return {privateKey: pair.privateKey.export({type:'pkcs8',format:'pem'}),
    publicKey: pair.publicKey.export({type:'spki',format:'pem'})};
}
function publicDer(key) {return createPublicKey(key).export({type:'spki',format:'der'});}
function sharedKey(privateKey, publicKey, aad) {
  const secret = diffieHellman({privateKey:createPrivateKey(privateKey),publicKey:createPublicKey(publicKey)});
  return Buffer.from(hkdfSync('sha256', secret, Buffer.from(sha256('civiccast-native-relay-v1'),'hex'),
    Buffer.from(JSON.stringify(aad)), 32));
}
export function seal({privateKey,recipientPublicKey,aad,plaintext}) {
  const iv = randomBytes(12), key = sharedKey(privateKey,recipientPublicKey,aad);
  const cipher = createCipheriv('aes-256-gcm',key,iv);
  cipher.setAAD(Buffer.from(JSON.stringify(aad)));
  const ciphertext = Buffer.concat([cipher.update(plaintext),cipher.final()]);
  key.fill(0);
  return {version:1,sender_public:createPublicKey(createPrivateKey(privateKey)).export({type:'spki',format:'pem'}),
    aad,iv:iv.toString('base64'),tag:cipher.getAuthTag().toString('base64'),ciphertext:ciphertext.toString('base64')};
}
export function open({privateKey,expectedSenderPublicKey,aad,envelope}) {
  if (envelope.version !== 1 || JSON.stringify(envelope.aad) !== JSON.stringify(aad)) throw new Error('Envelope routing/AAD mismatch');
  const expected = publicDer(expectedSenderPublicKey), actual = publicDer(envelope.sender_public);
  if (actual.length !== expected.length || !timingSafeEqual(actual,expected)) throw new Error('Envelope sender mismatch');
  const key = sharedKey(privateKey,expectedSenderPublicKey,aad);
  try {
    const decipher = createDecipheriv('aes-256-gcm',key,Buffer.from(envelope.iv,'base64'));
    decipher.setAAD(Buffer.from(JSON.stringify(aad)));
    decipher.setAuthTag(Buffer.from(envelope.tag,'base64'));
    return Buffer.concat([decipher.update(Buffer.from(envelope.ciphertext,'base64')),decipher.final()]);
  } finally {key.fill(0);}
}
