import { once } from 'node:events'
import { scanMathFields } from '../../../tools/math/catalog.ts'

// The peer is a separate native process. Never put catalog prose in a log
// or include it in a test artifact.
if (process.stdout.isTTY) throw Error('Pipe this test to the Swift reader')
let fields = 0
const { total } = await scanMathFields(async (text, spans) => {
  fields++
  const line = JSON.stringify({
    text,
    spans: spans.map(({ index, end, latex, display }) => ({
      index, end, latex, display, literal: text.slice(index, end),
    })),
  })
  if (!process.stdout.write(line + '\n')) await once(process.stdout, 'drain')
})
process.stdout.write(JSON.stringify({ fields, total }) + '\n')
