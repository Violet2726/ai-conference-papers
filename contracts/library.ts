import type { PdfPosition } from './position.ts'
import type { Card, Query } from './catalog.ts'

export const libraryTables = ['papers', 'queries', 'translations'] as const
export type Restorable = (typeof libraryTables)[number]
export type Batch = { table: Restorable; key: string; value: object }
export type Position = {
  section: '.reader-page' | '.abstract-block' | '.notes-area'
  ratio: number
  snapshot: string
  at: number
}
export type Entry = {
  tags?: string[]
  position?: Position
  pdfPosition?: PdfPosition
  searchId?: string
  card: Card
  snapshot: string
  saved: number
  opened: number
  read: boolean
  note: string
  version: number
  modified: number
}
export type SavedQuery = {
  id: string
  query: Query
  snapshot: string
  at: number
  pinned: boolean
}
export type Translation = {
  signals: { code: string; fields: string[] }[]
  retainedOnly: boolean
  key: string
  paperId: string
  sourceHash: string
  title: string
  abstract: string
  created: number
  model: string
  target: string
}

export type RecordValue = Record<string, unknown> | null
export type Remote = {
  table: Restorable
  key: string
  value: RecordValue
  revision: number
  mutation: string
}
export type Edit = { table: Restorable; key: string; value: RecordValue; base: number; mutation: string }
export type SyncBatch = { cursor: number; edits: Edit[] }
export type SyncResult = {
  cursor: number
  more: boolean
  changes: Remote[]
  accepted: { mutation: string; revision: number }[]
  conflicts: Remote[]
}
