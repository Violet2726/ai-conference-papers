import type {
  Hit,
  CatalogInfo,
  Detail,
  Page,
  Paper,
  Poll,
  Query,
  Report,
  Review,
} from '../../../contracts/catalog.ts'
import type { Format } from '../../../contracts/formats.ts'

export type Calls = {
  init: [{ base: string }, CatalogInfo]
  page: [Poll, Page]
  detail: [{ id: string; q?: Query }, Detail]
  reviewHits: [{ ids: string[]; q: Query }, Hit[]]
  review: [Review, Report]
  cite: [{ paper: Paper; format: Format | 'plain' }, string]
  export: [{ format: Format; q: Query; ids?: string[] }, { file: Blob; count: number }]
  papers: [{ ids: string[] }, Paper[]]
}
export type Task = keyof Calls
export type Input<K extends Task> = Calls[K][0]
export type Output<K extends Task> = Calls[K][1]
export type Request =
  { [K in Task]: { id: number; method: K; data: Input<K> } }[Task] | { id: number; method: 'cancel' }
export type Response =
  | { id: number; ok: true; data: Output<Task>; module?: WebAssembly.Module | null }
  | { id: number; ok: false; code: string; error: string }
  | { id: number; progress: number; total: number }
