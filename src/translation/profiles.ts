import { computed, shallowRef } from 'vue'
import { isObject } from '../data/types.ts'
import type { Provider, Order, Range } from './contract.ts'
import type { CloudModel } from './endpoint.ts'
import { accountsEnabled, accountCall, owner } from '../account/session.ts'

export const cloudEnabled = accountsEnabled
export type Profile = CloudModel & {
  label: string
  version: number
  has_key: boolean
  is_default: boolean
}
export const profiles = shallowRef<Profile[]>([])
const temporary = shallowRef<{ id: string; version: number; key: string }>()
export const hasKey = computed(
  () => new Set(profiles.value.filter((p) => p.has_key || !!credential(p)).map((p) => p.id)),
)
const namespace = owner ? 'papers.translation.' + owner : ''
let selected: string | undefined
export function resetProfiles() {
  profiles.value = []
  temporary.value = undefined
  selected = undefined
}
export function loadProfiles(items: Profile[]) {
  profiles.value = items
}
export function credential(p: Profile) {
  const key = temporary.value
  return key && key.id === p.id && key.version === p.version ? key.key : ''
}
export function consumeKey(p: Profile) {
  if (credential(p)) temporary.value = undefined
}
export async function saveProfile(
  p: CloudModel,
  label: string,
  store: boolean,
  isDefault: boolean,
  secret: string,
) {
  const version = profiles.value.find((m) => m.id === p.id)?.version ?? 0
  const next = await accountCall<Profile[]>('models', {
    id: p.id,
    version,
    action: 'save',
    profile: p,
    label,
    store,
    is_default: isDefault,
    ...(store && secret ? { key: secret } : {}),
  })
  const updated = next.find((m) => m.id === p.id)!
  temporary.value = !store && secret ? { id: p.id, version: updated.version, key: secret } : undefined
  loadProfiles(next)
}
export async function changeProfile(p: Profile, action: 'delete' | 'clear' | 'default') {
  const next = await accountCall<Profile[]>('models', { action, id: p.id, version: p.version })
  if (action !== 'default') consumeKey(p)
  loadProfiles(next)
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
// One set of choices per account. Never persist consent, keys, filenames,
// service limits or paper identifiers in preferences.
export function defaults(): Preferences {
  if (!namespace) return {}
  try {
    const p: unknown = JSON.parse(localStorage.getItem(namespace + '.choices') ?? '{}')
    if (!isObject(p)) return {}
    const result: Preferences = {}
    const id = selected ?? profiles.value.find((p) => p.is_default)?.id
    if (id) result.provider = id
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
  selected = provider
  delete prefs.provider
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
