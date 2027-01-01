import { citationLink } from '../../../contracts/formats.ts'
import type { Card, Paper } from '../../../contracts/catalog.ts'
import { localCore } from '../data/local.ts'

type Note = { card: Card; snapshot: string; note: string; source: Paper | undefined }

// For display and Markdown only. Editors, backups and passage links
// always use the complete, unmodified note, even while offline.
export function notePreview(note: string) {
  if (!note.includes('#') || !note.includes('【')) return note
  try {
    return (
      localCore()?.scalar<string>(
        { op: 'pdf_note_preview' },
        new TextEncoder().encode(JSON.stringify(note)),
      ) ?? note
    )
  } catch {
    return note
  }
}

// Notes are plain text. A pasted passage or a paper title must not become an
// image, HTML, or a link when the researcher opens the file in a Markdown app.
const escape = (s: string) => s.replace(/([\\`*_[\]<>|&#~])/g, '\\$1')
const line = (s: string) => escape(s.replace(/\s+/g, ' ').trim())
function reference(p: Paper) {
  const url = citationLink(p)
  if (!/^https?:\/\/[^\s<>\\]+$/iu.test(url)) return ''
  if (!URL.canParse(url)) return ''
  return `[${p.doi && !p.evidence.doi_unresolved_on ? 'DOI ' + line(p.doi) : line(new URL(url).hostname)}](<${url}>)`
}

export function notebook(notes: Note[], heading: string) {
  const parts = ['# ' + line(heading)]
  const oneSnapshot = notes.every((n) => n.snapshot === notes[0]!.snapshot)
  if (oneSnapshot && notes.length) parts.push('AI Conference Papers · `' + notes[0]!.snapshot + '`')
  for (const { card, source, note, snapshot } of notes) {
    const citation = [
      line(card.venue) + ' ' + card.year,
      card.track && card.track !== 'Main' && line(card.track),
      source && reference(source),
      '`' + card.id + '`',
      !oneSnapshot && '`' + snapshot + '`',
    ]
      .filter(Boolean)
      .join(' · ')
    parts.push('## ' + line(card.title))
    if (card.authors.length) parts.push(card.authors.map(line).join(', '))
    parts.push(citation)
    parts.push(
      notePreview(note)
        .replace(/\r\n?/g, '\n')
        .split('\n')
        .map(
          (s) =>
            '> ' +
            escape(s)
              .replace(/^(\s*)([-+])(?=\s)/, '$1\\$2')
              .replace(/^(\s*\d+)([.)])(?=\s)/, '$1\\$2'),
        )
        .join('  \n'),
    )
  }
  return new Blob([parts.join('\n\n') + '\n'], { type: 'text/markdown;charset=utf-8' })
}
