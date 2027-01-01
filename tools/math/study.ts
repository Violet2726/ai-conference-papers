// Measure the same, independently verified corpus on the Web and both Apple
// engines. Published prose never enters the report or the sample images.
import { spawnSync } from 'node:child_process'
import { mkdirSync, writeFileSync, openSync, closeSync, unlinkSync } from 'node:fs'
import { join } from 'node:path'
import katex from 'katex'
import { scanMathFields } from './catalog.ts'

const output = process.argv[2]!
mkdirSync(output, { recursive: true })
const formulas = new Map<string, { latex: string; display: boolean; count: number }>()
const paragraphs: string[] = []
const catalog = await scanMathFields((_, spans, reading) => {
  if (reading.formulas.length)
    paragraphs.push(JSON.stringify(reading.formulas.map(({ latex, display }) => ({ latex, display }))))
  for (const { latex, display } of spans) {
    const key = JSON.stringify([latex, display])
    const row = formulas.get(key) ?? { latex, display, count: 0 }
    row.count++
    formulas.set(key, row)
  }
})
let accepted = 0
const values = [...formulas.values()]
for (const { latex, display, count } of values) {
  try {
    katex.renderToString(latex, {
      displayMode: display,
      trust: false,
      maxExpand: 200,
      maxSize: 12,
      throwOnError: true,
      strict: 'error',
    })
    accepted += count
  } catch {
    /* Literal source retained by the web client. */
  }
}
const examples = [
  'x_i^{(t+1)}',
  String.raw`\frac{\alpha+\beta}{\sqrt{n}}`,
  String.raw`\widetilde{\mathcal O}(d\log(1/\epsilon))`,
  String.raw`\sum_{i=1}^{n} w_i\,\mathbf{x}_i`,
  String.raw`\mathbb{E}_{x\sim p}[\ell(x)]`,
  String.raw`\textbf{Multi-View}_{\text{small}}`,
  String.raw`\begin{pmatrix}a&b\\c&d\end{pmatrix}`,
  String.raw`\lVert A\rVert_2\leq 1`,
  String.raw`90\%\ \pm\ 0.5\%`,
  String.raw`\textit{résumé}\times 10^{-3}`,
  '∑ αᵢ',
  String.raw`\frac{missing}`,
  String.raw`\unknown{word}`,
  '20% hidden',
  'x'.repeat(100),
  'x_{',
  'x'.repeat(220),
  String.raw`_{k+1}`,
  String.raw`\sqrt[3]{u+v}`,
  String.raw`\hat{f}_{\ell}`,
]
const cases = [...examples.map((latex) => ({ latex, display: false, count: 0 })), ...values]
const readers = [
  { engine: 'Reader', points: 17, width: 340 },
  { engine: 'ReaderLarge', points: 33, width: 340 },
  { engine: 'FormulaDetail', points: 29, width: 2048 },
]
function benchmark(folder: string, reader?: (typeof readers)[number]) {
  const engine = reader?.engine ?? folder.split('/').at(-1)!
  const binary = join(folder, 'Probe/.build/release/Probe')
  const target = join(output, engine)
  mkdirSync(target, { recursive: true })
  const status: Record<string, number> = {}
  const times: number[] = []
  const controls: string[] = []
  const clippedIndices: number[] = []
  let i = 0,
    tooWide = 0,
    terminations = 0
  function record(state: string, time: number, width: number) {
    const { count } = cases[i++]!
    if (!count) {
      controls.push(state)
      return
    }
    status[state] = (status[state] ?? 0) + count
    if (state.endsWith('Clip') && clippedIndices.length < 20)
      clippedIndices.push(i - examples.length - 1)
    if (state === 'ink') {
      times.push(time)
      if (width > (reader?.width ?? 340)) tooWide += count
    }
  }
  // Observe a terminated process once per affected input. Never count it
  // as a parse rejection, and do not run that expression a second time.
  while (i < cases.length) {
    const input = openSync(stream, 'r')
    const args = [target, String(i), String(examples.length)]
    if (reader) args.push('--reader', String(reader.points), String(reader.width))
    const run = spawnSync(binary, args, {
      stdio: [input, 'pipe', 'pipe'],
      encoding: 'utf8',
      timeout: 180000,
      maxBuffer: 16 * 1024 * 1024,
    })
    closeSync(input)
    if (run.error) throw run.error
    let active = -1
    for (const line of run.stdout.split('\n')) {
      if (line.startsWith('BEGIN\t')) active = Number(line.split('\t')[1])
      if (!line.startsWith('RESULT\t')) continue
      const [, index, state, us, width] = line.split('\t')
      if (
        Number(index) !== i ||
        active !== i ||
        !state ||
        !Number.isFinite(Number(us)) ||
        !Number.isFinite(Number(width))
      )
        throw Error('Incomplete result')
      record(state, Number(us), Number(width))
    }
    if (run.status === 0 && i === cases.length) break
    if (i === cases.length || active !== i || run.status === 0 || ++terminations > 8)
      throw Error(engine + ' could not finish the study')
    record('terminated', 0, 0)
  }
  if (controls[0] !== 'ink' || !times.length) throw Error(engine + ' did not render the basic control')
  times.sort((a, b) => a - b)
  return {
    engine,
    points: reader?.points ?? 17,
    available: reader?.width,
    scale: reader ? 3 : 2,
    status,
    clippedIndices,
    tooWide,
    terminations,
    controls,
    uniqueInkMicroseconds: {
      median: times[Math.floor(times.length / 2)],
      p95: times[Math.floor(times.length * 0.95)],
    },
  }
}
const stream = join(output, 'cases.jsonl')
writeFileSync(stream, cases.map((row) => JSON.stringify(row)).join('\n') + '\n', { flag: 'wx' })
let engines
const inline = []
try {
  const folders = process.argv.slice(3)
  engines = folders.map((folder) => benchmark(folder))
  if (folders.length) {
    const binary = join(folders[0]!, 'Probe/.build/release/Probe')
    for (const profile of readers) {
      engines.push(benchmark(folders[0]!, profile))
      if (profile.width !== 340) continue
      const run = spawnSync(binary, ['--paragraphs', String(profile.points)], {
        input: paragraphs.join('\n') + '\n',
        encoding: 'utf8',
        timeout: 240000,
        maxBuffer: 16 * 1024 * 1024,
      })
      if (run.error) throw run.error
      const reports = run.stdout.split('\n').filter((line) => line.startsWith('PARAGRAPHS\t'))
      if (run.status !== 0 || reports.length !== 1)
        throw Error(profile.engine + ' paragraph comparison failed')
      const result = JSON.parse(reports[0]!.split('\t')[1]!)
      if (
        result.points !== profile.points ||
        result.fields !== paragraphs.length ||
        result.formulas !== catalog.readerFormulas ||
        !result.compared
      )
        throw Error('Incomplete reader comparison')
      inline.push(result)
    }
  }
} finally {
  unlinkSync(stream)
}
const report = {
  ...catalog,
  unique: values.length,
  katexParsed: accepted,
  examples,
  engines,
  inline,
}
writeFileSync(join(output, 'coverage.json'), JSON.stringify(report, null, 2))
console.log(JSON.stringify(report))

for (const reader of engines.filter((entry) => entry.available !== undefined)) {
  if (
    reader.terminations ||
    reader.tooWide ||
    Object.keys(reader.status).some((s) => !['ink', 'literal'].includes(s)) ||
    [0, 1, 8, 17, 18, 19].some((i) => reader.controls[i] !== 'ink') ||
    [5, 11, 12, 13, 15, 16].some((i) => reader.controls[i] !== 'literal') ||
    (reader.available === 340 && reader.controls[14] !== 'literal') ||
    (reader.available === 2048 && reader.controls[14] !== 'ink')
  )
    throw Error(reader.engine + ' rendering or literal fallback failed')
}
