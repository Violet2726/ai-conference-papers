import { randomUUID } from 'node:crypto'
import { del } from '@vercel/blob'
import { isPin } from '../src/data/types.ts'
import { hash, Problem, requireThat } from './http.ts'
import { database, lockAccount } from './db.ts'
import { check } from './sandbox.ts'
import { receipt, record } from './jobs.ts'
import { limits, pdfUrl } from './policy.ts'
import {
  fileExpiry,
  findUpload,
  grant,
  publicUpload,
  signedFile,
  uploadPath,
  verifyFile,
  type StoredFile,
} from './storage.ts'

type Body = Record<string, unknown>
export async function reserve(owner: string, key: string, body: Body) {
  const { bytes, sha256 } = body
  requireThat(body.rights_confirmed === true && isPin(sha256))
  requireThat(
    typeof bytes === 'number' &&
      Number.isSafeInteger(bytes) &&
      bytes > 4 &&
      bytes <= limits.max_pdf_bytes,
    'PDF_TOO_LARGE',
    413,
  )
  const fingerprint = hash(sha256 + ':' + bytes)
  const item = await database().begin(async (tx) => {
    await lockAccount(tx, owner)
    const prior = await receipt(tx, owner, key, 'upload', fingerprint)
    if (prior) return findUpload(tx, owner, prior)
    const [match] = await tx<StoredFile[]>`select * from files where owner=${owner} and kind='upload'
      and sha256=${sha256} and bytes=${bytes} and pages>0 and (expires_at is null or expires_at>now())
      order by expires_at desc nulls first limit 1 for share`
    const id = match?.id ?? randomUUID()
    if (!match)
      await tx`insert into files(id,owner,kind,path,sha256,bytes,expires_at)
      values(${id},${owner},'upload',${uploadPath(owner, id)},${sha256},${bytes},now()+interval '15 minutes')`
    await record(tx, owner, key, 'upload', fingerprint, id)
    return match ?? (await findUpload(tx, owner, id))
  })
  if (item.pages) return { upload: publicUpload(item) }
  requireThat(item.path, 'INVALID_RESULT', 503)
  return {
    id: item.id,
    url: await grant(item.path, 'put', Math.min(600000, item.expires_at!.getTime() - Date.now()), bytes),
  }
}
function inspected(result: Body) {
  const { bytes, sha256, pages } = result
  requireThat(
    isPin(sha256) &&
      typeof bytes === 'number' &&
      Number.isSafeInteger(bytes) &&
      bytes > 4 &&
      bytes <= limits.max_pdf_bytes &&
      typeof pages === 'number' &&
      Number.isSafeInteger(pages) &&
      pages > 0,
    'INVALID_PDF',
  )
  return { bytes, sha256, pages }
}

export async function inspect(owner: string, id: string) {
  const item = await database().begin((tx) => findUpload(tx, owner, id))
  if (item.pages) return publicUpload(item)
  try {
    const input = await signedFile(item, 300000)
    const result = inspected(await check('inspect', { input }, [input.url]))
    requireThat(result.sha256 === item.sha256 && result.bytes === item.bytes, 'INVALID_PDF')
    const [verified] = await database()<StoredFile[]>`update files set pages=${result.pages},
      expires_at=created_at+interval '7 days' where owner=${owner} and id=${id} and kind='upload'
      and expires_at>now() returning *`
    requireThat(verified, 'NOT_FOUND', 404)
    return publicUpload(verified)
  } catch (e) {
    if (
      e instanceof Problem &&
      ['INVALID_PDF', 'PDF_TOO_LARGE', 'PDF_PAGE_LIMIT_EXCEEDED', 'UNSUPPORTED_SCANNED_PDF'].includes(
        e.message,
      )
    ) {
      const rejected =
        await database()`delete from files where id=${id} and owner=${owner} and pages is null returning path`
      if (rejected.length && item.path) await del(item.path).catch(() => {})
    }
    throw e
  }
}

export async function importUrl(owner: string, key: string, body: Body) {
  requireThat(body.rights_confirmed === true)
  const url = pdfUrl(body.url),
    fingerprint = hash(url.href)
  const found = await database().begin(async (tx) => {
    const prior = await receipt(tx, owner, key, 'upload', fingerprint)
    return prior ? publicUpload(await findUpload(tx, owner, prior)) : null
  })
  if (found) return found
  const id = randomUUID(),
    path = uploadPath(owner, id),
    destination = await grant(path, 'put', 210000)
  // Retain a verifiable public identifier for arXiv. Arbitrary signed paths,
  // query parameters and local filenames stay out of account metadata.
  const origin =
    url.hostname === 'arxiv.org' && /^\/pdf\/\d{4}\.\d{4,5}(v\d+)?(?:\.pdf)?$/.test(url.pathname)
      ? url.hostname + url.pathname.replace(/\.pdf$/, '')
      : url.hostname
  const result = inspected(
    await check('import', { url: url.href, publishers: [url.hostname], destination }, [
      url.href,
      destination,
    ]),
  )
  await verifyFile(path, result)
  const item = await database().begin(async (tx) => {
    await lockAccount(tx, owner)
    const prior = await receipt(tx, owner, key, 'upload', fingerprint)
    if (prior) return publicUpload(await findUpload(tx, owner, prior))
    const [row] = await tx<
      StoredFile[]
    >`insert into files(id,owner,kind,path,sha256,bytes,pages,expires_at,origin)
      values(${id},${owner},'upload',${path},${result.sha256},${result.bytes},${result.pages},${fileExpiry()},${origin}) returning *`
    await record(tx, owner, key, 'upload', fingerprint, id)
    return publicUpload(row!)
  })
  if (item.upload_id !== id) await del(path).catch(() => {})
  return item
}
