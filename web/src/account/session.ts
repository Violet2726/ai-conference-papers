import { ref, shallowRef } from 'vue'
import { isObject } from '../../../contracts/catalog.ts'

export type Account = {
  id: string
  email: string
  name: string
  preferences?: Record<string, unknown>
  preference_revision?: number
}
export const accountsEnabled =
  import.meta.env?.VITE_ACCOUNTS === '1' &&
  (location.protocol === 'https:' ||
    location.hostname === '127.0.0.1' ||
    location.hostname === 'localhost')
const pointer = 'papers.account-id'
function cachedOwner() {
  if (!accountsEnabled) return
  try {
    const id = localStorage.getItem(pointer)
    if (id && /^[\da-f]{8}-[\da-f]{4}-4[\da-f]{3}-[89ab][\da-f]{3}-[\da-f]{12}$/.test(id)) return id
  } catch {
    /* Storage is optional for the public catalog. */
  }
}
// A document has one fixed cache namespace throughout its lifetime. Neither a
// delayed edit nor a response from another tab can write to a new account.
export const owner = cachedOwner()
export const currentWorkspace = () => owner === cachedOwner()
export const account = shallowRef<Account>()
export const expired = ref(false)
export async function accountCall<T>(
  path: string,
  body?: unknown,
  method = body === undefined ? 'GET' : 'POST',
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch('/api/account?path=' + path, {
    method,
    credentials: 'same-origin',
    redirect: 'error',
    cache: 'no-store',
    headers: {
      'X-ACP-Client': '1',
      ...(owner ? { 'X-ACP-Account': owner } : {}),
      ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
    },
    ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
    signal: signal ?? AbortSignal.timeout(30000),
  })
  if (response.status === 204) return undefined as T
  if (response.ok && path === 'export') return (await response.blob()) as T
  const data: unknown = await response.json()
  if (!response.ok) {
    const code = isObject(data) && typeof data.code === 'string' ? data.code : 'ACCOUNT_UNAVAILABLE'
    if (code === 'CLOUD_SIGN_IN' || code === 'ACCOUNT_CHANGED') expired.value = true
    throw new Error(code)
  }
  return data as T
}
// Cross-tab messages contain no profile, task, document or credential data.
let channel: BroadcastChannel | undefined
if (owner)
  try {
    channel = new BroadcastChannel('papers.workspace.' + owner)
  } catch {
    /* refetch on focus */
  }
export function invalidate() {
  try {
    channel?.postMessage('changed')
  } catch {
    /* refetch on focus */
  }
}
export function onInvalidated(refresh: () => void) {
  channel?.addEventListener('message', refresh)
}
export function setAccount(user: Account) {
  if (user.id !== owner || expired.value) return
  if ((user.preference_revision ?? 0) < (account.value?.preference_revision ?? 0)) return
  account.value = user
}

export async function restoreAccount() {
  if (!owner) return
  const user = await accountCall<Account>('session')
  if (owner !== user.id) {
    expired.value = true
    throw new Error('ACCOUNT_CHANGED')
  }
  expired.value = false
  setAccount(user)
}
export function switchOwner(id?: string, backTo = '', paperId?: string) {
  if (id) localStorage.setItem(pointer, id)
  else if (currentWorkspace()) localStorage.removeItem(pointer)
  try {
    if (backTo) sessionStorage.setItem('papers.after-login', JSON.stringify({ backTo, paperId }))
  } catch {
    // A reload still has to leave this namespace if tab storage is disabled.
  }
  location.reload()
}
if (accountsEnabled) {
  function checkWorkspace() {
    if (!currentWorkspace()) location.reload()
  }
  window.addEventListener('storage', (e) => {
    if (e.key === pointer || e.key === null) checkWorkspace()
  })
  // A frozen document may have missed the sign-out or account switch.
  window.addEventListener('pageshow', checkWorkspace)
}
