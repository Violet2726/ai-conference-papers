import postgres from 'postgres'
import { attachDatabasePool } from '@vercel/functions'
import { databaseFault, report, requireThat } from './http.ts'

let pool: postgres.Sql | undefined
export function database() {
  if (pool) return pool
  const url = process.env.DATABASE_URL
  requireThat(url, 'DATABASE_UNAVAILABLE', 503)
  const config = new URL(url)
  const name = process.env.ACP_DATABASE_NAME
  if (name) {
    requireThat(/^[a-z][a-z0-9_]*$/.test(name), 'DATABASE_UNAVAILABLE', 503)
    config.pathname = '/' + name
  }
  const local = ['localhost', '127.0.0.1', '[::1]'].includes(config.hostname)
  // Use Neon's pooled endpoint, with TLS verification and no named prepared statements.
  config.searchParams.delete('sslmode')
  config.searchParams.delete('channel_binding')
  pool = postgres(config.href, {
    ssl: local ? false : 'verify-full',
    prepare: false,
    max: 3,
    idle_timeout: 5,
    connect_timeout: 12,
    onnotice: () => {},
  })
  if (process.env.VERCEL) attachDatabasePool(pool)
  return pool
}

// Only for reads or transactions guarded by a durable idempotency key.
// A dropped COMMIT acknowledgment is indistinguishable from a lost connection.
export async function retryDatabase<T>(stage: string, fn: () => Promise<T>) {
  try {
    return await fn()
  } catch (e) {
    const code = databaseFault(e)
    if (!code) throw e
    report('database.retry', { stage, code }, 'warn')
    return await fn()
  }
}
export type Tx = postgres.TransactionSql
export async function lockAccount(sql: Tx, owner: string) {
  const [account] = await sql`select revision from accounts where id=${owner} for update`
  requireThat(account, 'CLOUD_SIGN_IN', 401)
  return Number(account.revision)
}
