import katex from 'katex'
import 'katex/dist/katex.min.css'
import { mathSpans } from './snippet.ts'
function render(el: HTMLElement) {
  for (const child of [...el.childNodes]) {
    if (child instanceof HTMLElement && child.tagName === 'MARK') render(child)
    if (child.nodeType !== Node.TEXT_NODE) continue
    const value = child.textContent ?? ''
    if (!value || value.length > 100000) continue
    const out = document.createDocumentFragment()
    let head = 0,
      remaining = 48
    for (const m of mathSpans(value)) {
      if (!remaining--) break
      try {
        const math = document.createElement('span')
        katex.render(m.body, math, {
          displayMode: m.display,
          trust: false,
          maxExpand: 200,
          maxSize: 12,
          throwOnError: true,
          strict: 'error',
        })
        math.className = 'tex'
        math.title = value.slice(m.index, m.end)
        out.append(value.slice(head, m.index), math)
        head = m.end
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

export function typeset(el: HTMLElement) {
  render(el)
  // KaTeX uses offset boxes for scripts and accents. Their scrollWidth
  // includes invisible spacers. Compare the actual typeset width instead.
  const observer = new ResizeObserver((entries) => {
    for (const { target } of entries) {
      const frame = target.closest<HTMLElement>('.tex')!
      const content = frame.firstElementChild as HTMLElement
      const wide = content.offsetWidth > frame.clientWidth
      if (wide === frame.classList.contains('wide')) continue
      frame.classList.toggle('wide', wide)
      if (wide && !frame.closest('a, button')) frame.tabIndex = 0
      else frame.removeAttribute('tabindex')
    }
  })
  for (const frame of el.querySelectorAll('.tex')) {
    observer.observe(frame)
    observer.observe(frame.firstElementChild!)
  }
  return () => observer.disconnect()
}
