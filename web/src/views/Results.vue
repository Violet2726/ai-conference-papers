<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  SlidersHorizontal,
  Undo2,
  Ellipsis,
  Rows3,
  List,
  Link2,
  Download,
  SearchCheck,
  Compass,
  BookmarkPlus,
  ChevronRight,
  ChevronLeft,
  ChevronDown,
  X,
  SearchX,
  Info,
} from '@lucide/vue'
import { facets, sorts, CatalogFailure } from '../../../contracts/catalog.ts'
import type { Sort } from '../../../contracts/catalog.ts'
import {
  info,
  searchPinned as saved,
  catalogPeriod,
  route,
  result,
  restoringSearch,
  busy,
  split,
  paperPosition,
  apply,
  sheet,
  onlyUnread,
  problem,
  search,
  retry,
  turn,
  pageSizes,
  queryDraft,
  submit,
  resetInput,
  stopSearch,
} from '../workspace.ts'
import { density, issue, t, papers, count, wide, small } from '../ui/preferences.ts'
import { rememberQuery } from '../library/library.ts'
import { filterLabel, sortLabels, editionCount } from '../ui/criteria.ts'
import { searchInput } from '../ui/search.ts'
import { localCore } from '../data/local.ts'
import SearchField from '../ui/SearchField.vue'
import HeaderActions from '../ui/HeaderActions.vue'
import PaperRow from './PaperRow.vue'
import Filters from './Filters.vue'
const folded = ref(false)
const pageNumber = computed(() =>
  result.value ? Math.floor(result.value.offset / result.value.limit) + 1 : 1,
)
const pages = computed(() => (result.value ? Math.ceil(result.value.total / result.value.limit) : 1))
const q = computed(() => route.value.q)
const sortOptions = computed(() => {
  const page = result.value
  const direction = q.value.sort === 'oldest' ? 'oldest' : 'year'
  return sorts.flatMap((key) => {
    if (key === 'relevance' && !page?.rankable) return []
    const sameYear = !page?.multipleYears && (key === 'year' || key === 'oldest')
    if (sameYear && key !== direction) return []
    return [{ key, label: sameYear ? t('目录顺序', 'Catalog order') : sortLabels.value[key] }]
  })
})
const scopeSummary = computed(() => {
  if (!result.value) return ''
  const { scope, total } = result.value
  const { editions, venues, years } = q.value
  const scoped = editions.length || venues.length || years.length
  const notes = []
  if (!scoped) notes.push(t('全库 ', 'Catalog ') + catalogPeriod.value)
  if (total !== scope.records)
    notes.push((scoped ? t('范围内 ', 'In scope ') : '') + papers(scope.records))
  if (scope.abstracts !== scope.records)
    notes.push(count(scope.abstracts) + t(' 篇含摘要', ' with abstracts'))
  return notes.join(' · ') || t('目录与来源', 'Catalog and sources')
})
const active = computed(() => {
  const tags: { label: string; clear: () => void }[] = []
  for (const key of ['editions', ...facets] as const) {
    if (key === 'editions' && q.value.editions.length > 2) {
      tags.push({ label: editionCount(q.value.editions.length), clear: () => apply({ editions: [] }) })
      continue
    }
    for (const v of q.value[key]) {
      const label = filterLabel(key, v)
      tags.push({ label, clear: () => apply({ [key]: q.value[key].filter((i) => i !== v) }) })
    }
  }
  if (q.value.author)
    tags.push({ label: t('作者 · ', 'Author · ') + q.value.author, clear: () => apply({ author: '' }) })
  if (q.value.expand)
    tags.push({ label: t('缩写扩展', 'Acronyms'), clear: () => apply({ expand: false }) })
  if (q.value.with_abstract)
    tags.push({ label: t('有摘要', 'With abstracts'), clear: () => apply({ with_abstract: false }) })
  if (q.value.include_inactive)
    tags.push({
      label: t('含撤稿', 'Includes retractions'),
      clear: () => apply({ include_inactive: false }),
    })
  if (onlyUnread.value)
    tags.push({
      label: t('未读', 'Unread'),
      clear: () => {
        apply({}, false)
      },
    })
  return tags
})
const mismatch = computed(
  () => problem.value instanceof CatalogFailure && problem.value.code === 'SNAPSHOT_MISMATCH',
)
const inputError = computed(() =>
  problem.value instanceof CatalogFailure &&
  ['INVALID_QUERY', 'NOT_FOUND', 'AMBIGUOUS_ID'].includes(problem.value.code)
    ? problem.value
    : null,
)
const sole = computed(
  () =>
    result.value?.total === 1 &&
    !active.value.length &&
    !problem.value &&
    (!split.value || paperPosition.value === 0),
)
const showRail = computed(
  () =>
    !split.value &&
    wide.value &&
    !folded.value &&
    !sole.value &&
    result.value &&
    (result.value.total || active.value.length) &&
    !inputError.value,
)
const phrase = computed(() => searchInput(q.value.q, q.value.explore))
const editing = computed(
  () =>
    !!q.value.q &&
    (queryDraft.value.text.trim() !== phrase.value.text ||
      queryDraft.value.field !== phrase.value.field),
)
// A broader search is an explicit choice. Never reinterpret filters or operators.
const canExplore = computed(() => {
  const { field, text } = queryDraft.value
  const invalid = inputError.value?.code === 'INVALID_QUERY'
  if (field || (!invalid && (editing.value || text.trim() !== q.value.q))) return false
  try {
    return localCore()?.scalar<boolean>({
      op: 'can_explore',
      query: { ...q.value, q: text.trim() },
    })
  } catch {
    // Invalid input (e.g. over the query length limit) stays editable.
    return false
  }
})
function explore() {
  if (canExplore.value) apply({ q: queryDraft.value.text.trim(), explore: true })
}
const titleAlternative = computed(() =>
  !q.value.explore &&
  result.value?.scope.records &&
  !result.value.scope.abstracts &&
  /^abstract:(?:"[^"]+"|[^\s"]+)$/u.test(q.value.q)
    ? q.value.q.replace(/^abstract:/u, 'title:')
    : '',
)
const noMatch = computed(() => {
  if (result.value?.warnings.includes('OUTSIDE_SCOPE'))
    return t(
      '目录里有这篇论文。移除筛选即可查看。',
      'This paper is in the catalog. Remove the filters to see it.',
    )
  if (titleAlternative.value)
    return t(
      '此范围仅收录书目信息。可保留筛选改查题名，或在全库查摘要。',
      'Only bibliographic details are available here. Search titles in this scope or abstracts across the catalog.',
    )
  if (/\p{Script=Han}/u.test(q.value.q))
    return t(
      '目录按原文检索。试试英文术语、论文原题或 DOI。',
      'Search uses source text. Try the original title, an English term or a DOI.',
    )
  if (q.value.explore && !result.value?.terms?.length)
    return t(
      '目录中没有这些词。请核对拼写或换用原文中的术语。',
      'These terms are absent from the catalog. Check the spelling or try terms from the original paper.',
    )
  if (phrase.value.field && !q.value.explore)
    return t(
      '所选字段需按顺序匹配连续的词。可以缩短片段，或改用综合检索。',
      'Words must appear together in this field. Shorten the phrase or search all fields.',
    )
  if (active.value.length)
    return t(
      '可以保留检索词，在全部会议和年份中重新查找。',
      'Keep the query and try it across all conferences and years.',
    )
  return t(
    '检查拼写，或保留一两个有辨识度的英文词。也可以直接粘贴题名或 DOI。',
    'Check the spelling or try fewer terms. You can also paste the title or DOI.',
  )
})
function searchAllFields() {
  apply({ q: `"${phrase.value.text}"` })
}
function editQuery() {
  const input = document.querySelector<HTMLInputElement>('#query')
  input?.focus()
  input?.select()
}
function restoreQuery() {
  resetInput(q.value.q, q.value.explore)
  document.querySelector<HTMLInputElement>('#query')?.focus()
}
function changeSort(e: Event) {
  apply({ sort: (e.target as HTMLSelectElement).value as Sort })
}
function perPage(e: Event) {
  if (!result.value) return
  const select = e.target as HTMLSelectElement
  const length = Number(select.value)
  select.value = String(result.value.limit)
  turn(Math.floor(result.value.offset / length) + 1, length)
}
function clear() {
  search({ q: q.value.q, explore: q.value.explore, sort: q.value.sort })
}
function filter() {
  if (!wide.value || split.value || sole.value) sheet.value = 'filters'
  else folded.value = false
}
function save() {
  void rememberQuery(q.value, info.value!.snapshot, !saved.value)
}
</script>
<template>
  <div class="search-work" :class="{ withrail: showRail, sole }">
    <aside
      class="rail scroll"
      v-if="showRail"
      :inert="restoringSearch"
      :aria-label="t('筛选结果', 'Refine results')"
    >
      <Filters @collapse="folded = true" />
    </aside>
    <div class="results-pane">
      <div class="query-bar" :class="{ 'app-top': small }">
        <SearchField
          :class="{ submitted: result && !editing && !!q.q && !problem }"
          :busy="busy"
          @submit="submit"
          @cancel="stopSearch"
        />
        <div
          v-if="result && !inputError && ((!small && !split && result.total) || editing)"
          class="query-actions"
          :inert="busy"
        >
          <button v-if="editing" class="showing-query text" :title="q.q" @click="restoreQuery">
            <Undo2 />
            {{ t('还原检索', 'Restore search') }}
            <bdi>{{ q.q }}</bdi>
          </button>
          <template v-if="!small && !split && result.total">
            <button
              class="text"
              :class="{ on: saved }"
              :title="saved ? t('取消保存检索', 'Unpin search') : t('保存检索', 'Save search')"
              :aria-label="t('保存检索', 'Save search')"
              :aria-pressed="!!saved"
              @click="save"
            >
              <SearchCheck v-if="saved" />
              <BookmarkPlus v-else />
              <span>{{ saved ? t('已保存', 'Saved') : t('保存检索', 'Save search') }}</span>
            </button>
            <button
              class="text"
              :disabled="busy || !!problem"
              :title="t('分享检索', 'Share search')"
              :aria-label="t('分享检索', 'Share search')"
              @click="sheet = 'share'"
            >
              <Link2 />
              <span>{{ t('分享', 'Share') }}</span>
            </button>
            <button
              class="text"
              :disabled="busy || !!problem"
              :aria-label="t('导出结果', 'Export results')"
              :title="t('导出结果', 'Export results')"
              @click="sheet = 'export'"
            >
              <Download />
              <span>{{ t('导出', 'Export') }}</span>
            </button>
          </template>
        </div>
        <HeaderActions v-if="small" />
      </div>
      <div class="results-scroll scroll" :aria-busy="busy">
        <span class="sr" role="status">{{ !busy && result ? papers(result.total) : '' }}</span>
        <section class="result-area">
          <header class="results-head">
            <div class="leader">
              <h1 tabindex="-1" id="view-title">
                <template v-if="result && !inputError">
                  {{ papers(result.total) + (split ? '' : t('论文', '')) }}
                </template>
                <template v-else>{{ t('论文检索', 'Search papers') }}</template>
              </h1>
              <div class="result-summary" :inert="restoringSearch">
                <div v-if="active.length && !inputError" class="criteria">
                  <button
                    v-for="(tag, k) in active"
                    :key="tag.label + k"
                    :aria-label="t('移除 ', 'Remove ') + tag.label"
                    @click="tag.clear"
                  >
                    {{ tag.label }}
                    <X />
                  </button>
                  <button v-if="active.length > 1" class="clear" @click="clear">
                    {{ t('清除筛选', 'Clear filters') }}
                  </button>
                </div>

                <button
                  class="scope-info"
                  v-if="result && !inputError"
                  :title="scopeSummary"
                  :aria-label="scopeSummary"
                  @click="sheet = 'sources'"
                >
                  <span>{{ scopeSummary }}</span>
                  <Info />
                </button>
              </div>
              <div v-if="result && !inputError && result.total" class="result-tools" :inert="busy">
                <button
                  v-if="!showRail"
                  data-action="filters"
                  class="text"
                  :aria-expanded="!!showRail || sheet === 'filters'"
                  @click="filter"
                >
                  <SlidersHorizontal />
                  {{ t('筛选', 'Filter') }}
                </button>
                <label v-if="result.total > 1" class="select-wrap">
                  <select
                    :value="!result.rankable && q.sort === 'relevance' ? 'year' : q.sort"
                    @change="changeSort"
                    :aria-label="t('结果排序', 'Sort results')"
                  >
                    <option v-for="entry in sortOptions" :key="entry.key" :value="entry.key">
                      {{ entry.label }}
                    </option>
                  </select>
                  <ChevronDown />
                </label>
                <button
                  v-if="small || split"
                  class="icon"
                  :aria-label="t('结果操作', 'Result actions')"
                  @click="sheet = 'result'"
                >
                  <Ellipsis />
                </button>
                <button
                  v-else-if="!sole"
                  class="icon"
                  data-action="density"
                  :title="
                    density === 'regular'
                      ? t('紧凑列表', 'Compact list')
                      : t('显示摘要', 'Show snippets')
                  "
                  :aria-label="t('紧凑列表', 'Compact list')"
                  :aria-pressed="density === 'compact'"
                  @click="density = density === 'regular' ? 'compact' : 'regular'"
                >
                  <List v-if="density === 'regular'" />
                  <Rows3 v-else />
                </button>
              </div>
            </div>

            <div v-if="result?.expansions && !inputError" class="expanded-terms">
              <span v-for="(phrase, short) in result.expansions" :key="short" dir="ltr">
                <bdi>{{ short.toUpperCase() }}</bdi>
                → {{ phrase }}
              </span>
            </div>
            <details v-if="result?.terms?.length && !inputError" class="topic-info">
              <summary>
                {{ t('主题探索 · 允许部分匹配', 'Explore · partial matches') }} ·
                {{
                  t(
                    result.terms.length + ' 个检索词',
                    result.terms.length === 1 ? '1 search term' : result.terms.length + ' search terms',
                  )
                }}
                <template v-if="result.unmatched?.length">
                  · {{ t(result.unmatched.length + ' 个未收录', result.unmatched.length + ' absent') }}
                </template>
              </summary>
              <p v-if="small" class="topic-query" dir="auto">{{ result.query.q }}</p>
              <p dir="auto">{{ result.terms.join(' · ') }}</p>
              <p v-if="result.unmatched?.length">
                {{ t('目录中未找到', 'Absent from the catalog') }} ·
                <bdi>{{ result.unmatched.join(' · ') }}</bdi>
              </p>
            </details>
            <p
              v-if="result?.total === 1 && !split && !busy && !problem && !onlyUnread && canExplore"
              class="hint"
            >
              <button class="text link" @click="explore">
                <Compass aria-hidden="true" />
                {{ t('按主题探索', 'Explore this topic') }}
              </button>
              {{ t('允许部分关键词匹配', 'Allow partial keyword matches') }}
            </p>
            <p v-if="onlyUnread && result && !inputError" class="hint">
              {{
                t('本机未读筛选 · 公开检索 ', 'Unread on this device · Public result ') +
                papers(result.publicTotal)
              }}
            </p>
          </header>
          <div v-if="busy && !result" class="blank" aria-hidden="true">
            <p>{{ t('正在检索…', 'Searching…') }}</p>
          </div>
          <div v-if="inputError" class="blank" role="alert">
            <SearchX />
            <h2>
              {{
                inputError.code === 'NOT_FOUND'
                  ? t('未找到对应论文', 'Paper not found')
                  : inputError.code === 'AMBIGUOUS_ID'
                    ? t('请指定具体论文', 'Choose a specific paper')
                    : t('请修改检索条件', 'Check your query')
              }}
            </h2>
            <p>{{ issue(inputError) }}</p>
            <div class="row">
              <button
                v-if="canExplore && inputError.code === 'INVALID_QUERY'"
                class="button primary"
                @click="explore"
              >
                {{ t('按主题探索', 'Explore this topic') }}
              </button>
              <button class="button" @click="editQuery">{{ t('修改检索词', 'Edit query') }}</button>
              <button class="text" @click="sheet = 'help'">{{ t('检索帮助', 'Search help') }}</button>
            </div>
          </div>
          <div v-else-if="problem" class="blank" role="alert">
            <h2 v-if="mismatch">{{ t('链接来自另一版目录', 'This link uses a different catalog') }}</h2>
            <h2 v-else>
              {{
                result
                  ? t('检索未完成，仍显示上次结果', 'Previous results shown')
                  : t('暂时无法显示结果', 'Results unavailable')
              }}
            </h2>
            <p>{{ issue(problem) }}</p>
            <div class="row">
              <button class="button" :class="{ primary: mismatch }" @click="retry">
                {{ mismatch ? t('在当前目录重新检索', 'Run in this catalog') : t('重试', 'Retry') }}
              </button>
              <button v-if="!mismatch" class="text" @click="sheet = 'help'">
                {{ t('检索帮助', 'Search help') }}
              </button>
            </div>
          </div>
          <template v-if="result && !inputError">
            <div v-if="!result.total && !busy && !problem" class="blank">
              <SearchX />
              <h2>
                {{
                  result.warnings.includes('OUTSIDE_SCOPE')
                    ? t('这篇论文在当前范围之外', 'Paper outside this scope')
                    : titleAlternative
                      ? t('当前范围没有可检索的摘要', 'No searchable abstracts in this scope')
                      : t('没有匹配的论文', 'No matching papers')
                }}
              </h2>
              <p v-if="phrase.text" class="empty-term" dir="auto">{{ phrase.text }}</p>
              <p>{{ noMatch }}</p>
              <div class="row">
                <button
                  v-if="titleAlternative"
                  class="button primary"
                  @click="apply({ q: titleAlternative })"
                >
                  {{ t('改查题名', 'Search titles') }}
                </button>
                <button
                  v-if="active.length"
                  class="button"
                  :class="{ primary: !titleAlternative }"
                  @click="clear"
                >
                  {{
                    titleAlternative
                      ? t('全库查摘要', 'Search all abstracts')
                      : t('移除筛选后重搜', 'Search without filters')
                  }}
                </button>
                <button v-else-if="phrase.field && !q.explore" class="button" @click="searchAllFields">
                  {{ t('改用综合检索', 'Search all fields') }}
                </button>
                <button v-else-if="!canExplore" class="button" @click="editQuery">
                  {{ t('修改检索词', 'Edit query') }}
                </button>
                <button v-if="canExplore" class="button primary" @click="explore">
                  {{ t('按主题探索', 'Explore this topic') }}
                </button>
                <button
                  v-if="active.length || (phrase.field && !q.explore) || canExplore"
                  class="text"
                  @click="editQuery"
                >
                  {{ t('修改检索词', 'Edit query') }}
                </button>
                <button v-else class="text" @click="sheet = 'help'">
                  {{ t('查看检索语法', 'Search syntax') }}
                </button>
              </div>
            </div>
            <div class="papers" :inert="busy">
              <PaperRow
                v-for="hit in result.hits"
                :key="hit.card.id"
                :sole="sole"
                :q="result.query"
                :hit="hit"
              />
            </div>
            <nav
              v-if="result.total > 10"
              class="pager"
              :inert="busy"
              :aria-label="t('结果翻页', 'Pagination')"
            >
              <label class="select-wrap">
                <select :value="result.limit" :aria-label="t('每页数量', 'Page size')" @change="perPage">
                  <option v-for="n in pageSizes" :key="n" :value="n">
                    {{ n }}{{ t(' 篇 / 页', ' per page') }}
                  </option>
                </select>
                <ChevronDown />
              </label>
              <div v-if="pages > 1" class="row">
                <button
                  class="icon"
                  :disabled="pageNumber <= 1 || busy"
                  :aria-label="t('上一页', 'Previous page')"
                  @click="turn(pageNumber - 1)"
                >
                  <ChevronLeft />
                </button>
                <span aria-current="page">{{ pageNumber }} / {{ pages }}</span>
                <button
                  class="icon"
                  :disabled="pageNumber >= pages || busy"
                  :aria-label="t('下一页', 'Next page')"
                  @click="turn(pageNumber + 1)"
                >
                  <ChevronRight />
                </button>
              </div>
            </nav>
          </template>
        </section>
      </div>
    </div>
  </div>
</template>
