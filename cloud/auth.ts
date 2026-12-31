import DescopeClient from '@descope/node-sdk'
import { database, retryDatabase } from './db.ts'
import { Problem, requireThat } from './http.ts'

export type Account = {
  id: string
  email: string
  name: string
  preferences: Record<string, unknown>
  preference_revision: number
}
const session = '__Host-acp-session'
const refresh = '__Host-acp-refresh'
let sdk: ReturnType<typeof DescopeClient> | undefined
function descope() {
  const projectId = process.env.DESCOPE_PROJECT_ID || process.env.NEXT_PUBLIC_DESCOPE_PROJECT_ID
  requireThat(projectId, 'AUTH_UNAVAILABLE', 503)
  return (sdk ??= DescopeClient({ projectId }))
}
function emailAddress(input: unknown) {
  requireThat(
    typeof input === 'string' && input.length <= 254 && /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(input),
    'INVALID_EMAIL',
  )
  return input.trim().toLowerCase()
}

function read(request: Request, name: string) {
  return request.headers
    .get('cookie')
    ?.split(/;\s*/)
    .find((s) => s.startsWith(name + '='))
    ?.slice(name.length + 1)
}
function cookie(name: string, value: string, maxAge: number) {
  return name + '=' + value + '; HttpOnly; Secure; Path=/; SameSite=Lax; Max-Age=' + maxAge
}
function issue(cookies: string[], jwt: string, expires: number | undefined, refreshJwt?: string) {
  cookies.push(cookie(session, jwt, Math.max(1, (expires ?? 0) - Math.floor(Date.now() / 1000))))
  if (refreshJwt) cookies.push(cookie(refresh, refreshJwt, 30 * 86400))
}

export async function sendCode(input: unknown) {
  const email = emailAddress(input)
  const result = await descope().otp.signUpOrIn.email(email)
  if (result.response?.status === 429) throw new Problem(429, 'OTP_RATE_LIMIT')
  requireThat(result.ok, 'OTP_UNAVAILABLE', 503)
}

async function verifyEmail(input: unknown, code: unknown) {
  const email = emailAddress(input)
  requireThat(typeof code === 'string' && /^\d{6}$/.test(code), 'INVALID_CODE', 401)
  const result = await descope().otp.verify.email(email, code)
  if (result.response?.status === 429) throw new Problem(429, 'OTP_RATE_LIMIT')
  const data = result.data
  requireThat(result.ok && data?.sessionJwt && data.refreshJwt, 'INVALID_CODE', 401)
  const identity = await descope().validateSession(data.sessionJwt)
  const user = data.user
  requireThat(
    user?.verifiedEmail && user.userId === identity.token.sub && user.email?.toLowerCase() === email,
    'UNVERIFIED_EMAIL',
    401,
  )
  return {
    email,
    userId: user.userId,
    sessionJwt: data.sessionJwt,
    refreshJwt: data.refreshJwt,
    expires: identity.token.exp,
  }
}
export async function verify(input: unknown, code: unknown, cookies: string[]): Promise<Account> {
  const { email, userId, sessionJwt, refreshJwt, expires } = await verifyEmail(input, code)
  const [account] = await database()<Account[]>`
    insert into accounts(subject,email) values (${userId},${email})
    on conflict(subject) do update set email=excluded.email returning id,email,name,preferences,preference_revision`
  issue(cookies, sessionJwt, expires, refreshJwt)
  return account!
}

// All application ownership is derived from the signed subject. An old tab
// must not write a note or send a key using another tab's new login.
export async function authenticate(request: Request, cookies: string[], opening = false) {
  const jwt = read(request, session),
    refreshJwt = read(request, refresh)
  requireThat(jwt || refreshJwt, 'CLOUD_SIGN_IN', 401)
  const client = descope()
  const info = await client.validateAndRefreshSession(jwt, refreshJwt).catch(() => {
    throw new Problem(401, 'CLOUD_SIGN_IN')
  })
  requireThat(info.token.sub, 'CLOUD_SIGN_IN', 401)
  const issued = typeof info.token.iat === 'number' ? info.token.iat : 0
  const [account] = await retryDatabase(
    'account',
    async () =>
      database()<
        Account[]
      >`select id,email,name,preferences,preference_revision from accounts where subject=${info.token.sub!} and (revoked_at is null or revoked_at < to_timestamp(${issued}))`,
  )
  requireThat(account, 'CLOUD_SIGN_IN', 401)
  requireThat(opening || request.headers.get('x-acp-account') === account.id, 'ACCOUNT_CHANGED', 401)
  if (info.jwt !== jwt || info.refreshJwt) issue(cookies, info.jwt, info.token.exp, info.refreshJwt)
  return account
}
async function revoke(token: string | undefined, cookies: string[]) {
  requireThat(token, 'CLOUD_SIGN_IN', 401)
  const result = await descope().logoutAll(token)
  requireThat(result.ok, 'LOGOUT_FAILED', 503)
  cookies.splice(0, cookies.length, cookie(session, '', 0), cookie(refresh, '', 0))
}
export async function logoutEverywhere(owner: string, request: Request, cookies: string[]) {
  await revoke(read(request, refresh), cookies)
  // Also reject previously issued access tokens before their expiry.
  await database()`update accounts set revoked_at=clock_timestamp() where id=${owner}`
}
export async function confirmErasure(account: Account, code: unknown, cookies: string[]) {
  const { userId, refreshJwt } = await verifyEmail(account.email, code)
  const [ok] = await database()`select 1 from accounts where id=${account.id} and subject=${userId}`
  requireThat(ok, 'ACCOUNT_CHANGED', 401)
  return () => revoke(refreshJwt, cookies)
}
export async function logout(request: Request, cookies: string[]) {
  const token = read(request, refresh)
  if (token)
    await descope()
      .logout(token)
      .catch(() => {})
  cookies.splice(0, cookies.length, cookie(session, '', 0), cookie(refresh, '', 0))
}
export async function retention(owner: string, data: Record<string, unknown>) {
  const { revision, retain, base } = data
  requireThat(
    typeof revision === 'number' &&
      Number.isSafeInteger(revision) &&
      typeof retain === 'boolean' &&
      typeof base === 'boolean',
  )
  const [updated] = await database()<Account[]>`update accounts set
    preferences=preferences||jsonb_build_object('retain',${retain}::boolean),preference_revision=preference_revision+1
    where id=${owner} and (preference_revision=${revision} or
       coalesce((preferences->>'retain')::boolean,false)=${base})
    returning id,email,name,preferences,preference_revision`
  requireThat(updated, 'PREFERENCES_CHANGED', 409)
  return updated
}

export async function rename(owner: string, name: unknown) {
  requireThat(typeof name === 'string' && name.length <= 80 && !/[\x00-\x1f\x7f]/.test(name))
  const [user] = await database()<
    Account[]
  >`update accounts set name=${name.trim()} where id=${owner} returning id,email,name,preferences,preference_revision`
  return user!
}
