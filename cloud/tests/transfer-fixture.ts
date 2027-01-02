// A private, in-memory transport for delivery.test.ts. All state transitions
// run through the application's queue consumer and the test PostgreSQL.
import { hash } from '../../cloud/http.ts'
export const objects = new Map<string, Buffer>()
export const removed: string[] = []
export const boxes = new Map<string, { status: string; row?: unknown; stop(): Promise<void> }>()
export const transport: {
  expires?: Date
  beforeRead?: () => Promise<void>
  beforeDelete?: (paths: string[]) => Promise<void>
  unavailable?: boolean
  remote?: Buffer
  uploads?: number
} = {}
export async function get(path: string) {
  const content = objects.get(path)
  if (!content) return
  await transport.beforeRead?.()
  return {
    statusCode: 200,
    blob: { size: content.length },
    stream: new Response(new Uint8Array(content)).body,
  }
}
export const head = async () => ({ expiresAt: transport.expires })
export async function del(paths: string | string[]) {
  if (transport.unavailable) throw Error('offline')
  await transport.beforeDelete?.([paths].flat())
  for (const path of [paths].flat()) {
    removed.push(path)
    objects.delete(path)
  }
}
export async function setTtl(path: string, options: { ttlDays: null }) {
  if (!objects.has(path) || options.ttlDays !== null) throw Error('unexpected retention change')
}
export async function lookup(attempt: string) {
  return boxes.get(attempt)
}
export async function progress(box: { row: unknown }) {
  return box.row
}
function unexpected(): never {
  throw Error('Unexpected provider operation')
}
export { unexpected as boot, unexpected as command, unexpected as put }
export const issueSignedToken = async () => null
export const presignUrl = async (_: unknown, { pathname }: { pathname: string }) => ({
  presignedUrl: 'https://lab.invalid/' + pathname,
})
export async function check(
  action: string,
  {
    destination,
    known,
  }: { destination: string; known?: { bytes: number; sha256: string; pages: number } },
) {
  if (action !== 'import' || !transport.remote) return unexpected()
  const file = transport.remote
  const info = { bytes: file.length, sha256: hash(file), pages: 8 }
  if (known?.bytes === info.bytes && known.pages === info.pages && known.sha256 === info.sha256)
    return { ...info, matched: true }
  objects.set(new URL(destination).pathname.slice(1), file)
  transport.uploads = (transport.uploads ?? 0) + 1
  return info
}
