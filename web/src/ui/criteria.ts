import { computed } from 'vue'
import { facets } from '../../../contracts/catalog.ts'
import type { Edition, Facet, Query } from '../../../contracts/catalog.ts'
import { info, catalogYears } from '../workspace.ts'
import { t, topicLabel } from './preferences.ts'
import { searchInput } from './search.ts'

export const facetLabels = computed(() => ({
  venues: t('会议', 'Venue'),
  years: t('年份', 'Year'),
  tracks: t('论文类别', 'Track'),
  topics: t('研究方向', 'Topic'),
  presentations: t('报告形式', 'Presentation'),
}))
export const sortLabels = computed(() => ({
  relevance: t('相关度', 'Relevance'),
  year: t('最新优先', 'Newest'),
  oldest: t('最早优先', 'Oldest'),
  title: t('题名 A–Z', 'Title A–Z'),
}))

// Keep venue spelling (NeurIPS, ICML, …) and the edition key distinct.
// Localized descriptions never become part of a stored or shared query.
const names: Record<string, string> = {
  aaai: 'AAAI Conference on Artificial Intelligence',
  acl: 'Annual Meeting of the Association for Computational Linguistics',
  acmmm: 'ACM International Conference on Multimedia',
  cvpr: 'IEEE/CVF Conference on Computer Vision and Pattern Recognition',
  iccv: 'IEEE/CVF International Conference on Computer Vision',
  iclr: 'International Conference on Learning Representations',
  icml: 'International Conference on Machine Learning',
  kdd: 'ACM SIGKDD Conference on Knowledge Discovery and Data Mining',
  neurips: 'Conference on Neural Information Processing Systems',
  sigir: 'ACM SIGIR Conference on Research and Development in Information Retrieval',
  www: 'The Web Conference',
}

export const conferences = computed(() => {
  const groups = new Map<string, Edition[]>()
  for (const e of info.value?.editions ?? []) {
    const slug = e.key.split('/')[0]!
    if (!groups.has(slug)) groups.set(slug, [])
    groups.get(slug)!.push(e)
  }
  return [...groups]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([slug, editions]) => ({
      slug,
      venue: editions[0]!.venue,
      name: names[slug],
      editions,
      years: catalogYears.value.map((y) => editions.find((e) => e.year === y)),
      total: editions.reduce((n, e) => n + e.records, 0),
    }))
})

export function editionCount(n: number) {
  return t(n + ' 届', n + (n === 1 ? ' edition' : ' editions'))
}

export function filterLabel(key: Facet | 'editions', raw: string | number, inGroup = false) {
  const value = String(raw)
  if (key === 'editions') {
    const entry = info.value?.editions.find((e) => e.key === value)
    return entry ? entry.venue + ' ' + entry.year : value
  }
  if (value === '__unknown__') {
    const word = t('未标注', 'Not specified')
    return inGroup ? word : facetLabels.value[key] + ' · ' + word
  }
  if (key === 'venues') return conferences.value.find((c) => c.slug === value)?.venue ?? value
  return key === 'topics' ? topicLabel(value) : value
}

export function describeQuery(q: Query) {
  const { field, text } = searchInput(q.q, q.explore)
  const scope = [
    q.author && t('作者 ', 'Author ') + q.author,
    ...(['editions', ...facets] as const).flatMap((key) => q[key].map((v) => filterLabel(key, v))),
  ].filter(Boolean)
  const main = text || scope.shift() || t('全部论文', 'All papers')
  if (field)
    scope.unshift(
      {
        explore: t('主题探索', 'Explore'),
        title: t('题名', 'Title'),
        abstract: t('摘要', 'Abstract'),
        author: t('作者', 'Author'),
      }[field],
    )
  if (q.expand) scope.push(t('缩写扩展', 'Acronyms'))
  if (q.with_abstract) scope.push(t('有摘要', 'With abstracts'))
  if (q.include_inactive) scope.push(t('含撤稿', 'Includes retractions'))
  if (q.sort !== 'relevance') scope.push(sortLabels.value[q.sort])
  return { main, detail: scope.join(' · ') }
}
