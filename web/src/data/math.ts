import { localCore } from './local.ts'

type Bounds = { start_utf16: number; end_utf16: number }
type Range = Bounds & { display: boolean; latex: string }
type Group = Bounds & { pieces: (Bounds & { styles: string[] })[] }
export type Formula = { index: number; end: number; display: boolean; body: string; latex: string }

function reader(text: string) {
  if (text.length > 100000 || !/[$\\]/.test(text)) return
  // A JS slice can end between a surrogate pair. Never replace its bytes
  // or attempt to deserialize an invalid Unicode scalar in the renderer.
  if (/[\ud800-\udfff]/u.test(text)) return
  return localCore()
}

function* formulas(text: string, spans: Range[]): Generator<Formula> {
  for (const { start_utf16: index, end_utf16: end, display, latex } of spans) {
    const delimiter = !display && text[index] === '$' ? 1 : 2
    yield { index, end, display, body: text.slice(index + delimiter, end - delimiter), latex }
  }
}

export function* mathSpans(text: string): Generator<Formula> {
  if (!/\$|\\[[(]/.test(text)) return
  const spans = reader(text)?.scalar<Range[]>({ op: 'math_spans', text })
  if (spans) yield* formulas(text, spans)
}

export function readingSpans(text: string) {
  const spans = reader(text)?.scalar<{ formulas: Range[]; prose: Group[] }>({
    op: 'reading_spans',
    text,
  })
  return {
    formulas: [...formulas(text, spans?.formulas ?? [])],
    prose: (spans?.prose ?? []).map(({ start_utf16: index, end_utf16: end, pieces }) => ({
      index,
      end,
      pieces: pieces.map(({ start_utf16: index, end_utf16: end, styles }) => ({
        index,
        end,
        style: styles.join(' '),
      })),
    })),
  }
}
