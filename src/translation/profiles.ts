import { shallowRef } from 'vue'
import { isObject, fail } from '../data/types.ts'
import type { Provider, Order, Range } from './contract.ts'
import { apiBase, type CloudModel } from './endpoint.ts'

export const cloudEnabled =
  import.meta.env?.VITE_CLOUD_TRANSLATION === '1' && location.protocol === 'https:'
export type Profile = CloudModel & { label: string; remember: boolean }
export const profiles = shallowRef<Profile[]>([])
export const hasKey = shallowRef(new Set<string>())
const keys = new Map<string, string>()
let namespace = ''
let revision: string | null = null

export function resetProfiles() {
  namespace = ''
  revision = null
  keys.clear()
  profiles.value = []
  hasKey.value = new Set()
}
export function loadProfiles(reader: string) {
  resetProfiles()
  namespace = 'papers.models.' + reader
  try {
    revision = localStorage.getItem(namespace)
    const records: unknown = JSON.parse(revision ?? '[]')
    if (!Array.isArray(records)) return
    for (const p of records) {
      if (
        !isObject(p) ||
        typeof p.id !== 'string' ||
        !/^m[a-f0-9]{32}$/.test(p.id) ||
        profiles.value.some((item) => item.id === p.id) ||
        typeof p.base_url !== 'string' ||
        apiBase(p.base_url) !== p.base_url ||
        typeof p.model !== 'string' ||
        !p.model.trim() ||
        p.model.length > 200 ||
        typeof p.label !== 'string' ||
        typeof p.reasoning !== 'boolean'
      )
        continue
      const remember = p.remember === true && typeof p.key === 'string' && p.key.length >= 8
      const { id, base_url, model, label, reasoning } = p
      profiles.value = [
        ...profiles.value,
        {
          id,
          base_url,
          model,
          label,
          reasoning,
          remember,
          legacy_max_tokens: p.legacy_max_tokens === true,
          json_mode: p.json_mode !== false,
        },
      ]
      if (remember) keys.set(id, String(p.key))
    }
    hasKey.value = new Set(keys.keys())
  } catch {
    /* A blocked store is reported on save. No automatic fallback to another credential. */
  }
}
function unchanged() {
  if (!namespace || localStorage.getItem(namespace) !== revision) fail('MODEL_CHANGED')
}
export function credential(p: CloudModel) {
  unchanged()
  const record = profiles.value.find((r) => r.id === p.id)
  if (record && record.base_url === p.base_url && record.model === p.model)
    return keys.get(record.id) ?? ''
  return ''
}
export function saveProfile(previous: string, p?: Profile, secret = '') {
  unchanged()
  const next = profiles.value.filter((item) => item.id !== previous)
  const pending = new Map(keys)
  pending.delete(previous)
  if (p) {
    if (secret) pending.set(p.id, secret)
    next.unshift(p)
  }
  const data = JSON.stringify(
    next.map((item) => (item.remember ? { ...item, key: pending.get(item.id) } : item)),
  )
  try {
    if (next.length) localStorage.setItem(namespace, data)
    else localStorage.removeItem(namespace)
  } catch {
    return fail('MODEL_STORAGE')
  }
  revision = next.length ? data : null
  keys.clear()
  for (const [id, value] of pending) keys.set(id, value)
  hasKey.value = new Set(keys.keys())
  profiles.value = next
}
export function cloudProviders(): Provider[] {
  return profiles.value.map(({ id, base_url, label, model }) => ({
    id,
    label,
    origin: base_url,
    models: [model],
    requires_key: true,
    input_usd_per_million_tokens: null,
    output_usd_per_million_tokens: null,
  }))
}

export type Preferences = { provider?: string; pages?: Range; bilingual?: boolean; mono?: boolean }
// One set of choices per signed-in reader. Never persist consent, keys, filenames,
// service limits or paper identifiers in preferences.
export function defaults(): Preferences {
  if (!namespace) return {}
  try {
    const p: unknown = JSON.parse(localStorage.getItem(namespace + '.choices') ?? '{}')
    if (!isObject(p)) return {}
    const result: Preferences = {}
    if (typeof p.provider === 'string' && profiles.value.some((m) => m.id === p.provider))
      result.provider = p.provider
    if (p.pages === 'all') result.pages = 'all'
    else if (
      isObject(p.pages) &&
      Number.isSafeInteger(p.pages.first) &&
      Number.isSafeInteger(p.pages.last) &&
      Number(p.pages.first) >= 1 &&
      Number(p.pages.last) >= Number(p.pages.first)
    ) {
      result.pages = { first: Number(p.pages.first), last: Number(p.pages.last) }
    }
    if (p.bilingual === true || p.mono === true) {
      result.bilingual = p.bilingual === true
      result.mono = p.mono === true
    }
    return result
  } catch {
    return {}
  }
}
export function prefer(provider: string, order?: Order) {
  if (!namespace) return
  const prefs = defaults()
  prefs.provider = provider
  if (order?.kind === 'pdf' && order.pages) {
    prefs.pages = order.pages
    prefs.bilingual = order.outputs.includes('bilingual')
    prefs.mono = order.outputs.includes('monolingual')
  }
  try {
    localStorage.setItem(namespace + '.choices', JSON.stringify(prefs))
  } catch {
    /* Submission is already acknowledged. */
  }
}
