import katex from 'katex'
import 'katex/dist/katex.min.css'
import { latex } from './snippet.ts'
export function typeset(el: HTMLElement) {
  for (const child of [...el.childNodes]) {
    if (child instanceof HTMLElement && child.tagName === 'MARK') typeset(child)
    if (child.nodeType !== Node.TEXT_NODE) continue
    const value = child.textContent ?? ''
    if (!value || value.length > 100000) continue
    const out = document.createDocumentFragment()
    let head = 0,
      remaining = 48
    for (const m of value.matchAll(latex)) {
      if (!remaining--) break
      try {
        const math = document.createElement('span')
        katex.render((m[1] ?? m[2] ?? m[3] ?? m[4])!, math, {
          displayMode: Boolean(m[1] || m[2]),
          trust: false,
          maxExpand: 200,
          maxSize: 12,
          throwOnError: true,
          strict: 'error',
        })
        math.className = 'tex'
        math.title = m[0]
        out.append(value.slice(head, m.index), math)
        head = m.index + m[0].length
      } catch {
        /* preserve source */
      }
    }
    if (head) {
      out.append(value.slice(head))
      child.replaceWith(out)
    }
  }
}
