import { fail } from './catalog.ts'
export async function digest(data: Uint8Array<ArrayBuffer> | string) {
  if (!globalThis.crypto?.subtle) fail('UNSUPPORTED_BROWSER')
  const bytes = typeof data === 'string' ? new TextEncoder().encode(data) : data
  return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)), (v) =>
    v.toString(16).padStart(2, '0'),
  ).join('')
}
export async function readLimited(stream: ReadableStream<Uint8Array>, limit: number) {
  const reader = stream.getReader(),
    parts: Uint8Array[] = []
  let count = 0
  // Consume this single-use stream to EOF or cancel it. Releasing a closed
  // reader can stall WebKit workers after large gzip blocks.
  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    count += value.byteLength
    if (count > limit) {
      await reader.cancel()
      fail('INTEGRITY_FAILED', 'oversize')
    }
    parts.push(value)
  }
  const out = new Uint8Array(count)
  let off = 0
  for (const part of parts) {
    out.set(part, off)
    off += part.length
  }
  return out
}
