import { t } from '../ui/preferences.ts'
import type { Task, Reason } from './contract.ts'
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
  return names[v.status]
}
export function rangeOf(task: Task) {
  if (task.kind === 'summary') return t('题名与摘要', 'Title and abstract')
  if (task.pages === 'all' || !task.pages) return t('全文', 'All pages')
  const { first, last } = task.pages
  return first === last
    ? t('第 ' + first + ' 页', 'Page ' + first)
    : t('第 ' + first + '–' + last + ' 页', 'Pages ' + first + '–' + last)
}
export function reasonText(x: Reason) {
  const reasons: Record<string, string> = {
    claim_direction: t(
      '检查否定、增减、限定词和因果方向',
      'Check negation, comparison and causal claims',
    ),
    possible_untranslated: t('部分原文可能未翻译', 'Some text may not have been translated'),
    alignment_unverified: t('部分段落未确认对应关系', 'Unverified paragraph alignment'),
    identifier_fidelity: t('核对标识符及数字', 'Verify identifiers and numbers'),
    upstream_fallback_used: t('部分内容由备用流程保留', 'Fallback processing used'),
    no_translatable_content: t('未识别到可翻译的正文', 'No translatable text found'),
    pdf_links_not_fully_preserved: t('部分链接可能丢失', 'Some links may be missing'),
    pdf_text_not_fully_searchable: t('部分文字无法检索', 'Some text may not be searchable'),
    pdf_rule_collision: t('检查图表和文字是否重叠', 'Check text and rule overlaps'),
    terminology_inconsistent: t('术语译法可能不一致', 'Check terminology consistency'),
  }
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
    x.source_pages?.length ? t('原文页 ', 'Source pages ') + x.source_pages.join(', ') : '',
    x.output_pages?.length ? t('输出页 ', 'Output pages ') + x.output_pages.join(', ') : '',
  ]
    .filter(Boolean)
    .join(' · ')
}
export function dollars(n: number | null | undefined) {
  return n == null ? t('未知', 'Unknown') : '$' + n.toLocaleString('en-US', { maximumFractionDigits: 8 })
}
