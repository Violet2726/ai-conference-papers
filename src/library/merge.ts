import { mergePdfPositions, type PdfPosition } from './pdf-position.ts'
import type { Restorable } from './database.ts'
import type { RecordValue } from './sync-types.ts'
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

// Only reconcile a stale edit. Other fields always come from the current
// server revision. A concurrent note is retained separately for human review.
export function reconcile(
  table: Restorable,
  base: RecordValue,
  local: RecordValue,
  remote: RecordValue,
): { value: RecordValue; conflict: boolean } {
  if (!local || !remote) {
    if (!local && !remote) return { value: null, conflict: false }
    if (!base && local) return { value: remote, conflict: true }
    return { value: remote, conflict: !same(base, remote ?? local) }
  }
  if (table === 'translations')
    return {
      value: remote,
      conflict: remote.title !== local.title || remote.abstract !== local.abstract,
    }
  const next = { ...remote }
  let conflict = false
  const changed = (field: string, fallback: unknown) =>
    !same(local[field] ?? fallback, base?.[field] ?? fallback)
  if (table === 'queries') {
    if (changed('pinned', false)) next.pinned = local.pinned
    next.at = Math.max(Number(local.at), Number(remote.at))
  } else {
    if (changed('saved', 0)) next.saved = local.saved
    if (changed('read', false)) next.read = local.read
    if (changed('note', '') && local.note !== remote.note) {
      if ((base?.note ?? '') !== remote.note) conflict = true
      else {
        next.note = local.note
        next.version = Math.max(Number(local.version), Number(remote.version) + 1)
        next.modified = local.modified
      }
    }
    if (changed('tags', [])) {
      const initial = new Set((base?.tags ?? []) as string[])
      const additions = new Set((local.tags ?? []) as string[])
      const result = new Set((remote.tags ?? []) as string[])
      for (const tag of initial) if (!additions.has(tag)) result.delete(tag)
      for (const tag of additions) if (!initial.has(tag)) result.add(tag)
      if (result.size) next.tags = [...result]
      else delete next.tags
    }
    if (changed('opened', 0) && (!local.opened || Number(local.opened) > Number(remote.opened))) {
      next.opened = local.opened
      if (local.searchId) next.searchId = local.searchId
      else delete next.searchId
      if (!local.opened) {
        delete next.position
        delete next.pdfPosition
      }
    }
    if (
      next.opened &&
      changed('position', null) &&
      local.position &&
      Number((local.position as { at: number }).at) >
        Number((remote.position as { at?: number })?.at ?? 0)
    )
      next.position = local.position
    if (next.opened && changed('pdfPosition', null) && local.pdfPosition)
      next.pdfPosition = mergePdfPositions(
        remote.pdfPosition as PdfPosition | undefined,
        local.pdfPosition as PdfPosition,
      )
  }
  return { value: next, conflict }
}
