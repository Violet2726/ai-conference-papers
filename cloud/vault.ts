import { createCipheriv, createDecipheriv, createHmac, randomBytes, timingSafeEqual } from 'node:crypto'
import { Problem, requireThat, uuid } from './http.ts'

export type Envelope = { version: string; nonce: string; ciphertext: string; tag: string }
export function activeVersion() {
  const version = process.env.ACP_KEY_VERSION
  requireThat(version && /^[1-9][0-9]{0,5}$/.test(version), 'KEY_UNAVAILABLE', 503)
  return version
}
function key(version: string) {
  const value = process.env['ACP_KEY_V' + version]
  requireThat(value && /^[A-Za-z0-9+/]{43}=$/.test(value), 'KEY_UNAVAILABLE', 503)
  return Buffer.from(value, 'base64')
}
// Bound to one execution and one deployment. The sandbox never receives
// the signing key or a capability for a different job.
function deliveryMac(version: string, id: string, attempt: string, deployment: string) {
  return createHmac('sha256', key(version))
    .update(JSON.stringify(['paper-delivery', deployment, id, attempt]))
    .digest()
}
export function deliveryToken(id: string, attempt: string, deployment: string) {
  const version = activeVersion()
  const mac = deliveryMac(version, id, attempt, deployment).toString('hex')
  return [version, id, attempt, mac].join('.')
}
export function deliveryScope(authorization: string | null, deployment: string) {
  const parts = /^Bearer ([1-9][0-9]{0,5})\.([a-f0-9-]{36})\.([a-f0-9-]{36})\.([a-f0-9]{64})$/.exec(
    authorization ?? '',
  )
  requireThat(parts && uuid(parts[2]) && uuid(parts[3]), 'FORBIDDEN', 403)
  const id = parts[2],
    attempt = parts[3]
  requireThat(
    parts[1] === activeVersion() &&
      timingSafeEqual(Buffer.from(parts[4]!, 'hex'), deliveryMac(parts[1], id, attempt, deployment)),
    'FORBIDDEN',
    403,
  )
  return { id, attempt }
}

// Stable only within this owner and secret version. No bare digests of API keys.
export function credentialTag(owner: string, value: string, version = activeVersion()) {
  return (
    version +
    '.' +
    createHmac('sha256', key(version))
      .update(JSON.stringify(['order-key', owner, value]))
      .digest('hex')
  )
}
// Context is constructed only from authenticated database fields. Moving a
// ciphertext to another account, endpoint, job or version invalidates its tag.
export function context(owner: string, id: string, base: string, revision: number | null) {
  return JSON.stringify(['papers', owner, id, base, revision])
}
export function encrypt(value: string, binding: string): Envelope {
  const version = activeVersion(),
    nonce = randomBytes(12)
  const cipher = createCipheriv('aes-256-gcm', key(version), nonce, { authTagLength: 16 })
  cipher.setAAD(Buffer.from(binding))
  const data = Buffer.concat([cipher.update(value, 'utf8'), cipher.final()])
  return {
    version,
    nonce: nonce.toString('base64'),
    ciphertext: data.toString('base64'),
    tag: cipher.getAuthTag().toString('base64'),
  }
}
export function decrypt(secret: Envelope, binding: string) {
  try {
    const decipher = createDecipheriv(
      'aes-256-gcm',
      key(secret.version),
      Buffer.from(secret.nonce, 'base64'),
      { authTagLength: 16 },
    )
    decipher.setAAD(Buffer.from(binding))
    decipher.setAuthTag(Buffer.from(secret.tag, 'base64'))
    return Buffer.concat([
      decipher.update(Buffer.from(secret.ciphertext, 'base64')),
      decipher.final(),
    ]).toString('utf8')
  } catch {
    throw new Problem(503, 'KEY_UNAVAILABLE')
  }
}
