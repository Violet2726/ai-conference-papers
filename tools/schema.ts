import { database } from '../server/db.ts'
const sql = database()
try {
  await sql.file('db/schema.sql').simple()
  console.log('Account schema ready.')
} finally {
  await sql.end()
}
