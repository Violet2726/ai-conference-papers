import { computed, ref, watchEffect } from 'vue'
import { CatalogFailure } from '../../../contracts/catalog.ts'
function load(key: string) {
  try {
    return localStorage.getItem('papers.' + key)
  } catch {
    return null
  }
}
function setting<K extends string>(key: string, options: readonly K[], fallback: K) {
  const saved = load(key) as K
  const state = ref<K>(options.includes(saved) ? saved : fallback)
  watchEffect(() => {
    try {
      localStorage.setItem('papers.' + key, state.value)
    } catch {
      /* Preferences remain available in this page. */
    }
  })
  return state
}
export const language = setting(
  'language',
  ['zh-CN', 'en'] as const,
  navigator.language.toLowerCase().startsWith('en') ? 'en' : 'zh-CN',
)
export const theme = setting('theme', ['system', 'light', 'dark'] as const, 'system')
export const citationFormat = setting(
  'citation',
  ['bibtex', 'ris', 'csl-json', 'plain'] as const,
  'bibtex',
)
export const density = setting('density', ['regular', 'compact'] as const, 'regular')
export const textSize = setting('scale', ['normal', 'large', 'larger'] as const, 'normal')
export const readingType = setting('reading-type', ['sans', 'serif'] as const, 'sans')
export const recordVisits = setting('history', ['enabled', 'disabled'] as const, 'enabled')
export const shortcuts = setting('shortcuts', ['on', 'off'] as const, 'on')
export const readerSize = ref(Math.min(24, Math.max(15, Number(load('text')) || 17)))
export function media(condition: string) {
  const mq = matchMedia(condition),
    v = ref(mq.matches)
  mq.addEventListener('change', (ev) => {
    v.value = ev.matches
  })
  return v
}
const dark = media('(prefers-color-scheme: dark)')
export const night = computed(() => (theme.value === 'system' ? dark.value : theme.value === 'dark'))
export const wide = media('(min-width: 68rem)')
export const small = media('(max-width: 49rem)')
export const en = computed(() => language.value === 'en')
export function t(zh: string, eng: string) {
  return en.value ? eng : zh
}
export const topicLabel = (raw: string) => raw.replaceAll('->', ' › ')
export function statusLabel(raw: string) {
  switch (raw) {
    case 'accepted':
      return t('已录用', 'Accepted')
    case 'published':
      return t('已发表', 'Published')
    case 'withdrawn':
      return t('已撤回', 'Withdrawn')
    case 'retracted':
      return t('已撤稿', 'Retracted')
    default:
      return raw
  }
}
export const count = (v: number) => v.toLocaleString('en-US')
export function fileSize(bytes: number) {
  if (bytes < 1024) return count(bytes) + ' B'
  const mib = bytes >= 1024 * 1024
  const amount = bytes / (mib ? 1024 * 1024 : 1024)
  return amount.toLocaleString(language.value, { maximumFractionDigits: 2 }) + (mib ? ' MiB' : ' KiB')
}
export const papers = (v: number) => t(count(v) + ' 篇', count(v) + (v === 1 ? ' paper' : ' papers'))
export const fmtDate = (v: number) =>
  new Date(v).toLocaleDateString(language.value, { month: 'short', day: 'numeric' })
export const authors = (names: string[], n = 4) =>
  names.length > n
    ? names.slice(0, n).join(', ') + t(' 等 ' + names.length + ' 人', ' et al.')
    : names.join(', ')
