import { shallowRef } from 'vue'
import { isObject, fail } from '../data/types.ts'
import type { Provider } from './contract.ts'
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
    for (const p of records.slice(0, 12)) {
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
      profiles.value = [...profiles.value, { id, base_url, model, label, reasoning, remember }]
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
    if (next.length >= 12) fail('TOO_MANY_PROFILES')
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
