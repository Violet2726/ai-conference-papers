// Use the same verified fields for the typesetting study and selection tests.
// Process one published block at a time. Only aggregate counts enter reports.
import { readFileSync } from 'node:fs'
import { gunzipSync } from 'node:zlib'
import { collect } from '../../paperdata/publish.ts'
import { type Formula, mathSpans, prepareMath } from '../../web/src/data/math.ts'

export async function scanMathFields(visit: (text: string, spans: Formula[]) => void | Promise<void>) {
  const corpus = await collect()
  await prepareMath()
  let records = 0,
    papers = 0,
    total = 0,
    maxPerField = 0
  for (const entries of corpus.packs.values()) {
    for (const entry of entries) {
      if (entry.role !== 'details') continue
      const file = corpus.files.get(entry.path)!
      const data = gunzipSync(readFileSync(file.source), { maxOutputLength: entry.max_decoded_bytes })
      for (const paper of JSON.parse(data.toString('utf8'))) {
        records++
        const before = total
        for (const text of [paper.title, paper.abstract ?? '']) {
          const spans = [...mathSpans(text)]
          // Include rejected candidates so the two readers also have to
          // agree about text that should remain literal.
          if (spans.length || /[$\\]/.test(text)) await visit(text, spans)
          total += spans.length
          maxPerField = Math.max(maxPerField, spans.length)
        }
        if (total > before) papers++
      }
    }
  }
  if (records !== corpus.manifest.records || !total) throw Error('Incomplete catalog')
  return { ...corpus.id, records, papers, total, maxPerField }
}
