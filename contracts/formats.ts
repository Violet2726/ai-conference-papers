import type { Paper } from './catalog.ts'
export const formats = { bibtex: 'bib', ris: 'ris', 'csl-json': 'json', csv: 'csv', jsonl: 'jsonl' }
export type Format = keyof typeof formats
export function citationLink(p: Paper) {
  return p.doi && !p.evidence.doi_unresolved_on ? 'https://doi.org/' + p.doi : p.url
}
