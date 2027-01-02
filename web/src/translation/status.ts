import { connection, paperOf } from './client.ts'
import type { PdfKind } from '../../../contracts/position.ts'
import { editionOf } from '../../../contracts/editions.ts'

import { t, language } from '../ui/preferences.ts'
import type { Task, Reason, Upload, Output } from '../../../contracts/translation.ts'
import type { Card } from '../../../contracts/catalog.ts'
type ReceiptFile = (Upload & { name?: string }) | undefined
function sourceName(task: Task, file: ReceiptFile) {
  if (task.source.type === 'upload') {
    if (task.file_label) return task.file_label
    // An upload may have been started from an unrelated reader. Only
    // this tab's verified receipt identifies the user's local filename.
    if (file?.upload_id === task.source.upload_id && file?.sha256 === task.source_sha256)
      return file.name
    return
  }
  return paperOf(task)
}
export function documentName(task: Task, file: ReceiptFile, paper?: Card) {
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
export function outputName(task: Task, file: ReceiptFile, kind: Output | 'original') {
  const base = sourceName(task, file)
    ?.replace(/\.pdf$/i, '')
    .trim()
  const stem =
    Array.from(base || '')
      .slice(0, task.profile_version && kind !== 'text' ? 40 : 54)
      .join('')
      .replace(/[^\p{L}\p{M}\p{N}._()-]+/gu, '_')
      .replace(/^\.+|\.+$/g, '') || 'paper-' + task.source_sha256.slice(0, 12)
  if (kind === 'text') return stem + '-zh-CN.txt'
  const pages = task.pages
  const range = pages && pages !== 'all' ? pages.first + '-' + pages.last : 'all'
  const version = task.preprint_id ?? task.source.arxiv_id
  const edition =
    version && /^\d{4}\.\d{4,5}v\d+$/.test(version)
      ? 'arXiv-' + version
      : task.source_version === 'review'
        ? 'OpenReview'
        : task.source_version
  if (kind === 'original')
    return (
      [stem, edition, 'original', task.source_sha256.slice(0, 12)].filter(Boolean).join('-') + '.pdf'
    )
  // A retranslation can have exactly the same source, page range and profile.
  // Keep the creation time stable across devices, without exposing the account or service URL.
  const created = new Date(task.created_at)
  const stamp =
    task.profile_version && Number.isFinite(created.getTime())
      ? `v${task.profile_version}-${created.toISOString().slice(0, 19).replace(/[-:]/g, '')}Z`
      : undefined
  return (
    [stem, edition, task.repair_from && 'revision', range, stamp, kind].filter(Boolean).join('-') +
    '.pdf'
  )
}

export function pdfName(kind: PdfKind) {
  if (kind === 'original') return t('原文 PDF', 'Original PDF')
  return kind === 'bilingual' ? t('双语 PDF', 'Bilingual PDF') : t('译文 PDF', 'Translated PDF')
}
export function briefStatus(item: Task) {
  if (item.status === 'queued') return statusOf(item)
  if (item.status === 'running')
    return statusOf(item) + (item.progress.percent ? ' ' + Math.floor(item.progress.percent) + '%' : '')
  return statusOf(item)
}

export function phaseName(stage?: string | null) {
  switch (stage) {
    case 'startup':
      return t('正在启动', 'Starting')
    case 'source':
      return t('核对论文来源', 'Checking source')
    case 'fetch':
      return t('获取原文 PDF', 'Downloading PDF')
    case 'restore':
      return t('核对已译片段', 'Checking saved work')
    case 'preflight':
      return t('验证 PDF', 'Validating PDF')
    case 'parse':
      return t('解析页面结构', 'Parsing pages')
    case 'translate':
      return t('模型翻译', 'Translating')
    case 'render':
      return t('排版与渲染', 'Typesetting')
    case 'publish':
      return t('保存译稿', 'Saving files')
    case 'verify':
      return t('检查译稿', 'Checking output')
    case 'queued':
      return t('等待处理', 'Queued')
    default:
      return ''
  }
}
export function acceptsUpload(v: Task) {
  return (
    v.kind === 'pdf' &&
    v.status === 'failed' &&
    v.source.type === 'paper' &&
    (['fetch', 'source', 'preflight'].includes(v.error?.stage ?? '') ||
      (!v.source_pages && v.error?.code === 'TRANSLATION_FAILED'))
  )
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
  if (v.status === 'succeeded' && v.quality?.level === 'review') {
    if (!processingOnly(v.quality.reasons)) return t('译文待核对', 'Needs review')
    if (v.quality.reasons.some((x) => x.code === 'upstream_fallback_used'))
      return t('衔接待核对', 'Check continuity')
  }
  if (v.status === 'running' || v.status === 'queued')
    return phaseName(v.progress.stage) || names[v.status]
  if (v.saved_responses && v.status === 'failed')
    return v.engine && connection.value?.features.engine && v.engine !== connection.value.features.engine
      ? t('需重新翻译', 'New translation needed')
      : t('可继续翻译', 'Can resume')
  if (acceptsUpload(v)) return t('需要上传原文', 'Upload PDF')
  return names[v.status]
}
export function wholeDocument(pages?: number | null) {
  return pages
    ? t('全部 ' + pages + ' 页', pages === 1 ? '1 page' : 'All ' + pages + ' pages')
    : t('全文', 'All pages')
}
export function rangeOf(task: Task) {
  if (task.kind === 'summary') return t('题名与摘要', 'Title and abstract')
  if (task.pages === 'all' || !task.pages) return wholeDocument(task.source_pages)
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
export function pdfPageLabel(page: number, firstPage: number) {
  const source = firstPage + page - 1
  return firstPage > 1 ? t('原文第 ' + source + ' 页', 'Source page ' + source) : pageLabel(page, page)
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
  return ranges.join(t('、', ', '))
}
export function processingNote(x: Reason) {
  return ['upstream_fallback_used', 'pdf_figure_overlay', 'pdf_template_preserved'].includes(x.code)
}
export function processingOnly(reasons: Reason[]) {
  return reasons.length > 0 && reasons.every(processingNote)
}
export function evidenceLabel(x: Reason) {
  if (processingNote(x)) return t('处理记录', 'Processing note')
  if (x.code === 'terminology_inconsistent' || x.code === 'terminology_incomplete')
    return t('用词参考', 'Terminology')
  if (x.code === 'alignment_unverified' || x.code === 'pdf_listing_fidelity')
    return t('未能自动确认', 'Unverified')
  if (
    [
      'pdf_links_not_fully_preserved',
      'no_translatable_content',
      'pdf_text_not_fully_searchable',
      'pdf_math_delimiters',
      'pdf_math_symbols',
    ].includes(x.code)
  )
    return t('已检测', 'Detected')
  return t('可能的问题', 'Possible issue')
}
export function editionLabel(item: Task) {
  if (item.source_match === 'unconfirmed') return t('论文关联未确认', 'Paper link unconfirmed')
  const edition = editionOf(item)
  switch (edition) {
    case 'preprint': {
      const version = item.preprint_id ?? item.source.arxiv_id
      if (version) return t('预印本', 'Preprint') + ' arXiv ' + version
      // During intake the chosen URL is known before the file's version
      // stamp has been read. Never label the URL as a verified file.
      const requested = item.source_origin?.match(/^arxiv\.org\/pdf\/(\d{4}\.\d{4,5}v\d+)$/)?.[1]
      return requested
        ? t('预印本链接', 'Preprint URL') + ' arXiv ' + requested
        : t('预印本', 'Preprint')
    }
    case 'review':
      return t('OpenReview 公开稿', 'OpenReview copy')
    case 'proceedings':
      return t('会议论文集', 'Proceedings')
    case 'linked':
      return [t('在线文件', 'Linked PDF'), item.source_origin?.split('/')[0]].filter(Boolean).join(' ')
    case 'uploaded':
      return t('上传文件', 'Uploaded PDF')
    default:
      return t('目录原文', 'Catalog source')
  }
}
export function editionParts(item: Task, includeName = true) {
  const label = includeName && item.source.type === 'upload' && !item.preprint_id && item.file_label
  return [
    editionLabel(item),
    label,
    item.repair_from && t('局部重译', 'Page revision'),
    rangeOf(item),
  ].filter((part): part is string => !!part)
}
export function editionRange(item: Task, includeName = true) {
  return editionParts(item, includeName).join(' · ')
}
export function jobDate(value: string, seconds = false) {
  const date = new Date(value)
  return date.toLocaleString(language.value, {
    year: date.getFullYear() !== new Date().getFullYear() ? 'numeric' : undefined,
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: seconds ? '2-digit' : undefined,
    hourCycle: 'h23',
  })
}
// The same paper can have multiple complete outputs from the same profile.
// Add the submission time only where the ordinary labels would coincide.
export function copyTime(item: Task, versions: Task[]) {
  if (versions.length < 2) return ''
  const edition = editionRange(item),
    model = modelLabel(item)
  const peers = versions.filter(
    (v) => v.id !== item.id && editionRange(v) === edition && modelLabel(v) === model,
  )
  if (!peers.length) return ''
  return jobDate(
    item.created_at,
    peers.some((v) => v.created_at.slice(0, 16) === item.created_at.slice(0, 16)),
  )
}
export function modelLabel(item: Task) {
  return [item.model, item.profile_version && t('配置 v', 'Profile v') + item.profile_version]
    .filter(Boolean)
    .join(' · ')
}
export function sourceLabel(item: Task) {
  return [
    editionLabel(item),
    item.repair_from && t('局部重译', 'Page revision'),
    item.source_version === 'proceedings' && item.source_origin,
    item.source_match === 'title'
      ? t('题名已匹配', 'Title matched')
      : item.source_match === 'verified'
        ? t('指纹已核验', 'Digest verified')
        : '',
  ]
    .filter(Boolean)
    .join(' · ')
}
export function reasonText(x: Reason) {
  const reasons: Record<string, string> = {
    incomplete_clause: t(
      '请对照原文，核对句中强调的内容及链接或省略号附近的文字',
      'Check wording near emphasis, links or ellipses against the source',
    ),
    claim_direction: t(
      '核对否定、比较、限定词、数值范围和因果方向',
      'Check negation, comparisons, qualifiers, numeric ranges and causal claims',
    ),
    result_assignment: t(
      '请对照原文，核对各项得分对应的方法或实验条件',
      'Check which method or condition each score belongs to in the source',
    ),
    possible_untranslated: t('部分原文可能未翻译', 'Some text may not have been translated'),
    alignment_unverified: t(
      '部分段落未能与原文自动匹配，需对照阅读确认是否完整',
      'Alignment could not be verified. Compare against the source to check coverage.',
    ),
    identifier_fidelity: t('核对标识符及数字', 'Verify identifiers and numbers'),
    upstream_fallback_used: t(
      '部分片段单独翻译，请对照原文核对前后衔接',
      'Check continuity across separately translated passages.',
    ),
    no_translatable_content: t('未识别到可翻译的正文', 'No translatable text found'),
    pdf_links_not_fully_preserved: t('部分原文链接未完整保留', 'Some source links were not preserved'),
    pdf_text_not_fully_searchable: t('部分文字无法检索', 'Some text may not be searchable'),
    pdf_variable_accents: t('核对变量上方的符号', 'Check marks above variables'),
    pdf_math_symbols: t(
      '数学符号可能缺失，请对照原文',
      'Some mathematical symbols may be missing. Compare with the original.',
    ),
    pdf_template_preserved: t(
      '实验模板或标注示例保留原文，便于核对。',
      'Experimental templates or marked examples remain in the source language.',
    ),
    pdf_figure_overlay: t(
      '此页有按原文保留的图内文字。',
      'Some text is preserved with the original artwork.',
    ),
    pdf_listing_fidelity: t(
      '未能确认代码、模板或示例完整保留，请对照原文',
      'Check code, templates or marked examples against the source.',
    ),
    pdf_math_delimiters: t(
      '公式或下标的分隔符与原文不一致，请对照核验',
      'Compare formula and index separators with the original PDF.',
    ),
    pdf_rule_collision: t(
      '核对文字与表线、分隔线或删除线的位置',
      'Check text near table borders, rules or strikeouts',
    ),
    terminology_inconsistent: t('对照术语建议检查上下文', 'Compare suggested terms with the text'),
    terminology_incomplete: t(
      '术语表未完整生成，请对照原文核对关键术语',
      'The glossary is incomplete. Check key terms against the source.',
    ),
  }
  return [
    Object.hasOwn(reasons, x.code) ? reasons[x.code] : x.code,
    x.fields
      ?.map((f) => (f === 'title' ? t('题名', 'Title') : f === 'abstract' ? t('摘要', 'Abstract') : f))
      .join(' · '),
    x.terminology_term_count != null
      ? t('待核验术语 ', 'Terms to verify ') + x.terminology_term_count
      : '',
  ]
    .filter(Boolean)
    .join(' · ')
}
export function alignmentText(x: Reason) {
  const blocks = x.unverified_block_count
  const share = x.unverified_source_char_share
  const percent = share ? Number((share * 100).toFixed(2)) + '%' : ''
  return [
    blocks == null
      ? ''
      : t(blocks + ' 个文本块', blocks + (blocks === 1 ? ' text block' : ' text blocks')),
    percent ? t('最多占单页原文的 ' + percent, 'Up to ' + percent + ' of a page’s source text') : '',
  ]
    .filter(Boolean)
    .join(' · ')
}
export function reviewPages(x: Reason) {
  const source = pageList(x.source_pages)
  const output = pageList(x.output_pages)
  if (source && source === output)
    return t('第 ' + source + ' 页', (x.source_pages?.length === 1 ? 'Page ' : 'Pages ') + source)
  return [
    source &&
      t(
        '原文第 ' + source + ' 页',
        (x.source_pages?.length === 1 ? 'Source page ' : 'Source pages ') + source,
      ),
    output &&
      output !== source &&
      t(
        'PDF 第 ' + output + ' 页',
        (x.output_pages?.length === 1 ? 'PDF page ' : 'PDF pages ') + output,
      ),
  ]
    .filter(Boolean)
    .join(' → ')
}
export function dollars(n: number | null | undefined) {
  return n == null ? t('未知', 'Unknown') : '$' + n.toLocaleString('en-US', { maximumFractionDigits: 8 })
}
