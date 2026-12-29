import { isObject } from '../src/data/types.ts'
import { apiBase, type CloudModel } from '../src/translation/endpoint.ts'
import { database, lockAccount, type Tx } from './db.ts'
import { Problem, requireThat } from './http.ts'
import { context, decrypt, encrypt, type Envelope } from './vault.ts'

type Stored = {
  id: string
  label: string
  profile: CloudModel
  version: number
  secret: Envelope | null
  is_default: boolean
}
type Body = Record<string, unknown>
export function modelProfile(raw: unknown, discovery = false): CloudModel {
  requireThat(
    isObject(raw) &&
      typeof raw.id === 'string' &&
      /^m[a-f0-9]{32}$/.test(raw.id) &&
      typeof raw.reasoning === 'boolean' &&
      (raw.legacy_max_tokens === undefined || typeof raw.legacy_max_tokens === 'boolean') &&
      (raw.json_mode === undefined || typeof raw.json_mode === 'boolean'),
    'INVALID_MODEL',
  )
  const base_url = apiBase(raw.base_url)
  requireThat(base_url && base_url === raw.base_url, 'EGRESS_DENIED', 403)
  const model = discovery ? 'discovery' : raw.model
  requireThat(
    typeof model === 'string' &&
      model.trim() === model &&
      model.length &&
      model.length <= 200 &&
      !/[\x00-\x1f\x7f]/.test(model),
    'INVALID_MODEL',
  )
  return {
    id: raw.id,
    base_url,
    model,
    reasoning: raw.reasoning,
    legacy_max_tokens: !!raw.legacy_max_tokens,
    json_mode: raw.json_mode !== false,
  }
}
function validateKey(key: unknown, ...visible: unknown[]): asserts key is string {
  requireThat(
    typeof key === 'string' && /^[!-~]{8,8192}$/.test(key) && !JSON.stringify(visible).includes(key),
    'INVALID_PROVIDER_KEY',
  )
}
async function stored(tx: Tx, owner: string, id: string, version: unknown) {
  const [row] = await tx<Stored[]>`select * from models where owner=${owner} and id=${id} for share`
  requireThat(row, 'NOT_FOUND', 404)
  requireThat(row.version === version, 'MODEL_CHANGED', 409)
  return row
}
function open(owner: string, row: Stored) {
  requireThat(row.secret, 'PROVIDER_KEY_REQUIRED')
  return decrypt(row.secret, context(owner, row.id, row.profile.base_url, row.version))
}

export async function listModels(owner: string) {
  const rows = await database()`select profile,label,version,is_default,secret is not null as has_key
   from models where owner=${owner} order by is_default desc,label,id`
  return rows.map(({ profile, label, version, is_default, has_key }) => ({
    ...profile,
    label,
    version,
    is_default,
    has_key,
  }))
}

