<script setup lang="ts">
import PaperText from '../ui/PaperText.vue'
import { computed, ref, watch } from 'vue'
import {
  ChevronRight,
  ArrowRight,
  ChevronDown,
  Clock3,
  Info,
  X,
  Compass,
  Search,
  CircleHelp,
} from '@lucide/vue'
import type { Edition } from '../data/types.ts'
import { removeQuery, searches, recent } from '../library/library.ts'
import {
  info,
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
import { count, papers, t, recordVisits, small } from '../ui/preferences.ts'
import { describeQuery } from '../ui/criteria.ts'
import { searchText } from '../ui/search.ts'
import SearchField from '../ui/SearchField.vue'
const props = defineProps<{ browse: boolean }>()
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
const all = computed(() => info.value!.editions)
const directoryState = history.state?.directory
const mode = ref<'records' | 'abstract'>(directoryState?.metric === 'abstract' ? 'abstract' : 'records')
const field = (e: Edition) =>
  props.browse && mode.value === 'abstract' ? e.coverage.abstract : e.records
const rows = computed(() => {
  const groups = new Map<string, Edition[]>()
  for (const e of all.value) {
    if (!groups.has(e.venue)) groups.set(e.venue, [])
    groups.get(e.venue)!.push(e)
  }
  return [...groups.entries()]
    .map(([venue, ed]) => ({
      venue,
      slug: ed[0]!.key.split('/')[0]!,
      years: years.value.map((y) => ed.find((e) => e.year === y)),
      total: ed.reduce((n, e) => n + field(e), 0),
    }))
    .sort((a, b) => a.slug.localeCompare(b.slug))
})
const summaries = computed(() => all.value.reduce((n, e) => n + e.coverage.abstract, 0))
const lastQueries = computed(() =>
  recordVisits.value === 'enabled'
    ? searches.value
        .filter((s) => s.snapshot === info.value?.snapshot)
        .slice(0, 3)
        .map((s) => ({ ...s, ...describeQuery(s.query) }))
    : [],
)
const lastPaper = computed(() =>
  recordVisits.value === 'enabled'
    ? recent.value.find((r) => r.snapshot === info.value?.snapshot)
    : undefined,
)
const resumeQuery = computed(() => {
  const paper = lastPaper.value
  if (!paper) return
  const from = searches.value.find((s) => s.id === paper.searchId && s.snapshot === paper.snapshot)
  return from?.query ?? { q: paper.card.id }
})
const filterYear = ref<number>(years.value.includes(directoryState?.year) ? directoryState.year : 0)
const directory = computed(() =>
  rows.value.flatMap((row) => {
    const year = row.years.find((e) => e?.year === filterYear.value)
    if (filterYear.value && !year) return []
    return [{ ...row, year, n: year ? year.records : row.total }]
  }),
)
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
const selected = ref(years.value.includes(directoryState?.detail) ? String(directoryState.detail) : '')
watch([mode, filterYear, selected], ([metric, year, detail]) => {
  history.replaceState({ ...history.state, directory: { metric, year, detail: Number(detail) } }, '')
})
function viewEdition(e: Edition, onlyAbstracts = false) {
  void search({ editions: [e.key], with_abstract: onlyAbstracts })
}
const chartYear = computed(() => Number(selected.value) || years.value[0]!)
</script>
<template>
  <div class="discover scroll" :class="{ browse }">
    <div class="discovery-content">
      <section v-if="!browse" class="intro">
        <div class="intro-copy">
          <h1 id="view-title" tabindex="-1">{{ t('查找 AI 会议论文', 'Find AI conference papers') }}</h1>
          <p class="scope-line">
            <span>{{ catalogPeriod }}</span>
            <span>
              {{ count(rows.length) }}
              {{ t('个会议', rows.length === 1 ? 'conference' : 'conferences') }}
            </span>
            <span>{{ papers(info!.records) }}{{ t('论文', '') }}</span>
          </p>
        </div>
        <SearchField hero :busy="busy" @submit="submit" @cancel="stopSearch" />
        <div class="suggestions" :class="{ scoped: queryDraft.field }">
          <button class="mode-link" @click="toggleExplore">
            <Search v-if="queryDraft.field === 'explore'" />
            <Compass v-else />
            {{
              queryDraft.field === 'explore'
                ? t('综合检索', 'All fields')
                : t('主题探索', 'Explore topics')
            }}
          </button>
          <div>
            <button v-for="item in suggestions" :key="item" @click="runExample(item)">{{ item }}</button>
          </div>
          <button class="text" @click="sheet = 'help'">
            <CircleHelp />
            {{ t('检索语法', 'Search tips') }}
          </button>
        </div>
      </section>
      <header v-else class="page-heading">
        <div>
          <h1 id="view-title" tabindex="-1">{{ t('会议浏览', 'Conferences') }}</h1>
          <p>
            {{ catalogPeriod }} · {{ all.length }} {{ t('届', 'editions') }} · {{ count(summaries) }}
            {{ t('篇含摘要', 'available abstracts') }}
          </p>
        </div>
        <button class="button" @click="sheet = 'sources'">
          <Info />
          {{ t('数据来源', 'Sources') }}
        </button>
      </header>
      <section v-if="!browse && (lastPaper || lastQueries.length)" class="continue">
        <header class="section-heading">
          <h2>{{ t('最近查看', 'Recent activity') }}</h2>
          <button class="text" @click="sheet = 'saved'">
            {{ t('全部记录', 'History') }}
            <ChevronRight />
          </button>
        </header>
        <button
          v-if="lastPaper"
          class="resume"
          @click="search(resumeQuery!, { anchor: lastPaper.card.id })"
        >
          <span class="sr">{{ t('继续阅读', 'Continue reading') }}</span>
          <span class="resume-venue">
            {{ lastPaper.card.venue }}
            <small>{{ lastPaper.card.year }}</small>
          </span>
          <strong lang="en"><PaperText :text="lastPaper.card.title" math /></strong>
          <ArrowRight />
        </button>
        <div v-if="lastQueries.length" class="recent-query">
          <div v-for="q in lastQueries" :key="q.id">
            <button
              :title="[q.main, q.detail].filter(Boolean).join(' · ')"
              @click="search(q.query, { remember: true })"
            >
              <Clock3 />
              <span>{{ q.main }}</span>
              <small v-if="q.detail">{{ q.detail }}</small>
            </button>
            <button
              v-if="!q.pinned"
              :aria-label="t('删除记录 ', 'Remove search ') + q.main"
              @click="removeQuery(q.id)"
            >
              <X />
            </button>
          </div>
        </div>
      </section>
      <section v-if="!browse" class="directory">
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
            @click="row.year ? viewEdition(row.year) : search({ venues: [row.slug] })"
          >
            <span class="venue-content">
              <strong>
                {{ row.venue }}
                <span v-if="filterYear" class="sr">{{ filterYear }}</span>
              </strong>
              <span class="venue-long" lang="en">{{ names[row.slug] }}</span>
            </span>
            <span class="paper-count">{{ count(row.n) }}{{ t(' 篇', '') }}</span>
            <ChevronRight />
          </button>
          <button class="venue-line all-venues" @click="go('venues')">
            {{ t('查看完整收录情况', 'Explore catalog coverage') }}
            <ChevronRight />
          </button>
        </div>
      </section>
      <section v-else class="catalog-matrix">
        <div class="matrix-summary">
          <header class="section-heading">
            <h2>{{ t('收录情况', 'Coverage') }}</h2>
            <label class="select-wrap">
              <select v-model="mode" :aria-label="t('统计内容', 'Metric')">
                <option value="records">{{ t('论文总数', 'Paper count') }}</option>
                <option value="abstract">{{ t('有摘要的论文', 'With abstracts') }}</option>
              </select>
              <ChevronDown />
            </label>
          </header>
          <p class="explain">
            {{
              mode === 'abstract'
                ? t(
                    '选择会议、年份或数量，只看目录中有摘要的论文。横线表示该届未收录。',
                    'Choose a venue, year or count to see papers with abstracts. A dash marks an unlisted edition.',
                  )
                : t(
                    '选择年份或会议可查看对应论文。横线表示该届未收录。',
                    'Select a year or conference to browse its papers. A dash means no edition is listed.',
                  )
            }}
          </p>
          <div class="matrix-box">
            <table class="matrix">
              <caption class="sr">
                {{
                  mode === 'records'
                    ? t('各届会议论文数', 'Papers by conference and year')
                    : t('各届含摘要的论文数', 'Papers with abstracts by conference and year')
                }}
              </caption>
              <thead>
                <tr>
                  <th scope="col">{{ t('会议', 'Venue') }}</th>
                  <th v-for="year in years" :key="year" scope="col">
                    <button @click="search({ years: [year], with_abstract: mode === 'abstract' })">
                      {{ year }}
                    </button>
                  </th>
                  <th class="total-cell" scope="col">{{ t('合计', 'Total') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in rows" :key="row.slug">
                  <th scope="row">
                    <button
                      :title="names[row.slug]"
                      @click="search({ venues: [row.slug], with_abstract: mode === 'abstract' })"
                    >
                      {{ row.venue }}
                    </button>
                  </th>
                  <td v-for="(e, i) in row.years" :key="i">
                    <button
                      v-if="e && field(e)"
                      class="year-item"
                      :title="
                        e.venue +
                        ' ' +
                        e.year +
                        ' · ' +
                        papers(e.records) +
                        ' · ' +
                        count(e.coverage.abstract) +
                        t(' 篇含摘要', ' abstracts')
                      "
                      :aria-label="e.venue + ' ' + e.year + ' ' + papers(field(e))"
                      @click="viewEdition(e, mode === 'abstract')"
                    >
                      {{ count(field(e)) }}
                    </button>
                    <span
                      v-else-if="e"
                      class="not-held"
                      :title="
                        e.venue +
                        ' ' +
                        e.year +
                        ' · ' +
                        papers(e.records) +
                        ' · ' +
                        count(field(e)) +
                        t(' 篇含摘要', ' abstracts')
                      "
                    >
                      {{ count(field(e)) }}
                    </span>
                    <span
                      v-else
                      :title="t('该年未收录此会议', 'Edition not listed')"
                      class="not-held"
                      :aria-label="t('未收录', 'Not in catalog')"
                    >
                      —
                    </span>
                  </td>
                  <td class="total-cell">
                    <button
                      v-if="row.total"
                      :aria-label="row.venue + ' ' + t('合计 ', 'total ') + count(row.total)"
                      @click="search({ venues: [row.slug], with_abstract: mode === 'abstract' })"
                    >
                      {{ count(row.total) }}
                    </button>
                    <span v-else>{{ count(row.total) }}</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
        <section class="editions">
          <header class="section-heading">
            <h2>{{ t('会议详情', 'Edition details') }}</h2>
            <label class="select-wrap">
              <select v-model="selected" :aria-label="t('年份', 'Year')">
                <option v-for="y in years" :key="y" :value="String(y)">{{ y }}</option>
                <option hidden value="">{{ years[0] }}</option>
              </select>
              <ChevronDown />
            </label>
          </header>
          <div v-for="e in all.filter((e) => e.year === chartYear)" :key="e.key" class="edition-info">
            <div>
              <button class="link" @click="viewEdition(e)">{{ e.venue }} {{ e.year }}</button>
              <p lang="en">{{ names[e.key.split('/')[0]!] }}</p>
              <small v-if="Object.keys(e.tracks).length > 1">
                {{ Object.keys(e.tracks).join(' · ') }}
              </small>
            </div>
            <div>
              <p>
                {{ papers(e.records) }} · {{ count(e.coverage.abstract) }}
                {{ t('篇含摘要', 'abstracts') }}
              </p>
              <small>{{ t('核验于', 'Checked') }} {{ e.observed_on }}</small>
            </div>
          </div>
        </section>
      </section>
      <footer class="subtle-foot">
        <button @click="sheet = 'sources'">
          {{ t('数据来源', 'Sources') }}
          <Info />
        </button>
        <span>{{ t('更新于', 'Updated') }} {{ info!.observed_on }}</span>
        <button @click="sheet = 'settings'">{{ t('本机数据与隐私', 'Local data & privacy') }}</button>
      </footer>
    </div>
  </div>
</template>
