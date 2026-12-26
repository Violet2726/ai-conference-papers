import type { Paper } from './types.ts'
export const formats = { bibtex: 'bib', ris: 'ris', 'csl-json': 'json', csv: 'csv', jsonl: 'jsonl' }
export type Format = keyof typeof formats
export function citationLink(p: Paper) {
  return p.doi && !p.evidence.doi_unresolved_on ? 'https://doi.org/' + p.doi : p.url
}
export function citeKey(id: string) {
  return 'p' + Array.from(new TextEncoder().encode(id), (v) => v.toString(16).padStart(2, '0')).join('')
}
const replacements: Record<string, string> = {
  '\\': '\\textbackslash{}',
  '~': '\\textasciitilde{}',
  '^': '\\textasciicircum{}',
}
const tex = (s: string) => s.replace(/[\\{}&%#_$~^]/g, (ch) => replacements[ch] ?? '\\' + ch)
const flatten = (s: string) => s.replace(/[\r\n]+/g, ' ')
const columns = [
  'id',
  'title',
  'authors',
  'venue',
  'year',
  'track',
  'status',
  'doi',
  'url',
  'pdf_url',
] as const
const csv = (list: unknown[]) =>
  list
    .map((x) => {
      let v = Array.isArray(x) ? x.join('; ') : String(x ?? '')
      if (/^\s*[=+\-@＝＋－＠]/u.test(v)) v = "'" + v
      return /[",\n\r]/.test(v) ? '"' + v.replaceAll('"', '""') + '"' : v
    })
    .join(',') + '\r\n'
export function reference(p: Paper, format: Format) {
  const key = citeKey(p.id)
  const note = ['withdrawn', 'retracted'].includes(p.status) ? p.status : ''
  if (format === 'bibtex') {
    const fields = {
      title: '{' + tex(p.title) + '}',
      author: p.authors.map((n) => '{' + tex(n) + '}').join(' and '),
      booktitle: tex(p.venue),
      year: p.year,
      doi: tex(p.doi || ''),
      url: tex(p.url),
      note,
    }
    return (
      '@inproceedings{' +
      key +
      ',\n' +
      Object.entries(fields)
        .filter(([, v]) => v)
        .map(([k, v]) => '  ' + k + ' = {' + v + '}')
        .join(',\n') +
      '\n}\n\n'
    )
  }
  if (format === 'ris') {
    const entries = [
      ['TY', 'CONF'],
      ['ID', key],
      ['TI', p.title],
      ...p.authors.map((n) => ['AU', n]),
      ['T2', p.venue],
      ['PY', String(p.year)],
      ['DO', p.doi],
      ['UR', p.url],
      ['N1', note],
    ]
    return (
      entries
        .filter((item) => item[1])
        .map(([k, v]) => k + '  - ' + flatten(v!) + '\r\n')
        .join('') + 'ER  - \r\n\r\n'
    )
  }
  if (format === 'csl-json')
    return JSON.stringify({
      id: key,
      type: 'paper-conference',
      title: p.title,
      author: p.authors.map((literal) => ({ literal })),
      'container-title': p.venue,
      issued: { 'date-parts': [[p.year]] },
      URL: p.url,
      ...(p.doi ? { DOI: p.doi } : {}),
      ...(note ? { note } : {}),
    })
  if (format === 'csv') return csv(columns.map((k) => p[k]))
  // Explicitly project public fields. Never serialize a library or a translation object.
  return (
    JSON.stringify({
      id: p.id,
      venue: p.venue,
      year: p.year,
      title: p.title,
      authors: p.authors,
      abstract: p.abstract,
      track: p.track,
      topic: p.topic,
      presentation: p.presentation,
      url: p.url,
      pdf_url: p.pdf_url,
      doi: p.doi,
      openreview_id: p.openreview_id,
      status: p.status,
      relations: p.relations,
      evidence: p.evidence,
    }) + '\n'
  )
}
export function startOutput(format: Format) {
  return format === 'csl-json' ? '[' : format === 'csv' ? csv([...columns]) : ''
}
export function endOutput(format: Format) {
  return format === 'csl-json' ? ']\n' : ''
}
export function formatRows(records: Paper[], format: Format, offset = 0) {
  return records
    .map((p, i) => (format === 'csl-json' && offset + i ? ',' : '') + reference(p, format))
    .join('')
}
export function citations(records: Paper[], format: Format) {
  return startOutput(format) + formatRows(records, format) + endOutput(format)
}
