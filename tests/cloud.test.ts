import { strict as assert } from 'node:assert'
import { randomBytes, randomUUID } from 'node:crypto'
import { test } from 'node:test'
import api from '../api/translation.ts'
import { apiBase } from '../src/translation/endpoint.ts'
import { capabilities, task } from '../src/translation/contract.ts'
import {
  login,
  hash,
  authenticate,
  completion,
  callback,
  features,
  initial,
  orderFor,
  profile,
  MiB,
  limits,
  storageBytes,
} from '../server/policy.ts'
import { admit, findJob, findUpload, receipt, root, type Store } from '../server/storage.ts'
import { completed } from '../server/runner.ts'

const secret = () => randomBytes(32).toString('base64url')
const primary = secret(),
  other = secret()
process.env.ACP_INVITES = [hash(primary), hash(other)].join(',')
process.env.ACP_SANDBOX = 'test'
process.env.VERCEL_URL = 'example.org'
process.env.BLOB_STORE_ID = 'test'
const identity = login(primary)
const alternate = login(other)
const url = 'https://example.org/api/translation?path='
const cookie = identity.cookie.split(';')[0]!
const reader = identity.reader
const p = {
  id: 'm' + randomUUID().replaceAll('-', ''),
  base_url: 'https://api.example.org/v1',
  model: 'family/model-2',
  reasoning: false,
}
const example = {
  kind: 'summary',
  source: {
    type: 'text',
    title: 'A private title',
    abstract: 'Private prose.',
    reader_paper_id: 'icml-2025-abc',
  },
  outputs: ['text'],
  rights_confirmed: true,
  provider_id: p.id,
  model: p.model,
  target_language: 'zh-CN',
  limits: { requests: 3, input_tokens: 12000, output_tokens: 4096, seconds: 90 },
}
const order = orderFor(example, p)
const job = () => ({
  task: initial(randomUUID(), order, Date.now()),
  files: {},
  deadline: Date.now() + 1000,
  reserve: MiB,
})
const store = (): Store => ({ jobs: [], uploads: [], receipts: [] })

test('cloud session and queued jobs implement the shared reader contract without retaining text', () => {
  assert.equal(capabilities(features).pdf, true)
  const t = task(job().task)
  assert.equal(
    t.source_sha256,
    hash(JSON.stringify({ abstract: example.source.abstract, title: example.source.title })),
  )
  const state = JSON.stringify(t)
  for (const value of [
    example.source.title,
    example.source.abstract,
    p.base_url,
    primary,
    reader.secret,
  ])
    assert(!state.includes(value))
})

test('an invite, cookie, callback, reader ID and model credential are not interchangeable', () => {
  assert.match(identity.cookie, /Secure; SameSite=Strict; HttpOnly/)
  assert(!identity.cookie.includes(primary))
  const req = (id: string, value = cookie) =>
    new Request(url + 'translations', { headers: { cookie: value, 'x-acp-reader': id } })
  assert.deepEqual(authenticate(req(reader.id)), reader)
  assert.throws(() => authenticate(req(alternate.reader.id)), /READER_CHANGED/)
  assert.throws(() => authenticate(req(reader.id, cookie + '1')), /CLOUD_SIGN_IN/)
  assert.throws(() => login(hash(primary)), /INVALID_INVITE/)
  assert.throws(() => profile({ profile: p, key: primary }), /INVALID_PROVIDER_KEY/)
  const signed = completion(reader, randomUUID())
  assert.equal(callback(signed).reader.id, reader.id)
  assert.throws(() => callback({ ...signed, id: randomUUID() }), /FORBIDDEN/)
  assert.throws(() => callback({ ...signed, owner: alternate.reader.id }), /FORBIDDEN/)
  assert.notEqual(root(reader), root(alternate.reader))
})

test('rejected callers cannot reserve compute, obtain uploads or fetch private jobs', async () => {
  for (const path of ['translations', 'uploads', 'models', 'test', 'operations/' + randomUUID()]) {
    const result = await api.fetch(
      new Request(url + path, {
        method: 'POST',
        headers: { 'x-acp-client': '1', authorization: 'Bearer ' + secret() },
      }),
    )
    assert.equal(result.status, 401)
    assert.match(result.headers.get('cache-control')!, /no-store/)
  }
  const forged = await api.fetch(
    new Request(url + 'translations', {
      method: 'POST',
      headers: { cookie, 'x-acp-client': '1', origin: 'https://bad.example', 'x-acp-reader': reader.id },
    }),
  )
  assert.equal(forged.status, 403)
  const token = secret()
  const invalid = await api.fetch(
    new Request(url + 'test', {
      method: 'POST',
      headers: {
        cookie,
        'x-acp-client': '1',
        'x-acp-reader': reader.id,
        'content-type': 'application/json',
      },
      body: JSON.stringify({ key: token, profile: { ...p, base_url: 'https://localhost' } }),
    }),
  )
  assert.equal(invalid.status, 403)
  assert(!(await invalid.text()).includes(token))
})
test('only canonical compatible HTTPS endpoints and selected models can be submitted', () => {
  assert.equal(apiBase('https://API.example.org:443/v1/'), p.base_url)
  for (const base_url of [
    'http://host.org',
    'https://user@host.org',
    'https://localhost',
    'https://localhost.local',
    'https://127.1',
    'https://10.0.0.1',
    'https://[::1]',
    'https://x.org:8080',
    'https://api.example.org/%2f',
    'https://x.org/?k=1',
    'https://x.org#x',
    'https://x.org/../secret',
    'https://x.org/v1/chat/completions',
    'https://a.org\\@b.org',
  ]) {
    assert.equal(apiBase(base_url), undefined)
    assert.throws(() => profile({ profile: { ...p, base_url }, key: secret() }))
  }
  assert.throws(() => orderFor({ ...example, rights_confirmed: false }, p))
  assert.throws(() => orderFor({ ...example, model: 'another' }, p))
  assert.throws(() => orderFor({ ...example, limits: { ...example.limits, seconds: 9999 } }, p))
  const source = {
    type: 'paper',
    snapshot: features.snapshot,
    paper_id: 'icml-2025-abc',
    url: 'https://not-the-publisher.example',
  }
  const pdf = { ...example, kind: 'pdf', outputs: ['bilingual'], source }
  assert.deepEqual(orderFor({ ...pdf, pages: { first: 2, last: 39 } }, p).pages, { first: 2, last: 39 })
  assert.throws(() => orderFor({ ...pdf, pages: { first: 2, last: 1 } }, p))
  const request = orderFor({ ...pdf, pages: 'all' }, p)
  assert.equal('url' in request.source, false)
  assert.throws(() =>
    orderFor({ ...pdf, pages: 'all', source: { ...source, snapshot: '0'.repeat(64) } }, p),
  )
})

