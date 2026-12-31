import { readFileSync } from 'node:fs'
import { gunzipSync } from 'node:zlib'
import { strictEqual } from 'node:assert'
import { isDeepStrictEqual } from 'node:util'
import type { WireQuery } from '../../contracts/catalog.ts'

type Case = { input: Partial<WireQuery>; total: number; ids: string[]; error?: string }
const pin = JSON.parse(readFileSync('dist/catalog.json', 'utf8'))
export const full = pin.snapshot === JSON.parse(readFileSync('../paperdata/pin.json', 'utf8')).snapshot
export const production = full
  ? JSON.parse(gunzipSync(readFileSync('tests/production.json.gz')).toString())
  : undefined
if (full) strictEqual(production.snapshot, pin.snapshot, 'Regenerate cases from the matching SDK wheel')

export function expectedPage(input: Partial<WireQuery>): Case {
  const match = production?.cases.find((item: Case) => isDeepStrictEqual(item.input, input))
  if (!match || match.error) throw Error('Missing SDK result for ' + JSON.stringify(input))
  return match
}
