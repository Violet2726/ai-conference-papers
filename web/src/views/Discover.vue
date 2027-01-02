<script setup lang="ts">
import PaperText from '../ui/PaperText.vue'
import PdfLinks from '../translation/PdfLinks.vue'
import { lastCopy } from '../../../contracts/position.ts'
import { cloudJobs, connection, uploads } from '../translation/client.ts'
import { computed, ref, watch, nextTick } from 'vue'
import {
  ChevronRight,
  ArrowRight,
  ChevronDown,
  Clock3,
  ListChecks,
  NotebookPen,
  Bookmark,
  Info,
  X,
  Compass,
  CircleHelp,
} from '@lucide/vue'
import { removeQuery, searches, recent } from '../library/library.ts'
import {
  info,
  librarySection,
  libraryTerm,
  queryDraft,
  sheet,
  search,
  busy,
  stopSearch,
  go,
  submit,
  catalogYears as years,
  catalogPeriod,
} from '../workspace.ts'
import { count, papers, t, recordVisits, small, statusLabel } from '../ui/preferences.ts'
import { describeQuery, conferences as rows, editionCount } from '../ui/criteria.ts'
import { searchText } from '../ui/search.ts'
import { searchPath } from '../data/exchange.ts'
import { emptyQuery } from '../../../contracts/query.ts'
import EditionMatrix from '../ui/EditionMatrix.vue'
import SearchField from '../ui/SearchField.vue'
const props = defineProps<{ browse: boolean }>()
const catalogLink = computed(() => searchPath(info.value!.snapshot, emptyQuery()).slice(1))
const all = computed(() => info.value!.editions)
const directoryState = history.state?.directory
const mode = ref<'records' | 'abstract'>(directoryState?.metric === 'abstract' ? 'abstract' : 'records')
const abstracts = computed(() => props.browse && mode.value === 'abstract')
const picks = ref<string[]>()
if (props.browse && Array.isArray(directoryState?.editions)) {
  picks.value = all.value
    .map((e) => e.key)
    .filter((key) => directoryState.editions.includes(key))
    .sort()
}
const summaries = computed(() => all.value.reduce((n, e) => n + e.coverage.abstract, 0))
const lastQueries = computed(() =>
  recordVisits.value === 'enabled'
    ? searches.value
        .filter((s) => s.snapshot === info.value?.snapshot)
        .slice(0, 3)
        .map((s) => ({ ...s, ...describeQuery(s.query) }))
    : [],
)
const lastPapers = computed(() =>
  recordVisits.value === 'enabled'
    ? recent.value
        .filter((r) => r.snapshot === info.value?.snapshot)
        .slice(0, 3)
        .map((paper) => ({
          paper,
          copy: connection.value?.cloud
            ? lastCopy(cloudJobs.value, paper.card.id, paper.pdfPosition, uploads.value)
            : undefined,
        }))
    : [],
)
function readingHistory() {
  libraryTerm.value = ''
  librarySection.value = 'recent'
  go('library')
}
function resume(paper: (typeof recent.value)[number]) {
  const from = searches.value.find((s) => s.id === paper.searchId && s.snapshot === paper.snapshot)
  void search(from?.query ?? { q: paper.card.id }, { anchor: paper.card.id })
}
const filterYear = ref<number>(years.value.includes(directoryState?.year) ? directoryState.year : 0)
const directory = computed(() =>
  rows.value.flatMap((row) => {
    const year = row.years.find((e) => e?.year === filterYear.value)
    if (filterYear.value && !year) return []
    return [{ ...row, year, n: year ? year.records : row.total }]
  }),
)
const largest = computed(() => Math.max(1, ...directory.value.map((row) => row.n)))
const suggestions = computed(() => {
  const demo = info.value?.synthetic
  switch (queryDraft.value.field) {
    case 'title':
      return demo ? ['C# retrieval', 'RAG survey'] : ['Segment Anything', 'Visual Instruction Tuning']
    case 'author':
      return demo ? ['Wei Li', 'Ziwei Liu'] : ['Kaiming He', 'Fei-Fei Li']
    case 'abstract':
      return demo ? ['Augmented generation'] : ['human feedback', 'out of distribution']
    case 'explore':
      return [
        demo ? 'How does retrieval improve generation?' : 'How can we detect hallucinations in RAG?',
      ]
    default:
      return demo
        ? ['RAG', 'C++']
        : [small.value ? 'RAG' : 'Retrieval-Augmented Generation', 'Diffusion']
  }
})
function runExample(text: string) {
  const draft = queryDraft.value
  draft.text = text
  draft.wholePaste = ''
  submit(searchText(draft.field, text))
}
function toggleExplore() {
  const draft = queryDraft.value
  draft.field = draft.field === 'explore' ? '' : 'explore'
  draft.wholePaste = ''
  draft.picked = true
  document.querySelector<HTMLInputElement>('#query')?.focus()
}
const matrix = ref<HTMLElement>()
function selectEditions(enabled: boolean) {
  picks.value = enabled ? [] : undefined
  void nextTick(() =>
    matrix.value
      ?.querySelector<HTMLElement>(enabled ? '[tabindex="0"]' : '.multi')
      ?.focus({ preventScroll: true }),
  )
}
const selected = ref<number>(
  years.value.includes(directoryState?.detail) ? directoryState.detail : years.value[0]!,
)
watch([mode, filterYear, selected, picks], ([metric, year, detail, editions]) => {
  history.replaceState(
    { ...history.state, directory: { metric, year, detail, editions: editions?.slice() } },
    '',
  )
})
function openEditions(editions: string[]) {
  if (editions.length) void search({ editions, with_abstract: abstracts.value })
}
const details = computed(() =>
  rows.value.flatMap((row) =>
    row.editions
      .filter((e) => (picks.value ? picks.value.includes(e.key) : e.year === selected.value))
      .map((e) => ({ ...e, name: row.name })),
  ),
)
const totals = computed(() => {
  const records = details.value.reduce((n, e) => n + e.records, 0)
  const withAbstract = details.value.reduce((n, e) => n + e.coverage.abstract, 0)
  return (
    papers(records) +
    ' · ' +
    (records === withAbstract
      ? t('均含摘要', 'all with abstracts')
      : count(withAbstract) + t(' 篇含摘要', ' with abstracts'))
  )
})
const selectedRecords = computed(() =>
  details.value.reduce((n, e) => n + (abstracts.value ? e.coverage.abstract : e.records), 0),
)
watch(abstracts, (on) => {
  if (on && picks.value)
    picks.value = picks.value.filter((key) =>
      all.value.some((e) => e.key === key && e.coverage.abstract),
    )
})
function removeEdition(key: string) {
  if (picks.value) picks.value = picks.value.filter((k) => k !== key)
}
</script>
<template>
  <div class="discover scroll" :class="{ browse }">
    <div class="discovery-content">
      <header :class="browse ? 'page-heading' : 'intro'">
        <div :class="{ 'intro-copy': !browse }">
          <h1 id="view-title" tabindex="-1">
            {{
              browse ? t('会议浏览', 'Conferences') : t('查找 AI 会议论文', 'Find AI conference papers')
            }}
          </h1>
          <p class="scope-line">
            <span>{{ catalogPeriod }}</span>
            <span v-if="browse">{{ editionCount(all.length) }}</span>
            <span v-else>
              {{ count(rows.length) }}
              {{ t('个会议', rows.length === 1 ? 'conference' : 'conferences') }}
            </span>
            <span>
              <a class="all-papers" :href="catalogLink" @click.exact.prevent="search({})">
                {{ t('全部 ' + papers(info!.records) + '论文', 'All ' + papers(info!.records)) }}
                <ArrowRight />
              </a>
            </span>
            <span v-if="browse">{{ count(summaries) }} {{ t('篇含摘要', 'with abstracts') }}</span>
          </p>
        </div>
        <button v-if="browse" class="button" @click="sheet = 'sources'">
          <Info />
          {{ t('数据来源', 'Sources') }}
        </button>
        <template v-else>
          <SearchField hero :busy="busy" @submit="submit" @cancel="stopSearch" />
          <div class="suggestions" :class="{ scoped: queryDraft.field }">
            <div>
              <span>{{ t('示例', 'Try') }}</span>
              <button v-for="item in suggestions" :key="item" @click="runExample(item)">
                {{ item }}
              </button>
            </div>
            <button
              class="mode-link"
              :aria-pressed="queryDraft.field === 'explore'"
              @click="toggleExplore"
            >
              <Compass />
              {{ t('主题探索', 'Explore topics') }}
            </button>
            <button class="text" :aria-label="t('检索帮助', 'Search tips')" @click="sheet = 'help'">
              <CircleHelp />
              <span>{{ t('检索帮助', 'Search tips') }}</span>
            </button>
          </div>
        </template>
      </header>
      <template v-if="!browse">
        <section v-if="lastPapers.length || lastQueries.length" class="continue">
          <section v-if="lastPapers.length">
            <header class="section-heading">
              <h2>{{ t('继续阅读', 'Continue reading') }}</h2>
              <button
                class="text"
                :aria-label="t('查看全部阅读记录', 'View all recently read papers')"
                @click="readingHistory"
              >
                {{ t('查看全部', 'View all') }}
                <ChevronRight />
              </button>
            </header>
            <div
              v-for="({ paper, copy }, index) in lastPapers"
              :key="paper.card.id"
              class="resume-row"
              :class="{ resume: !index }"
            >
              <button class="reading-link" @click="resume(paper)">
                <span class="resume-venue">
                  {{ paper.card.venue }}
                  <small>{{ paper.card.year }}</small>
                </span>
                <strong lang="en"><PaperText :text="paper.card.title" math /></strong>
                <span class="resume-end">
                  <template v-if="paper.note">
                    <NotebookPen />
                    <span class="sr">{{ t('有笔记', 'Has notes') }}</span>
                  </template>
                  <ArrowRight />
                </span>
              </button>
              <div v-if="copy" class="resume-file">
                <PdfLinks :task="copy.task" :card="paper.card" :resume="copy" />
              </div>
            </div>
          </section>
          <section v-if="lastQueries.length" class="search-history">
            <header class="section-heading">
              <h2>{{ t('最近检索', 'Recent searches') }}</h2>
              <button
                class="text"
                :aria-label="t('查看全部检索记录', 'View all searches')"
                @click="sheet = 'saved'"
              >
                {{ t('查看全部', 'View all') }}
                <ChevronRight />
              </button>
            </header>
            <div class="recent-query">
              <div v-for="q in lastQueries" :key="q.id">
                <button
                  :title="[q.main, q.detail].filter(Boolean).join(' · ')"
                  @click="search(q.query, { remember: true })"
                >
                  <Bookmark v-if="q.pinned" />
                  <Clock3 v-else />
                  <span v-if="q.pinned" class="sr">{{ t('已保存', 'Saved') }}</span>
                  <span>
                    <bdi>{{ q.main }}</bdi>
                  </span>
                  <small v-if="q.detail">{{ q.detail }}</small>
                </button>
                <button
                  v-if="!q.pinned"
                  :aria-label="
                    t('删除记录 ', 'Remove search ') + [q.main, q.detail].filter(Boolean).join(' · ')
                  "
                  @click="removeQuery(q.id)"
                >
                  <X />
                </button>
              </div>
            </div>
          </section>
        </section>
        <section class="directory">
          <header class="section-heading">
            <h2>{{ t('浏览会议', 'Browse conferences') }}</h2>
            <div class="years" role="group" :aria-label="t('浏览年份', 'Browse year')">
              <button
                v-for="y in [0, ...years]"
                :key="y"
                :aria-pressed="filterYear === y"
                @click="filterYear = y"
              >
                {{ y || t('全部', 'All') }}
              </button>
            </div>
          </header>
          <div class="venue-index">
            <button
              class="venue-line"
              v-for="row in directory"
              :key="row.slug"
              :data-conference="row.slug"
              @click="row.year ? openEditions([row.year.key]) : search({ venues: [row.slug] })"
            >
              <span class="venue-content">
                <strong>
                  {{ row.venue }}
                  <span v-if="filterYear" class="sr">{{ filterYear }}</span>
                </strong>
                <span class="venue-long" lang="en">{{ row.name }}</span>
              </span>
              <span class="paper-count">
                <span class="volume" aria-hidden="true">
                  <i :style="{ width: (100 * row.n) / largest + '%' }"></i>
                </span>
                {{ count(row.n) }}{{ t(' 篇', '') }}
              </span>
              <ChevronRight />
            </button>
            <button class="venue-line all-venues" @click="go('venues')">
              {{ t('查看完整收录情况', 'Explore catalog coverage') }}
              <ChevronRight />
            </button>
          </div>
        </section>
      </template>
      <section v-else class="catalog-matrix" :inert="busy">
        <div class="matrix-summary" ref="matrix" @keydown.esc="picks && selectEditions(false)">
          <header class="section-heading scope-header">
            <h2>{{ t('收录情况', 'Coverage') }}</h2>
            <label class="select-wrap">
              <select v-model="mode" :aria-label="t('统计内容', 'Metric')">
                <option value="records">{{ t('论文总数', 'Paper count') }}</option>
                <option value="abstract">{{ t('有摘要的论文', 'With abstracts') }}</option>
              </select>
              <ChevronDown />
            </label>
            <button class="button multi" :aria-pressed="!!picks" @click="selectEditions(!picks)">
              <X v-if="picks" />
              <ListChecks v-else />
              {{ picks ? t('取消', 'Cancel') : t('多选届次', 'Select') }}
            </button>
          </header>
          <p class="explain">
            {{
              picks
                ? t(
                    '点会议或年份可选择整行或整列。',
                    'Choose a venue or year to select a row or column.',
                  )
                : t(
                    '点数量、会议或年份查看论文。横线表示该届未收录。',
                    'Open a count, venue or year to see papers. A dash means no edition is listed.',
                  )
            }}
          </p>
          <EditionMatrix v-model="picks" :abstracts="abstracts" />
          <div v-if="picks" class="scope-submit">
            <span role="status">
              {{ t('已选 ', '') + editionCount(picks.length) }}
              <span v-if="picks.length" class="selected-size">{{ papers(selectedRecords) }}</span>
            </span>
            <button
              class="button primary"
              :disabled="!picks.length || busy"
              @click="openEditions(picks)"
            >
              {{ t('查看论文', 'View papers') }}
              <ArrowRight />
            </button>
          </div>
        </div>
        <section class="editions">
          <header class="section-heading">
            <h2>{{ picks ? t('已选届次', 'Selected editions') : t('届次详情', 'Edition details') }}</h2>
            <label v-if="!picks" class="select-wrap">
              <select v-model="selected" :aria-label="t('年份', 'Year')">
                <option v-for="y in years" :key="y" :value="y">{{ y }}</option>
              </select>
              <ChevronDown />
            </label>
          </header>
          <p v-if="details.length" class="explain">{{ totals }}</p>
          <p v-else class="explain">
            {{ t('选择的届次会列在这里。', 'Select editions in the table to review them here.') }}
          </p>
          <div v-for="e in details" :key="e.key" class="edition-info">
            <div>
              <strong v-if="picks">{{ e.venue }} {{ e.year }}</strong>
              <button
                v-else
                class="link"
                :disabled="abstracts && !e.coverage.abstract"
                @click="openEditions([e.key])"
              >
                {{ e.venue }} {{ e.year }}
              </button>
              <small v-if="e.status !== 'published'" class="edition-status">
                {{ statusLabel(e.status) }}
              </small>
              <p lang="en">{{ e.name }}</p>
              <small v-if="Object.keys(e.tracks).length > 1">
                {{ Object.keys(e.tracks).join(' · ') }}
              </small>
            </div>
            <div>
              <span>{{ papers(abstracts ? e.coverage.abstract : e.records) }}</span>
              <small v-if="e.coverage.abstract !== e.records">
                {{
                  abstracts
                    ? t('共 ', 'Of ') + papers(e.records)
                    : count(e.coverage.abstract) + t(' 篇含摘要', ' with abstracts')
                }}
              </small>
              <small v-if="e.observed_on !== info!.observed_on">
                {{ t('核验于', 'Checked') }} {{ e.observed_on }}
              </small>
            </div>
            <button
              v-if="picks"
              class="icon mini"
              :aria-label="t('移除 ', 'Remove ') + e.venue + ' ' + e.year"
              @click="removeEdition(e.key)"
            >
              <X />
            </button>
          </div>
          <p v-if="details.length" class="edition-date">
            {{ t('核验于 ', 'Checked ') }}{{ info!.observed_on }}
            <template v-if="details.some((e) => e.observed_on !== info!.observed_on)">
              {{ t('，另注日期的除外', ' unless noted above') }}
            </template>
          </p>
        </section>
      </section>
      <footer class="subtle-foot">
        <button v-if="!browse" @click="sheet = 'sources'">
          {{ t('数据来源', 'Sources') }}
          <Info />
        </button>
        <span>{{ t('更新于', 'Updated') }} {{ info!.observed_on }}</span>
        <button @click="sheet = 'backup'">{{ t('本机数据与隐私', 'Local data & privacy') }}</button>
      </footer>
    </div>
  </div>
</template>