test('conditional ledger admission and operation fingerprints bound reuse and resource consumption', () => {
  const d = store()
  for (let i = 0; i < limits.max_active_jobs; i++) d.jobs.push(job())
  assert.throws(() => admit(d, 'summary'), /CLOUD_BUSY/)
  assert.throws(() => findJob(store(), d.jobs[0]!.task.id), /NOT_FOUND/)
  assert.throws(() => findUpload(d, randomUUID()), /NOT_FOUND/)
  const op = {
    id: randomUUID(),
    key: hash(randomUUID()),
    fingerprint: hash('first'),
    kind: 'translation' as const,
    until: Date.now() + 3600,
  }
  d.receipts.push(op)
  assert.equal(receipt(d, op.key, op.kind, op.fingerprint), op)
  assert.throws(() => receipt(d, op.key, 'upload', op.fingerprint), /IDEMPOTENCY_CONFLICT/)
  assert.throws(() => receipt(d, op.key, op.kind, hash('second')), /IDEMPOTENCY_CONFLICT/)
  const empty = store()
  assert.throws(() => admit(empty, 'pdf', storageBytes + 1), /CLOUD_STORAGE_FULL/)
  for (let i = 0; i < 80; i++)
    for (const k of ['pdf', 'summary', 'check', 'upload'] as const) admit(empty, k)
  assert.throws(() => admit(d, 'upload', storageBytes), /CLOUD_STORAGE_FULL/)
})

test('worker loss is visible, cancellation wins over IPC shutdown and no partial set is published', () => {
  const j = job()
  assert.equal(completed(j, null).task.error?.code, 'WORKER_SHUTDOWN')
  assert.equal(completed(j, null).task.usage_state, 'unknown')
  assert.equal(completed({ ...j, deadline: 0 }, null).task.error?.code, 'TASK_TIMEOUT')
  const done = {
    ...j.task,
    status: 'succeeded',
    available_outputs: ['text'],
    artifact_state: 'available',
  }
  assert.throws(() => completed(j, { task: done, files: {} }), /INVALID_RESULT/)
  const files = { text: { bytes: 20, sha256: hash('example') } }
  assert.deepEqual(completed(j, { task: done, files }).files, files)
  j.task.status = 'cancelling'
  for (const data of [
    null,
    { code: 'SERVICE_NOT_READY' },
    { task: { ...j.task, status: 'failed' }, files: {} },
    { task: done, files },
  ]) {
    const result = completed(j, data)
    assert.equal(result.task.status, 'cancelled')
    assert.equal(result.task.error?.code, 'TASK_CANCELLED')
    assert.deepEqual(result.files, {})
  }
})

test('browser keys are opt-in, reader and endpoint scoped, and cleared with the profile', async () => {
  const { loadProfiles, resetProfiles, credential, saveProfile, profiles } =
    await import('../src/translation/profiles.ts')
  const memory = new Map<string, string>()
  const local = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: {
      getItem: (k: string) => memory.get(k) ?? null,
      setItem: (k: string, v: string) => memory.set(k, v),
      removeItem: (k: string) => memory.delete(k),
    },
  })
  const key = secret()
  try {
    loadProfiles(reader.id)
    saveProfile('', { ...p, label: 'title', remember: false }, key)
    assert.equal(credential(p), key)
    assert(![...memory.values()].join('').includes(key))
    loadProfiles(reader.id)
    assert.equal(credential(p), '')
    assert.equal(profiles.value[0]?.model, p.model)
    saveProfile(p.id, { ...p, label: 'research', remember: true }, key)
    loadProfiles(alternate.reader.id)
    assert.equal(profiles.value.length, 0)
    assert.equal(credential(p), '')
    loadProfiles(reader.id)
    assert.equal(credential(p), key)
    assert.equal(credential({ ...p, base_url: 'https://else.example/v1' }), '')
    assert.equal(credential({ ...p, id: 'm' + hash('unrelated').slice(0, 32) }), '')
    saveProfile(p.id)
    assert.equal(memory.size, 0)
    assert.equal(credential(p), '')
    memory.set('papers.models.' + reader.id, '[]')
    assert.throws(() => credential(p), /MODEL_CHANGED/)
  } finally {
    resetProfiles()
    if (local) Object.defineProperty(globalThis, 'localStorage', local)
    else Reflect.deleteProperty(globalThis, 'localStorage')
  }
})
