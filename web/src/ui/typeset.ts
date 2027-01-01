import { mathSpans } from '../data/math.ts'

type Pending = { frame: HTMLElement; body: string; display: boolean }

// A short numeric script embedded in a word is typography. Keep it in the
// surrounding face even while math fonts are offline. Standalone equations,
// operations, macros and structured scripts retain the full math renderer.
function label(value: string, body: string, start: number, end: number) {
  if (!/[a-z]/i.test(value.charAt(start - 1) + value.charAt(end))) return
  const plain = body.startsWith('{') && body.endsWith('}') ? body.slice(1, -1) : body
  const match = /^([a-z]*)([\^_])(?:\{(\d+)\}|(\d))$/i.exec(plain)
  if (!match || (!match[1] && !/[a-z]/i.test(value.charAt(start - 1)))) return
  const slot = document.createElement(match[2] === '^' ? 'sup' : 'sub')
  slot.textContent = (match[3] ?? match[4])!
  const span = document.createElement('span')
  span.className = 'tex index'
  span.append(match[1]!, slot)
  return span
}

function prepare(el: HTMLElement, pending: Pending[]) {
  for (const child of [...el.childNodes]) {
    if (child instanceof HTMLElement && child.tagName === 'MARK') prepare(child, pending)
    if (child.nodeType !== Node.TEXT_NODE) continue
    const value = child.textContent ?? ''
    if (!value || value.length > 100000) continue
    const out = document.createDocumentFragment()
    let head = 0,
      remaining = 48
    for (const m of mathSpans(value)) {
      if (!remaining--) break
      const native = !m.display && label(value, m.body, m.index, m.end)
      const frame = native || document.createElement('span')
      frame.title = value.slice(m.index, m.end)
      if (!native) {
        frame.textContent = frame.title
        pending.push({ frame, body: m.latex, display: m.display })
      }
      out.append(value.slice(head, m.index), frame)
      head = m.end
    }
    if (head) {
      out.append(value.slice(head))
      child.replaceWith(out)
    }
  }
}

// Overlay scrollbars disappear at rest. Reserve a narrow strip outside
// the glyphs to show how much of the expression is currently visible.
function position(frame: HTMLElement) {
  const range = frame.scrollWidth - frame.clientWidth
  const progress = range > 0 ? Math.min(1, Math.abs(frame.scrollLeft) / range) : 0
  frame.style.setProperty('--math-position', progress * 100 + '%')
}

export function typeset(el: HTMLElement) {
  let pending: Pending[] = []
  prepare(el, pending)
  if (!pending.length) return
  const life = new AbortController()
  const printing = window.matchMedia('print')
  el.addEventListener(
    'scroll',
    ({ target }) => {
      if (target instanceof HTMLElement && target.classList.contains('math-track')) position(target)
    },
    { capture: true, passive: true, signal: life.signal },
  )
  // KaTeX uses offset boxes for scripts and accents. Their scrollWidth
  // includes invisible spacers. Compare the actual typeset width instead.
  const observer = new ResizeObserver((entries) => {
    for (const { target } of entries) {
      const frame = target.closest<HTMLElement>('.tex')!
      const content = frame.firstElementChild as HTMLElement
      // Print preview can use a completely different page width. Measure
      // the expression in body ems, independently of the chosen text size.
      if (target === content && !printing.matches && frame.closest('.reader')) {
        const em = parseFloat(getComputedStyle(frame).fontSize)
        if (em && content.offsetWidth)
          frame.style.setProperty('--math-ems', String(Math.ceil(content.offsetWidth / em)))
      }
      const wide = frame.clientWidth > 0 && content.offsetWidth > frame.clientWidth
      if (!wide && !frame.classList.contains('wide')) continue
      frame.classList.toggle('wide', wide)
      if (wide && !frame.closest('a, button')) {
        frame.tabIndex = 0
        frame.setAttribute('role', 'group')
        frame.setAttribute('aria-labelledby', 'scrollable-formula')
      } else {
        frame.removeAttribute('tabindex')
        frame.removeAttribute('role')
        frame.removeAttribute('aria-labelledby')
      }
      const overlay = wide && frame.offsetHeight === frame.clientHeight
      frame.classList.toggle('math-track', overlay)
      if (overlay) {
        frame.style.setProperty('--math-window', (frame.clientWidth / frame.scrollWidth) * 100 + '%')
        position(frame)
      } else {
        frame.style.removeProperty('--math-window')
        frame.style.removeProperty('--math-position')
      }
    }
  })
  void Promise.all([import('katex'), import('katex/dist/katex.min.css')])
    .then(([{ default: katex }]) => {
      function render() {
        if (life.signal.aborted || !el.isConnected) return
        const selection = el.ownerDocument.getSelection()
        pending = pending.filter(({ frame, body, display }) => {
          // Replacing selected source nodes collapses a live Range. Leave
          // those formulas selectable until the user finishes copying.
          if (selection && !selection.isCollapsed && selection.containsNode(frame, true)) return true
          try {
            katex.render(body, frame, {
              displayMode: display,
              trust: false,
              maxExpand: 200,
              maxSize: 12,
              throwOnError: true,
              strict: 'error',
            })
            frame.className = 'tex'
            observer.observe(frame)
            observer.observe(frame.firstElementChild!)
          } catch {
            frame.textContent = frame.title
          }
          return false
        })
        if (pending.length) {
          el.ownerDocument.addEventListener('selectionchange', render, {
            once: true,
            signal: life.signal,
          })
        }
      }
      render()
    })
    .catch(() => {
      /* The original source remains visible when the math bundle is unavailable. */
    })
  return () => {
    life.abort()
    observer.disconnect()
  }
}
