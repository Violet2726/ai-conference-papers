// Use the same verified fields for the typesetting study and selection tests.
// Process one published block at a time. Only aggregate counts enter reports.
import { readFileSync } from 'node:fs'
import { gunzipSync } from 'node:zlib'
import { collect, hash } from '../../paperdata/publish.ts'
import { prepareLocal } from '../../web/src/data/local.ts'
import { type Formula, mathSpans, readingSpans } from '../../web/src/data/math.ts'

export async function scanMathFields(
  visit: (
    text: string,
    spans: Formula[],
    reading: ReturnType<typeof readingSpans>,
  ) => void | Promise<void>,
) {
  const corpus = await collect()
  await prepareLocal()
  let records = 0,
    papers = 0,
    total = 0,
    readerFormulas = 0,
    styledGroups = 0,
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
          if (spans.length || /[$\\]/.test(text)) {
            const reading = readingSpans(text)
            // Measure renderers on the entire raw sample. Separately prove
            // every candidate is accounted for in the actual reader layout.
            const groups = [...reading.formulas, ...reading.prose].sort((a, b) => a.index - b.index)
            if (
              groups.some((g, i) => i && groups[i - 1]!.end > g.index) ||
              spans.some((s) => !groups.some((g) => s.index === g.index && s.end === g.end))
            )
              throw Error('Reading ranges lost or overlapped a catalog candidate')
            readerFormulas += reading.formulas.length
            styledGroups += reading.prose.length
            await visit(text, spans, reading)
          }
          total += spans.length
          maxPerField = Math.max(maxPerField, spans.length)
        }
        if (total > before) papers++
      }
    }
  }
  if (records !== corpus.manifest.records || !total) throw Error('Incomplete catalog')
  return { ...corpus.id, records, papers, total, readerFormulas, styledGroups, maxPerField }
}

// Offline input to the translation check. Preserve the reader's raw UTF-16
// offsets, including repeated expressions and styled text, without exporting
// paper text or transforming it to the typesetter's presentation spelling.
if (import.meta.main) {
  const fields: Record<string, [number, number][]> = {}
  const { snapshot, total } = await scanMathFields((text, spans) => {
    fields[hash(Buffer.from(text))] = spans.map(({ index, end }) => [index, end])
  })
  process.stdout.write(JSON.stringify({ snapshot, total, fields }))
}
