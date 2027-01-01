import assert from 'node:assert/strict'
import { createHash, randomUUID } from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'
import { execFileSync } from 'node:child_process'
import { join } from 'node:path'

const [work] = process.argv.slice(2)
const url = new URL(process.env.ACP_TEST_DATABASE_URL)
assert.ok(['localhost', '127.0.0.1', '[::1]'].includes(url.hostname), 'Use a local, disposable Web test database')
process.env.DATABASE_URL = url.href
delete process.env.ACP_DATABASE_NAME
const load = (name) => import('../../../cloud/'+name+'.ts')
const { database } = await load('db')
const { validateBackup, backupFiles } = await import('../../../contracts/backup.ts')
const { features, orderFor, initial } = await load('policy')
const { updateModel } = await load('models')
const { sync } = await load('library')
const { prepare } = await import('../../../web/src/library/exchange.ts')
const { mergePdfPositions } = await import('../../../contracts/position.ts')
const { rename, retention } = await load('auth')
const sql = database()
const digest = (file) => createHash('sha256').update(readFileSync(join(work, file))).digest('hex')
const write = (file, data) => writeFileSync(join(work, file), JSON.stringify(data))
const read = (file) => JSON.parse(readFileSync(join(work, file)))
const swift = (step) => execFileSync(join(work, 'Exchange'), [work, step], { stdio: 'inherit', env: { PATH: process.env.PATH } })
const subject = randomUUID()
try {
  const [{ id: owner }] = await sql`INSERT INTO accounts (subject,email) VALUES (${subject},'interop@example.org') RETURNING id`

  const id = 'm' + randomUUID().replaceAll('-', '')
  const profile = { id, base_url: 'https://api.example.org/v1', model: 'compatible/academic', reasoning: false, legacy_max_tokens: false, json_mode: true }
  const [model] = await updateModel(owner, { action: 'save', version: 0, store: false, id, label: 'Interop', profile })
  write('config', { owner, model, features })
  const account = await rename(owner, '  跨端 Interop  ')
  assert.equal(account.name, '跨端 Interop')
  write('account', account)
  const { task } = await import('../../../contracts/translation.ts')
  const capture = process.env.ACP_SERVICE_CAPTURE
  if (capture) {
    const { job, result } = JSON.parse(readFileSync(capture))
    assert.equal(job.status, 'succeeded')
    assert.equal(job.source.reader_paper_id, 'acl-2023-short.133')
    write('completed', task(job))
    write('artifact', result)
  }
  const pdfCapture = process.env.ACP_PDF_CAPTURE
  if (pdfCapture) {
    const { job } = JSON.parse(readFileSync(pdfCapture))
    assert.equal(job.status, 'succeeded')
    assert.equal(job.kind, 'pdf')
    assert.equal(job.source.reader_paper_id, 'acl-2023-short.133')
    assert.equal(job.source_sha256, 'd4e9e7ebb223af1fcdb4933e9a177e62a304647576984bcba6615bd6212b2358')
    assert.ok(job.quality.page_mapping.length)
    write('completed-pdf', task(job))
    const damaged = structuredClone(job)
    damaged.quality.page_mapping[0].output_page += 1
    assert.throws(() => task(damaged))
    write('damaged-mapping', damaged)
    const inflated = structuredClone(job)
    inflated.quality.coverage.verified = job.quality.coverage.required + 1
    assert.throws(() => task(inflated))
    write('damaged-counts', inflated)
  }
  const exchange = await import('../../../web/src/data/exchange.ts')
  const { queryFrom } = await import('../../../contracts/query.ts')
  const review = exchange.review(features.snapshot, queryFrom({ q: 'retrieval', years: [2023], venues: ['acl'] }),
    ['acl-2023-short.133'])
  write('web-review', review)
  swift('prepare')
  const pref = read('native-retain')
  assert.deepEqual(pref, { retain: true, base: false, revision: account.preference_revision })
  const saved = await retention(owner, pref)
  assert.equal(saved.preferences.retain, true)
  await assert.rejects(retention(owner, { ...pref, retain: false }), { message: 'PREFERENCES_CHANGED' })
  const updated = await rename(owner, read('native-profile').name)
  assert.equal(updated.name, '文献笔记')
  write('account', updated)
  console.log('Verified actual Web account name, retention updates and stale preference rejection.')
  const add = read('add-model')
  assert.equal(Object.hasOwn(add, 'key'), false)
  write('models', await updateModel(owner, add))
  swift('models')
  const switched = await updateModel(owner, read('default-model'))
  assert.equal(switched[0].id, id)
  const cleared = await updateModel(owner, read('clear-model'))
  const stale = read('delete-model')
  await assert.rejects(updateModel(owner, stale), { message: 'MODEL_CHANGED' })
  const removed = await updateModel(owner, { ...stale, version: cleared.find(row => row.id === stale.id).version })
  assert.deepEqual(removed, [model])
  console.log('Verified Swift → Web model save, default selection, credential omission and revision checks.')
  const received = exchange.parseReview(read('swift-review'))
  assert.deepEqual(received, { ...review, created_at: received.created_at })
  const [pin, criteria] = read('identity')
  assert.equal(read('search-link'), 'https://ai-conference-papers-web.vercel.app' + exchange.searchPath(pin, criteria))
  console.log('Verified Web → Swift → Web public review and snapshot-pinned query URL.')
  if (pdfCapture) {
    const { quality } = read('completed-pdf')
    const { locatedReasons } = await import('../../../contracts/editions.ts')
    assert.deepEqual(read('review-pages'), locatedReasons(quality).map(r => r.source_pages ?? []))
    assert.deepEqual(read('review-counts'), ['required', 'verified', 'retained', 'source_pages', 'checked_pages']
      .map(k => quality.coverage[k] ?? null))
    console.log('Verified Services PDF page mapping, review signals and coverage. Rejected damaged records.')
  }
  const { citationLink } = await import('../../../contracts/formats.ts')
  const { Core } = await import('../../../paperdata/reader/core.ts')
  const core = await Core.open()
  const references = read('references')
  assert.deepEqual(read('links'), references.map(citationLink))
  assert.equal(readFileSync(join(work, 'refs.bib'), 'utf8'), core.format(references, 'bibtex'))
  assert.equal(readFileSync(join(work, 'refs.ris'), 'utf8'), core.format(references, 'ris'))
  assert.deepEqual(read('refs.json'), JSON.parse(core.format(references, 'csl-json')))
  console.log('Matched Web links, BibTeX, RIS and CSL JSON for %d published records.', references.length)
  const text = orderFor(read('text'), profile)
  const pdf = orderFor(read('pdf'), profile)
  assert.deepEqual(pdf.pages, { first: 2, last: 4 })
  assert.equal(pdf.source.snapshot, features.snapshot)
  const job = initial(randomUUID(), text, Date.now())
  assert.equal(digest('digest'), job.source_sha256)
  write('job', job)
  write('config', { owner, model, features, queryID: digest('identity'), sourceHash: job.source_sha256,
    translationID: capture ? digest('translation-identity') : undefined })
  swift('save')
  const batch = read('batch')
  const reply = await sync(owner, batch)
  assert.equal(reply.accepted.length, capture ? 3 : 2)
  assert.deepEqual((await sync(owner, batch)).accepted, reply.accepted)
  const accepted = await prepare(batch, reply)
  assert.equal(accepted.rows.length, reply.accepted.length)
  write('reply', reply)
  swift('edit')
  if (capture) {
    const row = reply.changes.find((r) => r.table === 'translations')
    assert.equal(row.value.abstract, read('artifact').abstract)
    assert.equal(row.value.title, read('artifact').title)
    console.log('Verified Services artifact in Swift and Web library.')
  }
  const old = reply.changes.find((r) => r.table === 'papers')
  const value = { ...old.value, note: old.value.note + ' · Web', version: 2, read: true,
    modified: 810, tags: [...old.value.tags, '网页'],
    pdfPosition: mergePdfPositions(old.value.pdfPosition, {
      sha256: old.value.pdfPosition.sha256, page: 7, first: 7, last: 9, at: 770,
    }) }
  await sync(owner, { cursor: reply.cursor, edits: [{ key: old.key, table: old.table, value, base: old.revision, mutation: randomUUID() }] })
  const pending = read('batch')
  const collision = await sync(owner, pending)
  assert.equal(collision.conflicts.length, 1)
  write('reply', collision)
  const page = await prepare(pending, collision)
  assert.equal(page.rows.length, 1)
  const merged = page.reconcile('papers', old.value, pending.edits[0].value, page.rows[0].value)
  assert.ok(merged.conflict && merged.changed)
  assert.deepEqual([merged.value.pdfPosition, ...merged.value.pdfPosition.others].map(p => p.page), [7, 4, 2])
  assert.deepEqual(merged.value.pdfPosition.others[1], old.value.pdfPosition)
  swift('merge')
  assert.deepEqual(read('merged'), merged.value)
  console.log('Matched WASM and native decisions on the same PostgreSQL conflict and simultaneous excerpts.')
  const final = await sync(owner, read('batch'))
  assert.equal(final.accepted.length, 1)
  assert.equal(final.changes[0].value.tags.length, 4)
  assert.ok(final.changes[0].value.note.endsWith('iPhone'))
  write('reply', final)
  swift('done')
  assert.equal(read('batch').edits.length, 0)
  const native = read('from-iphone')
  const records = await validateBackup(native)
  assert.equal(records.length, capture ? 3 : 2)
  const data = { papers: [], queries: [], translations: [] }
  for (const row of records) data[row.table].push(row.value)
  const parts = await backupFiles(data)
  assert.equal(parts.length, 1)
  writeFileSync(join(work, 'from-web'), new Uint8Array(await parts[0].arrayBuffer()))
  swift('restore')
  console.log('Verified iOS backup → Web validation → Web export → new native library and repeat import.')
  console.log('Swift ↔ Web PostgreSQL passed. Orders, source digest, pinned query, PDF position, retry and concurrent note/tag edits.')
} finally {
  await sql`DELETE FROM accounts WHERE subject=${subject}`
  await sql.end()
}
