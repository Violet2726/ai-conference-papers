import { t } from '../ui/preferences.ts'
import type { Task, Reason, Upload, Output } from './contract.ts'
import type { Paper } from '../data/types.ts'
type ReceiptFile = (Upload & { name?: string }) | undefined
function sourceName(task: Task, file: ReceiptFile) {
  if (task.source.type === 'upload') {
    // An upload may have been started from an unrelated reader. Only
    // this tab's verified receipt identifies the user's local filename.
    if (file?.upload_id === task.source.upload_id && file?.sha256 === task.source_sha256)
      return file.name
    return
  }
  return task.source.paper_id ?? task.source.reader_paper_id
}
export function documentName(task: Task, file: ReceiptFile, paper?: Paper) {
  const name = sourceName(task, file)
  if (name && task.source.type !== 'upload' && name === paper?.id) return paper.title
  if (name) return name
  const pages = task.pages === 'all' ? null : task.source_pages
  const type = task.kind === 'summary' ? t('摘要', 'Summary') : 'PDF'
  return [
    type,
    pages && pages + t(' 页', pages === 1 ? ' page' : ' pages'),
    task.source_sha256.slice(0, 12),
  ]
    .filter(Boolean)
    .join(' · ')
}
export function outputName(task: Task, file: ReceiptFile, kind: Output) {
  const base = sourceName(task, file)
    ?.replace(/\.pdf$/i, '')
    .trim()
  const stem =
    Array.from(base || '')
      .slice(0, 54)
      .join('')
      .replace(/[^\p{L}\p{M}\p{N}._()-]+/gu, '_')
      .replace(/^\.+|\.+$/g, '') || 'paper-' + task.source_sha256.slice(0, 12)
  if (kind === 'text') return stem + '-zh-CN.txt'
  const pages = task.pages
  const range = pages && pages !== 'all' ? pages.first + '-' + pages.last : 'all'
  return stem + '-' + range + '-' + kind + '.pdf'
}

export function statusOf(v: Task) {
  const names = {
    queued: t('等待处理', 'Queued'),
    running: t('翻译中', 'Translating'),
    cancelling: t('取消中', 'Cancelling'),
    succeeded: t('翻译完成', 'Translated'),
    cancelled: t('已取消', 'Cancelled'),
    failed: t('翻译失败', 'Failed'),
  }
  if (v.artifact_state === 'expired') return t('文件已到期', 'File expired')
  if (v.artifact_state === 'deleted') return t('已删除', 'Deleted')
  if (v.artifact_state === 'unavailable') return t('产物不可用', 'File unavailable')
  if (v.status === 'succeeded' && v.quality?.level === 'retained_only')
    return t('仅保留原文', 'Original only')
  if (v.status === 'succeeded' && v.quality?.level === 'review') return t('译文待核对', 'Needs review')
  if (v.status === 'running') {
    switch (v.progress.stage) {
      case 'preflight':
        return t('正在检查 PDF', 'Checking PDF')
      case 'render':
        return t('翻译与排版中', 'Translating and typesetting')
      case 'verify':
        return t('正在校验文件', 'Verifying files')
    }
  }
  return names[v.status]
}
export function rangeOf(task: Task) {
  if (task.kind === 'summary') return t('题名与摘要', 'Title and abstract')
  if (task.pages === 'all' || !task.pages)
    return task.source_pages
      ? t(
          '全部 ' + task.source_pages + ' 页',
          task.source_pages === 1 ? '1 page' : 'All ' + task.source_pages + ' pages',
        )
      : t('全文', 'All pages')
  const { first, last } = task.pages
  const map = task.quality?.page_mapping
  if (first > 1 && map?.length) {
    const src = first === last ? String(first) : first + '–' + last
    const out = map.length === 1 ? '1' : '1–' + map.length
    return t('原文第 ' + src + ' 页 → PDF 第 ' + out + ' 页', 'Source ' + src + ' → PDF ' + out)
  }
  return pageLabel(first, last)
}
export function pageLabel(first: number, last: number) {
  return first === last
    ? t('第 ' + first + ' 页', 'Page ' + first)
    : t('第 ' + first + '–' + last + ' 页', 'Pages ' + first + '–' + last)
}
function pageList(pages?: number[]) {
  if (!pages?.length) return ''
  const ranges: string[] = []
  let first = pages[0]!
  for (let i = 0; i < pages.length; i++) {
    const current = pages[i]!
    if (pages[i + 1] === current + 1) continue
    ranges.push(first === current ? String(first) : first + '–' + current)
    first = pages[i + 1]!
  }
  return ranges.join(', ')
}
export function reasonText(x: Reason, linkPages = false) {
  const reasons: Record<string, string> = {
    claim_direction: t(
      '检查否定、增减、限定词和因果方向',
      'Check negation, comparison and causal claims',
    ),
    possible_untranslated: t('部分原文可能未翻译', 'Some text may not have been translated'),
    alignment_unverified: t('部分段落未确认对应关系', 'Unverified paragraph alignment'),
    identifier_fidelity: t('核对标识符及数字', 'Verify identifiers and numbers'),
    upstream_fallback_used: t(
      '部分段落单独处理，请核对衔接',
      'Some passages were processed separately. Check continuity.',
    ),
    no_translatable_content: t('未识别到可翻译的正文', 'No translatable text found'),
    pdf_links_not_fully_preserved: t('部分链接可能丢失', 'Some links may be missing'),
    pdf_text_not_fully_searchable: t('部分文字无法检索', 'Some text may not be searchable'),
    pdf_rule_collision: t('核对横线与文字是否重叠', 'Check text and rule overlaps'),
    terminology_inconsistent: t('术语译法可能不一致', 'Check terminology consistency'),
  }
  const source = pageList(x.source_pages)
  const output = pageList(x.output_pages)
  return [
    Object.hasOwn(reasons, x.code) ? reasons[x.code] : x.code,
    x.fields
      ?.map((f) => (f === 'title' ? t('题名', 'Title') : f === 'abstract' ? t('摘要', 'Abstract') : f))
      .join(' · '),
    x.unverified_block_count != null
      ? t('待复核段落 ', 'Unverified blocks ') + x.unverified_block_count
      : '',
    x.unverified_source_char_share != null
      ? t('原文字数占比 ', 'Source text share ') +
        (x.unverified_source_char_share * 100).toFixed(1) +
        '%'
      : '',
    x.terminology_term_count != null
      ? t('待核验术语 ', 'Terms to verify ') + x.terminology_term_count
      : '',
    source && (!linkPages || source !== output)
      ? t('原文页 ', x.source_pages?.length === 1 ? 'Source page ' : 'Source pages ') + source
      : '',
    !linkPages && output && output !== source
      ? t('输出页 ', x.output_pages?.length === 1 ? 'Output page ' : 'Output pages ') + output
      : '',
  ]
    .filter(Boolean)
    .join(' · ')
}
export function dollars(n: number | null | undefined) {
  return n == null ? t('未知', 'Unknown') : '$' + n.toLocaleString('en-US', { maximumFractionDigits: 8 })
}
