import { mathSpans } from './snippet.ts'

// Some catalog sources double-escape control sequences. A bare pair is
// a hard line break in KaTeX. Restrict decoding to inline commands and
// leave environments, explicit rows and ambiguous escapes untouched.
export function presentation(body: string, display: boolean) {
  if (display || !body.includes('\\\\') || /&|\\(?:begin|end)\b|\\\\(?![a-zA-Z{}|%#,!])/.test(body))
    return body
  return body.replaceAll('\\\\', '\\')
}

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
        pending.push({ frame, body: m.body, display: m.display })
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

export function typeset(el: HTMLElement) {
  const pending: Pending[] = []
  prepare(el, pending)
  if (!pending.length) return
  let active = true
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
  void Promise.all([import('katex'), import('katex/dist/katex.min.css')])
    .then(([{ default: katex }]) => {
      if (!active || !el.isConnected) return
      for (const { frame, body, display } of pending) {
        try {
          katex.render(presentation(body, display), frame, {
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
      }
    })
    .catch(() => {
      /* The original source remains visible when the math bundle is unavailable. */
    })
  return () => {
    active = false
    observer.disconnect()
  }
}
