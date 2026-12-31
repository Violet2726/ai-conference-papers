import { readLimited } from '../contracts/bytes.ts'
import { isObject, isPin } from '../contracts/catalog.ts'
import { database } from './db.ts'
import { hash, Problem, report, requireThat } from './http.ts'
import { limits, MiB } from './policy.ts'
import { attachOriginal } from './originals.ts'
import { deliveryScope, deliveryToken } from './vault.ts'

const maxResult = 2 * MiB
function deployment() {
  const host = process.env.VERCEL_URL
  requireThat(host && /^[a-z0-9.-]+\.vercel\.app$/.test(host), 'CLOUD_UNAVAILABLE', 503)
  return host
}
export function deliveryFor(id: string, attempt: string, offer: boolean) {
  const host = deployment(),
    route = 'https://' + host + '/api/delivery?path='
  return {
    result: route + 'result',
    ...(offer ? { original: route + 'original' } : {}),
    token: deliveryToken(id, attempt, host),
  }
}

function terminal(record: unknown, id: string) {
  requireThat(
    isObject(record) &&
      ((typeof record.code === 'string' && /^[A-Z_]+$/.test(record.code) && !record.task) ||
        (isObject(record.task) &&
          record.task.id === id &&
          ['succeeded', 'failed', 'cancelled'].includes(String(record.task.status)) &&
          isObject(record.files))),
    'INVALID_RESULT',
    422,
  )
  return record
}
export function localTerminal(record: unknown, id: string) {
  const bytes = Buffer.from(JSON.stringify(terminal(record, id)))
  requireThat(bytes.length <= maxResult, 'INVALID_RESULT', 503)
  return bytes
}

// A successful response only acknowledges durable receipt. All application
// validations, output hashes and publication are still owned by the consumer.
export async function receive(request: Request, path: string) {
  requireThat(request.method === 'POST' && (path === 'original' || path === 'result'), 'NOT_FOUND', 404)
  const { id, attempt } = deliveryScope(request.headers.get('authorization'), deployment())
  const max = path === 'original' ? 1024 : maxResult
  requireThat(
    request.headers.get('content-type') === 'application/json' &&
      request.body &&
      Number(request.headers.get('content-length') ?? 0) <= max,
    'INVALID_RESULT',
    422,
  )
  let bytes: Buffer, value: unknown
  try {
    bytes = Buffer.from(await readLimited(request.body, max))
    value = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes))
  } catch {
    throw new Problem(422, 'INVALID_RESULT')
  }
  if (path === 'result') terminal(value, id)
  await database().begin(async (tx) => {
    const [row] = await tx`select id,owner,paper,request#>>'{source,snapshot}' as snapshot,
        task->>'source_sha256' as sha, result from jobs
      where id=${id} and attempt=${attempt} and command is not null
        and status='running' and deadline>clock_timestamp() for update`
    requireThat(row, 'STALE_ATTEMPT', 409)
    if (path === 'original') {
      requireThat(
        !row.result &&
          row.snapshot &&
          row.paper &&
          isObject(value) &&
          isPin(value.sha256) &&
          typeof value.bytes === 'number' &&
          Number.isSafeInteger(value.bytes) &&
          value.bytes > 4 &&
          value.bytes <= limits.max_pdf_bytes &&
          (row.sha === '0'.repeat(64) || row.sha === value.sha256),
        'INVALID_RESULT',
        422,
      )
      const attached = await attachOriginal(
        tx,
        { id, owner: row.owner, paper: row.paper, snapshot: row.snapshot },
        { bytes: value.bytes, sha256: value.sha256 },
      )
      requireThat(attached, 'SOURCE_MISS', 404)
    } else if (row.result) {
      requireThat(Buffer.isBuffer(row.result) && row.result.equals(bytes), 'CONFLICTING_RESULT', 409)
    } else {
      await tx`update jobs set result=${bytes} where id=${id}`
    }
  })
  report('delivery.committed', { job: id, stage: path })
  return new Response(null, {
    status: 204,
    headers: { 'X-ACP-Received': hash(bytes), 'Cache-Control': 'private, no-store' },
  })
}