export async function updateModel(owner: string, body: Body) {
  const { action, version, id } = body
  requireThat(typeof id === 'string' && /^m[a-f0-9]{32}$/.test(id) && Number.isInteger(version))
  await database().begin(async (tx) => {
    await lockAccount(tx, owner)
    const prior = version === 0 ? undefined : await stored(tx, owner, id, version)
    if (!prior) {
      requireThat(action === 'save')
      const [found] = await tx`select 1 from models where owner=${owner} and id=${id}`
      requireThat(!found, 'MODEL_CHANGED', 409)
    }
    if (action === 'default' && prior) {
      await tx`update models set is_default=false where owner=${owner} and is_default`
      await tx`update models set is_default=true where owner=${owner} and id=${id}`
      return
    }
    if (prior) {
      const active = await tx`select id from jobs where owner=${owner} and profile->>'id'=${id}
        and model_version is not null and status in ('queued','running','cancelling') order by id for update`
      if (active.length) {
        // Freeze only an in-use revision, just before replacing it. Job-bound
        // envelopes are erased atomically on terminal transition.
        requireThat(action === 'save' && body.store === true, 'MODEL_IN_USE', 409)
        const current = open(owner, prior)
        for (const job of active) {
          const copy = encrypt(current, context(owner, job.id, prior.profile.base_url, null))
          await tx`update jobs set one_time_key=${tx.json(copy)},model_version=null where id=${job.id}`
        }
      }
    }
    if (action === 'delete' && prior) {
      await tx`delete from models where owner=${owner} and id=${id}`
      if (prior.is_default)
        await tx`update models set is_default=true where owner=${owner} and id=(
        select id from models where owner=${owner} order by label,id limit 1)`
      return
    }
    if (action === 'clear' && prior) {
      await tx`update models set secret=null,version=version+1 where owner=${owner} and id=${id}`
      return
    }
    requireThat(action === 'save')
    const profile = modelProfile(body.profile),
      label = body.label
    requireThat(
      profile.id === id &&
        typeof label === 'string' &&
        label.trim().length &&
        label.length <= 100 &&
        !/[\x00-\x1f\x7f]/.test(label),
    )
    const next = (prior?.version ?? 0) + 1
    let secret = null
    if (body.store === true) {
      if (!body.key)
        requireThat(
          prior?.secret && prior.profile.base_url === profile.base_url,
          'PROVIDER_KEY_REQUIRED',
        )
      const value = body.key || open(owner, prior!)
      validateKey(value, profile, label)
      secret = encrypt(value, context(owner, id, profile.base_url, next))
    } else requireThat(body.store === false && !body.key)
    const makeDefault =
      body.is_default === true ||
      prior?.is_default ||
      !(await tx`select 1 from models where owner=${owner} limit 1`).length
    if (makeDefault) await tx`update models set is_default=false where owner=${owner} and is_default`
    await tx`insert into models(owner,id,label,profile,version,secret,is_default)
      values(${owner},${id},${label.trim()},${tx.json(profile)},${next},${secret ? tx.json(secret) : null},${makeDefault})
      on conflict(owner,id) do update set label=excluded.label,profile=excluded.profile,version=excluded.version,
      secret=excluded.secret,is_default=excluded.is_default`
  })
  return listModels(owner)
}

// Model checks may change parameters, but a saved key must stay at its original endpoint.
export async function checkInput(owner: string, body: Body, discovery: boolean) {
  const profile = modelProfile(body.profile, discovery)
  let key = body.key
  if (!key) {
    key = await database().begin(async (tx) => {
      const row = await stored(tx, owner, profile.id, body.version)
      requireThat(row.profile.base_url === profile.base_url, 'MODEL_CHANGED', 409)
      return open(owner, row)
    })
  }
  validateKey(key, profile)
  return { profile, key }
}
export async function bindModel(tx: Tx, owner: string, body: Body, id: string) {
  requireThat(typeof body.model_id === 'string')
  const row = await stored(tx, owner, body.model_id, body.version)
  if (body.key !== undefined) {
    validateKey(body.key, row.profile, body.order, body.file_label)
    return {
      profile: row.profile,
      version: null,
      once: encrypt(body.key, context(owner, id, row.profile.base_url, null)),
    }
  }
  requireThat(row.secret, 'PROVIDER_KEY_REQUIRED')
  return { profile: row.profile, version: row.version, once: null }
}

export async function jobKey(
  tx: Tx,
  job: {
    owner: string
    id: string
    profile: CloudModel
    model_version: number | null
    one_time_key: Envelope | null
  },
) {
  const { owner, id, profile, model_version, one_time_key } = job
  if (one_time_key) return decrypt(one_time_key, context(owner, id, profile.base_url, null))
  if (!model_version) throw new Problem(409, 'MODEL_CHANGED')
  const row = await stored(tx, owner, profile.id, model_version)
  requireThat(
    row.profile.base_url === profile.base_url && row.profile.model === profile.model,
    'MODEL_CHANGED',
    409,
  )
  return open(owner, row)
}
