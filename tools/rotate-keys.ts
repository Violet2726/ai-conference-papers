import { database } from '../server/db.ts'
import { activeVersion, context, decrypt, encrypt } from '../server/vault.ts'

const sql = database(),
  version = activeVersion()
try {
  let rotated = 0
  for (const [table, column] of [
    ['models', 'secret'],
    ['jobs', 'one_time_key'],
  ] as const) {
    for (;;) {
      const count = await sql.begin(async (tx) => {
        const rows = await tx`select owner,id,profile->>'base_url' as base,
          ${table === 'models' ? tx`version` : tx`null`} as revision, ${tx(column)} as envelope
          from ${tx(table)} where ${tx(column)}->>'version'<>${version}
          limit 50 for update`
        for (const row of rows) {
          const aad = context(row.owner, row.id, row.base, row.revision)
          const next = encrypt(decrypt(row.envelope, aad), aad)
          await tx`update ${tx(table)} set ${tx(column)}=${tx.json(next)} where owner=${row.owner} and id=${row.id}`
        }
        return rows.length
      })
      rotated += count
      if (!count) break
    }
  }
  console.log('Re-encrypted %d credentials with version %s.', rotated, version)
} finally {
  await sql.end()
}
