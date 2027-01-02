import { fail } from '../../../contracts/catalog.ts'
import type { Output, Task } from '../../../contracts/translation.ts'
import { localCore, prepareLocal } from '../data/local.ts'

type Edition = Exclude<Output, 'text'>
export type PdfRequest =
  | { kind: Edition; id: string }
  | { kind: 'original'; sha256: string }
  | { kind: 'upload'; id: string; sha256: string; bytes?: number }

export function pdfRequest(task: Task, kind: Edition | 'original'): PdfRequest {
  if (kind !== 'original') return { kind, id: task.id }
  const sha256 = task.source_sha256
  if (!sha256 || sha256 === '0'.repeat(64)) fail('INTEGRITY_FAILED')
  const upload = task.source.upload_id
  return upload ? { kind: 'upload', id: upload, sha256 } : { kind, sha256 }
}

// Parse and retain signed URLs only in the transport. The shared core checks
// the application object key, without the host, delegation or signature.
export async function transferUrl(
  value: unknown,
  owner: string | undefined,
  request: PdfRequest,
  method: 'GET' | 'PUT',
) {
  if (!owner || typeof value !== 'string' || !URL.canParse(value)) fail('INVALID_SERVICE_RESPONSE')
  const u = new URL(value)
  const put = method === 'PUT'
  if (
    u.protocol !== 'https:' ||
    u.username ||
    u.password ||
    u.port ||
    value.includes('#') ||
    value.split('?', 1)[0] !== u.origin + u.pathname ||
    (put
      ? request.kind !== 'upload' || u.hostname !== 'vercel.com' || u.pathname !== '/api/blob/'
      : !/^[a-z0-9]+\.private\.blob\.vercel-storage\.com$/.test(u.hostname))
  )
    fail('INVALID_SERVICE_RESPONSE')
  function single(name: string) {
    const values = u.searchParams.getAll(name)
    if (values.length !== 1 || !values[0]) fail('INVALID_SERVICE_RESPONSE')
    return values[0]
  }
  single('vercel-blob-delegation')
  single('vercel-blob-signature')
  const path = put ? single('pathname') : u.pathname.slice(1)
  await prepareLocal()
  const accepted = localCore()?.scalar<boolean>({
    op: 'pdf_object',
    owner,
    path,
    kind: request.kind,
    id: 'id' in request ? request.id : undefined,
  })
  if (!accepted) fail('INTEGRITY_FAILED')
  return u
}