watchEffect(() => {
  const r = document.documentElement
  r.lang = language.value
  r.dataset.theme = night.value ? 'dark' : 'light'
  r.dataset.scale = textSize.value
  r.dataset.density = density.value
  r.dataset.reading = readingType.value
  r.style.setProperty('--reader-size', readerSize.value / 16 + 'rem')
  try {
    localStorage.setItem('papers.text', String(readerSize.value))
  } catch {}
})
export function issue(e: unknown) {
  const k = e instanceof CatalogFailure ? e.code : ''
  const message = e instanceof Error ? e.message : ''
  switch (k) {
    case 'INVALID_QUERY':
      if (message === 'invalid_text')
        return t(
          '检索式含字段名最多 512 个字符。可截取题名中有辨识度的部分。',
          'Use at most 512 characters including the field syntax. Try a distinctive part of the title.',
        )
      if (message === 'no_tokens')
        return t(
          '请输入有辨识度的术语。主题探索会略过英文功能词。',
          'Enter a specific term. Explore skips common English function words.',
        )
      if (message === 'too_many_atoms')
        return t(
          '请缩短检索式。综合检索最多 24 个条件，主题探索最多 48 个不同的实词。',
          'Shorten the query. Use up to 24 conditions or 48 distinct content words in Explore.',
        )
      if (message === 'or_group')
        return t(
          '在 OR 两侧各写一个检索词，最多使用八组。',
          'Enter a term on both sides of OR. Use up to eight groups.',
        )
      if (message === 'exclusion_needs_scope')
        return t(
          '请添加要查找的词，或先限定会议或年份，再排除关键词。',
          'Add a search term or select a conference or year before excluding terms.',
        )
      if (message.includes('prefix'))
        return t(
          '前缀至少要有 3 个字符，最多匹配 32 个词。请补充完整词。',
          'Use at least three characters and a prefix matching no more than 32 terms.',
        )
      if (message.includes('scope') || message.includes('edition') || message.includes('filter'))
        return t(
          '这个范围没有对应的会议届次，或筛选条件无效。请检查会议和年份。',
          'This scope has no matching editions or the filters are invalid. Check the venue and year.',
        )
      if (message.includes('link') || message.includes('doi') || message.includes('identifier'))
        return t(
          '无法识别这个标识或链接。请检查 DOI、论文 ID 或出版页地址。',
          'Check the DOI, paper ID, or publisher link.',
        )
      return t(
        '请检查检索式。短语用英文双引号，字段只支持 title、abstract、author、topic。',
        'Check the query. Use double quotes for phrases and title, abstract, author or topic for fields.',
      )
    case 'NOT_FOUND':
      return t(
        '当前目录未收录这个标识。可改用论文原题或出版方提供的 DOI。',
        'This identifier is absent from the catalog. Try the original title or the publisher’s DOI.',
      )
    case 'AMBIGUOUS_ID':
      return t(
        '这个标识对应多条记录。请改用完整论文 ID。',
        'Multiple records match. Use the exact paper ID.',
      )
    case 'CONTRACT_UNSUPPORTED':
      return t(
        '本站无法读取此版本的目录，请使用对应版本的网页。',
        'This catalog requires a matching version of the website.',
      )
    case 'INTEGRITY_FAILED':
      return t(
        '目录文件与当前快照不一致。请重新获取目录数据。',
        'Catalog integrity check failed. Download the verified data and try again.',
      )
    case 'SNAPSHOT_MISMATCH':
      return t(
        '原始目录版本不可用，无法按原版本复核。',
        'The original catalog snapshot is unavailable. This review cannot be reproduced.',
      )
    case 'DATA_INCOMPLETE':
      return t(
        '部分目录文件读取失败。请检查网络或离线包后重试。',
        'Some catalog files are unavailable. Check your connection or offline archive.',
      )
    case 'WORKER_STOPPED':
      return t(
        '后台检索已停止。请重试，已保存的内容不受影响。',
        'Search stopped unexpectedly. Try again. Saved work is unaffected.',
      )
    case 'UNSUPPORTED_BROWSER':
      return t(
        '请使用最新版浏览器，通过 HTTPS 或本机地址打开。',
        'Use a current browser with HTTPS or a local server.',
      )
    case 'INVALID_REVIEW':
      return t(
        '复核文件中有不支持的字段、格式或版本。',
        'Unsupported review fields, file format, or version.',
      )
    case 'CONFLICT':
      return t(
        '另一标签页已修改这条笔记。当前草稿已保留，请核对两个版本。',
        'Another tab changed the note. Your draft is preserved. Review both versions.',
      )
    case 'INVALID_BACKUP':
      return t('备份格式或内容校验失败。未写入资料。', 'Invalid backup. No changes were made.')
    default:
      return t(
        '操作未完成，请保留当前内容并重试。',
        'The operation failed. Keep a copy of your work and retry.',
      )
  }
}
export const announcement = ref('')
let timer: ReturnType<typeof setTimeout>
export function notify(text: string) {
  announcement.value = text
  clearTimeout(timer)
  timer = setTimeout(() => {
    announcement.value = ''
  }, 3600)
}
export function download(file: Blob, name: string) {
  const a = document.createElement('a')
  a.href = URL.createObjectURL(file)
  a.download = name
  a.hidden = true
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(a.href), 60000)
}
export const jsonFile = (value: unknown) =>
  new Blob([JSON.stringify(value, null, 2) + '\n'], { type: 'application/json' })
export async function copy(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    notify(t('已复制', 'Copied'))
    return true
  } catch {
    return false
  }
}
