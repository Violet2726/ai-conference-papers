import { computed } from 'vue'
import { facets } from '../data/types.ts'
import type { Facet, Query } from '../data/types.ts'
import { info } from '../workspace.ts'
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
const venues = computed(() => new Map(info.value?.editions.map((e) => [e.key.split('/')[0]!, e.venue])))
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
  if (key === 'venues') return venues.value.get(value) ?? value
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
