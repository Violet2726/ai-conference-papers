<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  SlidersHorizontal,
  Ellipsis,
  Rows3,
  List,
  Link2,
  Download,
  SearchCheck,
  BookmarkPlus,
  ChevronRight,
  ChevronLeft,
  ChevronDown,
  X,
  SearchX,
  Info,
} from '@lucide/vue'
import { facets, sorts, CatalogFailure } from '../data/types.ts'
import type { Sort } from '../data/types.ts'
import {
  info,
  route,
  result,
  busy,
  split,
  apply,
  sheet,
  onlyUnread,
  problem,
  search,
  retry,
  turn,
  size,
  stopSearch,
} from '../workspace.ts'
import { density, issue, t, papers, count, wide, small } from '../ui/preferences.ts'
import { rememberQuery, searches } from '../library/library.ts'
import PaperRow from './PaperRow.vue'
import Filters from './Filters.vue'
const folded = ref(false)
const labels = computed(() => ({
  relevance: t('相关度', 'Relevance'),
  year: t('最新优先', 'Newest'),
  oldest: t('最早优先', 'Oldest'),
  title: t('题名 A–Z', 'Title A–Z'),
}))
const pageNumber = computed(() =>
  result.value ? Math.floor(result.value.offset / result.value.limit) + 1 : 1,
)
const pages = computed(() => (result.value ? Math.ceil(result.value.total / result.value.limit) : 1))
const q = computed(() => route.value.q)
const saved = computed(() =>
  searches.value.find(
    (s) =>
      s.pinned &&
      s.snapshot === info.value?.snapshot &&
      JSON.stringify(s.query) === JSON.stringify(q.value),
  ),
)
const active = computed(() => {
  const tags: { label: string; clear: () => void }[] = []
  const actual = new Map(info.value!.editions.map((e) => [e.key.split('/')[0], e.venue]))
  for (const key of ['editions', ...facets] as const) {
    for (const v of q.value[key]) {
      let label = String(v)
      if (key === 'venues') label = actual.get(label) ?? label
      if (key === 'editions') {
        const e = info.value!.editions.find((e) => e.key === v)
        if (e) label = e.venue + ' ' + e.year
      }
      if (v === '__unknown__') label = t('未标注', 'Unspecified') + ' · ' + key
      tags.push({ label, clear: () => apply({ [key]: q.value[key].filter((i) => i !== v) }) })
    }
  }
  if (q.value.author) tags.push({ label: q.value.author, clear: () => apply({ author: '' }) })
  if (q.value.expand)
    tags.push({ label: t('缩写扩展', 'Acronyms'), clear: () => apply({ expand: false }) })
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
const showRail = computed(() => !split.value && wide.value && !folded.value && result.value)
function changeSort(e: Event) {
  apply({ sort: (e.target as HTMLSelectElement).value as Sort })
}
function perPage(e: Event) {
  size.value = Number((e.target as HTMLSelectElement).value)
  turn(1)
}
function clear() {
  search({ q: q.value.q })
}
function filter() {
  if (!wide.value || split.value) sheet.value = 'filters'
  else folded.value = !folded.value
}
function save() {
  void rememberQuery(q.value, info.value!.snapshot, !saved.value)
}
</script>
<template>
  <div class="search-work" :class="{ withrail: showRail }">
    <aside class="rail scroll" v-if="showRail" :aria-label="t('筛选结果', 'Refine results')">
      <Filters @collapse="folded = true" />
    </aside>
    <div class="results-scroll scroll" :aria-busy="busy">
      <span class="sr" role="status">
        {{ busy ? t('正在检索', 'Searching') : result ? papers(result.total) : '' }}
      </span>
      <section class="result-area">
        <header class="results-head">
          <div class="leader">
            <h1 tabindex="-1" id="view-title">
              <template v-if="result">
                {{ papers(result.total) + (split ? '' : t('论文', '')) }}
              </template>
              <template v-else>{{ t('论文检索', 'Search papers') }}</template>
            </h1>
            <div v-if="result" class="result-tools">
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
                <select :value="q.sort" @change="changeSort" :aria-label="t('结果排序', 'Sort results')">
                  <option v-for="s in sorts" :key="s" :value="s">{{ labels[s] }}</option>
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
              <template v-else>
                <button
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
                <span class="vline"></span>
                <button
                  class="icon"
                  :class="{ on: saved }"
                  :title="saved ? t('取消保存检索', 'Unpin search') : t('保存检索', 'Save search')"
                  :aria-label="t('保存检索', 'Save search')"
                  :aria-pressed="!!saved"
                  @click="save"
                >
                  <SearchCheck v-if="saved" />
                  <BookmarkPlus v-else />
                </button>
                <button
                  class="icon"
                  :disabled="busy || !!problem"
                  :title="t('分享检索', 'Share search')"
                  :aria-label="t('分享检索', 'Share search')"
                  @click="sheet = 'share'"
                >
                  <Link2 />
                </button>
                <button
                  class="icon"
                  :disabled="busy || !!problem"
                  :aria-label="t('导出结果', 'Export results')"
                  :title="t('导出结果', 'Export results')"
                  @click="sheet = 'export'"
                >
                  <Download />
                </button>
              </template>
            </div>
          </div>
          <div v-if="active.length" class="criteria">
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
          <button class="scope-info" v-if="result" @click="sheet = 'sources'">
            <span>
              {{
                q.editions.length || q.venues.length || q.years.length
                  ? t('范围内', 'In scope')
                  : t('全库', 'Catalog')
              }}
              {{ papers(result.scope.records) }}
              <template v-if="result.scope.abstracts !== result.scope.records">
                · {{ count(result.scope.abstracts) }} {{ t('篇含摘要', 'with abstracts') }}
              </template>
              <template v-if="result.warnings.includes('EXPANDED')">
                · {{ t('已扩展英文缩写', 'Expanded acronyms') }}
              </template>
            </span>
            <Info />
          </button>
          <p v-if="onlyUnread && result" class="hint">
            {{
              t('本机未读筛选 · 公开检索 ', 'Unread on this device · Public result ') +
              papers(result.publicTotal)
            }}
          </p>
        </header>
        <div v-if="busy && result" class="loading-line" role="status">
          {{ t('正在检索，仍显示上次结果', 'Searching. Previous results shown.') }}
          <button @click="stopSearch">{{ t('取消', 'Cancel') }}</button>
        </div>
        <div v-if="problem" class="blank" role="alert">
          <h2>
            {{
              result
                ? t('检索未完成，仍显示上次结果', 'Previous results shown')
                : t('暂时无法显示结果', 'Results unavailable')
            }}
          </h2>
          <p>{{ issue(problem) }}</p>
          <div class="row">
            <button v-if="mismatch" class="button primary" @click="search(q)">
              {{ t('在当前目录重新检索', 'Run in this catalog') }}
            </button>
            <button v-else class="button" @click="retry">{{ t('重试', 'Retry') }}</button>
            <button v-if="!mismatch" class="text" @click="sheet = 'help'">
              {{ t('检索帮助', 'Search help') }}
            </button>
          </div>
        </div>
        <template v-if="result">
          <div v-if="!result.total && !busy && !problem" class="blank">
            <SearchX />
            <h2>
              {{
                result.warnings.includes('OUTSIDE_SCOPE')
                  ? t('这篇论文在当前范围之外', 'Paper outside this scope')
                  : t('没有匹配的论文', 'No matching papers')
              }}
            </h2>
            <p>
              {{
                t(
                  '已查完当前范围。试试更短的英文检索词，或移除一项筛选。',
                  'Try a shorter term or remove a filter.',
                )
              }}
            </p>
            <button v-if="active.length" class="button primary" @click="clear">
              {{ t('移除筛选后重搜', 'Search without filters') }}
            </button>
            <button class="text" @click="sheet = 'help'">
              {{ t('查看检索语法', 'Search syntax') }}
            </button>
          </div>
          <div class="papers">
            <PaperRow v-for="hit in result.hits" :key="hit.card.id" :q="result.query" :hit="hit" />
          </div>
          <nav v-if="result.total > 10" class="pager" :aria-label="t('结果翻页', 'Pagination')">
            <label class="select-wrap">
              <select :value="result.limit" :aria-label="t('每页数量', 'Page size')" @change="perPage">
                <option v-for="n in [10, 20, 50]" :key="n" :value="n">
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
              <span>{{ pageNumber }} / {{ pages }}</span>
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
</template>
