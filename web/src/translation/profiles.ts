import { computed, shallowRef } from 'vue'
import { isObject } from '../../../contracts/catalog.ts'
import type { Provider, Order, Range } from '../../../contracts/translation.ts'
import type { CloudModel } from '../../../contracts/model.ts'
import { accountsEnabled, accountCall, account, invalidate } from '../account/session.ts'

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
let selected: string | undefined
export function resetProfiles() {
  profiles.value = []
  temporary.value = undefined
  selected = undefined
}
export function loadProfiles(items: Profile[]) {
  if (JSON.stringify(items) === JSON.stringify(profiles.value)) return
  const previous = profiles.value.find((p) => p.is_default)?.id
  if (previous !== items.find((p) => p.is_default)?.id || !items.some((p) => p.id === selected))
    selected = undefined
  if (temporary.value && !items.some((p) => credential(p))) temporary.value = undefined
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
  version: number,
) {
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
  invalidate()
}
export async function changeProfile(p: Profile, action: 'delete' | 'clear' | 'default') {
  const next = await accountCall<Profile[]>('models', { action, id: p.id, version: p.version })
  if (action !== 'default') consumeKey(p)
  else selected = undefined
  loadProfiles(next)
  invalidate()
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

export type Preferences = {
  provider?: string
  retain?: boolean
  pages?: Range
  bilingual?: boolean
  mono?: boolean
}
// One set of choices per account. Never persist consent, keys, filenames,
// service limits or paper identifiers in preferences.
export function defaults(): Preferences {
  const p = account.value?.preferences ?? {}
  const result: Preferences = { retain: p.retain === true }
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
}
export function prefer(provider: string, order?: Order) {
  if (!account.value) return
  selected = provider
  if (order?.kind === 'pdf' && order.pages) {
    account.value = {
      ...account.value,
      preferences: {
        ...account.value.preferences,
        pages: order.pages,
        bilingual: order.outputs.includes('bilingual'),
        mono: order.outputs.includes('monolingual'),
      },
    }
  }
}
