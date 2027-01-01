import { shallowRef } from 'vue'
import { digest } from '../../../contracts/bytes.ts'
import { translationKey } from '../../../contracts/backup.ts'
import { change, byPaper, get, subscribe } from './database.ts'
import type { Translation } from '../../../contracts/library.ts'
import { paperOf, type Task, type TextArtifact } from '../../../contracts/translation.ts'
import type { Paper } from '../../../contracts/catalog.ts'
import { fail } from '../../../contracts/catalog.ts'
export const translationRevision = shallowRef(0)
export const showTranslation = shallowRef('')
subscribe(({ collection }) => {
  if (collection === 'translations') translationRevision.value++
})
// Service checksum: JSON with keys in lexical order, stripped input, UTF-8.
export function sourceHash(p: Paper) {
  return digest(JSON.stringify({ abstract: (p.abstract ?? '').trim(), title: p.title.trim() }))
}
export async function storeTranslation(paper: Paper, task: Task, text: TextArtifact) {
  if (
    task.kind !== 'summary' ||
    task.source.type !== 'text' ||
    paperOf(task) !== paper.id ||
    task.source_sha256 !== (await sourceHash(paper))
  )
    fail('INTEGRITY_FAILED')
  const model =
    (/^m[a-f0-9]{32}$/.test(task.provider_id) ? 'BYOK' : task.provider_id) + ' / ' + task.model
  const key = await translationKey(paper.id, task.source_sha256, task.target_language, model)
  const item: Translation = {
    signals: task.quality?.reasons.map(({ code, fields }) => ({ code, fields: fields ?? [] })) ?? [],
    retainedOnly: task.quality?.level === 'retained_only',
    paperId: paper.id,
    sourceHash: task.source_sha256,
    key,
    title: text.title,
    abstract: text.abstract,
    created: Date.parse(task.updated_at) || Date.now(),
    model,
    target: task.target_language,
  }
  await change<Translation>('translations', key, (prior) =>
    prior &&
    (prior.created > item.created ||
      (prior.title === item.title &&
        prior.abstract === item.abstract &&
        prior.retainedOnly === item.retainedOnly))
      ? prior
      : item,
  )
}
export async function latestFor(paper: Paper, key?: string) {
  const hash = await sourceHash(paper)
  const matches = (entry: Translation) =>
    entry.paperId === paper.id && entry.sourceHash === hash && entry.target === 'zh-CN'
  if (key) {
    const entry = await get<Translation>('translations', key)
    return entry?.key === key && matches(entry) ? entry : undefined
  }
  const list = await byPaper<Translation>(paper.id)
  return list
    .filter(matches)
    .sort((a, b) => Number(a.retainedOnly) - Number(b.retainedOnly) || b.created - a.created)[0]
}
