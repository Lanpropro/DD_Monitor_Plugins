// Only this step receives the secret. Sign the exact UTF-8 bytes checked by the desktop client.
import { createPrivateKey, createPublicKey, sign } from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'

const seed = Buffer.from(process.env.DDM_STORE_ED25519_SEED || '', 'base64')
if (seed.length !== 32) throw new Error('Missing or invalid store signing key')
const key = createPrivateKey({
  format: 'der', type: 'pkcs8',
  key: Buffer.concat([Buffer.from('302e020100300506032b657004220420', 'hex'), seed])
})
const { x } = createPublicKey(key).export({ format: 'jwk' })
if (Buffer.from(x, 'base64url').toString('base64') !== process.env.DDM_STORE_ED25519_PUBLIC) {
  throw new Error('Store signing key does not match the pinned public key')
}

for (const channel of ['stable', 'preview']) {
  const payload = readFileSync('work/store/' + channel + '.payload')
  const envelope = JSON.stringify({
    payload: payload.toString('base64'),
    signature: sign(null, payload, key).toString('base64')
  }) + '\n'
  if (Buffer.byteLength(envelope) > 4 * 1024 * 1024) throw new Error('Store catalog too large')
  writeFileSync('work/store/' + channel + '.json', envelope)
}
