import type { PDFDocumentProxy } from 'pdfjs-dist'
import { Core } from '../../../paperdata/reader/core.ts'

type Page = { text: string; breaks: Uint32Array }
type Snippet = { before: string; hit: string; after: string }
type Span = { start_utf16: number; end_utf16: number; snippet: Snippet }
export type Hit = { page: number; from: number; to: number; snippet: Snippet }
const encode = new TextEncoder()

// TextLayer exposes concatenated original runs. A synthetic line ending
// informs the matcher, but occupies no UTF-16 position in those runs.
function matches(core: Core, page: number, source: Page, text: string, limit: number) {
  const spans = core.scalar<Span[]>(
    { op: 'find_text', text, limit, previews: true },
    encode.encode(source.text),
  )
  let i = 0
  function position(offset: number) {
    while (i < source.breaks.length && source.breaks[i]! < offset) i++
    return offset - i
  }
  return spans.map((span) => ({
    page,
    from: position(span.start_utf16),
    to: position(span.end_utf16),
    snippet: span.snippet,
  }))
}

// Lifetime is exactly one open find bar. Cache only text and line offsets,
// never bitmaps, page objects or the user's queries.
export function pdfSearch(doc: PDFDocumentProxy, displayed: () => number) {
  const cache = new Map<number, Page>()
  let core: Core | undefined
  let remaining = 4 << 20
  async function read(page: number, signal: AbortSignal) {
    const stored = cache.get(page)
    if (stored) return stored
    const sheet = await doc.getPage(page)
    try {
      signal.throwIfAborted()
      const content = await sheet.getTextContent({ disableNormalization: true })
      signal.throwIfAborted()
      const breaks: number[] = []
      let text = ''
      for (const item of content.items) {
        if (!('str' in item)) continue
        text += item.str
        if (item.hasEOL) {
          breaks.push(text.length)
          text += '\n'
        }
      }
      const data = { text, breaks: new Uint32Array(breaks) }
      const bytes = 2 * text.length + data.breaks.byteLength
      if (bytes && bytes <= remaining) {
        cache.set(page, data)
        remaining -= bytes
      }
      return data
    } finally {
      if (page !== displayed()) sheet.cleanup()
    }
  }

  return async function* scan(query: string, signal: AbortSignal) {
    signal.throwIfAborted()
    if (!query.trim()) return
    const first = displayed()
    core ??= await Core.open()
    let since = performance.now()
    let room = 10000
    for (let i = 0; i < doc.numPages; i++) {
      signal.throwIfAborted()
      const page = ((first - 1 + i) % doc.numPages) + 1
      const data = await read(page, signal)
      signal.throwIfAborted()
      const hits = matches(core, page, data, query, room + 1)
      if (hits.length > room) {
        yield { hits: hits.slice(0, room), truncated: true }
        return
      }
      if (hits.length) {
        room -= hits.length
        yield { hits, truncated: false }
      }
      // Even a fully cached long document must yield to typing and close.
      if (performance.now() - since > 12) {
        await new Promise<void>((done) => setTimeout(done, 0))
        since = performance.now()
      }
    }
  }
}
