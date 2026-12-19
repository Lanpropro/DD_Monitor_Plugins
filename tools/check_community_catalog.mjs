// Verify the exact published bytes with the same public key as the store signer.
import { verify } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { Buffer } from 'node:buffer'

const [publicKey, tag, digest] = process.argv.slice(2)
const envelope = JSON.parse(readFileSync(0, 'utf8'))
const payload = Buffer.from(envelope.payload, 'base64')
const key = { key: { kty: 'OKP', crv: 'Ed25519', x: Buffer.from(publicKey, 'base64').toString('base64url') }, format: 'jwk' }
if (!verify(null, payload, key, Buffer.from(envelope.signature, 'base64'))) {
  throw new Error('Invalid store catalog signature')
}
const catalog = JSON.parse(payload)
if (catalog.repository !== 'Lanpropro/DD_Monitor_Plugins' || catalog.schema !== 1 || catalog.channel !== 'stable') {
  throw new Error('Unexpected store catalog')
}
const release = catalog.releases.find(row => row.tag_name === tag)
if (!release) process.exit(2)
if (!release.assets.some(asset => asset.digest === 'sha256:' + digest && asset.catalog?.full_sha256 === digest)) {
  throw new Error('Published package differs from verified ZIP')
}
