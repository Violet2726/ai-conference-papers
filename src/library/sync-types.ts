import type { Restorable } from './database.ts'
export type RecordValue = Record<string, unknown> | null
export type Remote = {
  table: Restorable
  key: string
  value: RecordValue
  revision: number
  mutation: string
}
export type Edit = { table: Restorable; key: string; value: RecordValue; base: number; mutation: string }
export type SyncResult = {
  cursor: number
  more: boolean
  changes: Remote[]
  accepted: { mutation: string; revision: number }[]
  conflicts: Remote[]
}
