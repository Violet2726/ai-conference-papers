<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  Bookmark,
  ChevronRight,
  Download,
  Search,
  NotebookPen,
  History,
  FileCheck2,
  SearchCheck,
  X,
} from '@lucide/vue'
import type { Hit } from '../data/types.ts'
import {
  info,
  go,
  search,
  reviewState,
  readerId,
  route,
  split,
  sheet,
  libraryOrder,
} from '../workspace.ts'
import { saved, annotated, recent, items } from '../library/library.ts'
import { t, papers, recordVisits, fmtDate, count } from '../ui/preferences.ts'
import PaperRow from './PaperRow.vue'
import SavedSearches from './SavedSearches.vue'
type Group = 'saved' | 'notes' | 'recent' | 'queries'
const group = ref<Group>('saved')
const term = ref(''),
  limit = ref(30)
const reviewing = computed(() => route.value.view === 'review' && reviewState.value)
const groups = computed(
  () =>
    [
      { key: 'saved', icon: Bookmark, name: t('已收藏', 'Saved'), entries: saved.value },
      { key: 'notes', icon: NotebookPen, name: t('有笔记', 'Notes'), entries: annotated.value },
      ...(recordVisits.value === 'enabled'
        ? [
            {
              key: 'recent' as const,
              icon: History,
              name: t('最近阅读', 'Recent'),
              entries: recent.value,
            },
          ]
        : []),
      { key: 'queries', icon: SearchCheck, name: t('已存检索', 'Searches'), entries: [] },
    ] as const,
)
const active = computed(() => groups.value.find((g) => g.key === group.value) ?? groups.value[0]!)
const records = computed(() => {
  const q = term.value.trim().toLowerCase()
  const list = reviewing.value ? reviewing.value.cards : active.value.entries.map((x) => x.card)
  return list.filter(
    (c) =>
      !q ||
      [c.title, ...c.authors, c.venue, c.year, items.get(c.id)?.note]
        .join(' ')
        .toLowerCase()
        .includes(q),
  )
})
const heads = computed<Hit[]>(() =>
  (readerId.value && group.value === 'recent' && !reviewing.value ? libraryOrder.value : records.value)
    .slice(0, limit.value)
    .map((c) => ({ card: c, hasAbstract: false, titleHits: [] })),
)
const old = (id: string) => !reviewing.value && items.get(id)?.snapshot !== info.value?.snapshot
watch(
  [records, readerId],
  ([list, id]) => {
    // Recently visited papers move when they are opened. Freeze the reading
    // order until the reader closes, so "next" cannot bounce between two items.
    if (!id || !libraryOrder.value.length || group.value !== 'recent')
      libraryOrder.value = list.filter((c) => !old(c.id))
    const i = id ? list.findIndex((x) => x.id === id) : -1
    if (i >= limit.value) limit.value = i + 30
  },
  { immediate: true },
)
watch([group, term], () => {
  limit.value = 30
})
function change(g: Group) {
  group.value = g
  term.value = ''
}
const imported = computed(() => (reviewing.value ? reviewing.value.document : null))
const report = computed(() => (reviewing.value ? reviewing.value.report : null))
const issues = computed(() =>
  report.value
    ? [
        { label: t('重复', 'Repeated'), ids: report.value.duplicate },
        { label: t('未收录', 'Missing'), ids: report.value.missing },
        { label: t('不符合检索条件', 'Outside query'), ids: report.value.outside },
      ].filter((g) => g.ids.length)
    : [],
)
</script>
<template>
  <div class="library-scroll scroll">
    <section class="library-content">
      <header class="page-heading">
        <div>
          <h1 id="view-title" tabindex="-1">
            {{ reviewing ? t('论文复核', 'Review papers') : t('阅读清单', 'Reading list') }}
          </h1>
          <p v-if="!split && !reviewing">
            {{ t('收藏和笔记保存在当前浏览器。', 'Your bookmarks and notes live in this browser.') }}
            <button class="link" @click="sheet = 'settings'">
              {{ t('备份与恢复', 'Backup and restore') }}
            </button>
          </p>
        </div>
        <div class="row">
          <button v-if="!reviewing && !split" class="text" @click="sheet = 'review'">
            <FileCheck2 />
            {{ t('打开复核文件', 'Open review') }}
          </button>
          <button v-if="heads.length && group !== 'queries'" class="button" @click="sheet = 'export'">
            <Download />
            {{ t('导出', 'Export') }}
          </button>
        </div>
      </header>
      <div v-if="reviewing && report && imported" class="review-notice">
        <p>
          {{ t('按文件原序核对', 'In file order') }} · {{ papers(report.matched.length)
          }}{{ t('符合条件', ' matched') }}
        </p>
        <p v-if="imported.reason" class="hint">
          {{ t('文件说明', 'File note') }} · {{ imported.reason }}
        </p>
        <p v-if="!split" class="hint">
          {{ t('仅供查看，未自动加入个人清单。', 'Preview only. Nothing added to your library.') }}
        </p>
        <details v-for="g in issues" :key="g.label">
          <summary>{{ g.label }} · {{ g.ids.length }}</summary>
          <p v-for="(id, i) in g.ids" :key="i">{{ id }}</p>
        </details>
        <button class="link" @click="search(imported.query)">
          {{ t('查看原始检索', 'View source query') }} · {{ papers(report.count) }}
          <ChevronRight />
        </button>
      </div>
      <div v-else class="tabs" role="group" :aria-label="t('清单分类', 'Library sections')">
        <button
          v-for="g in groups"
          :key="g.key"
          :aria-pressed="active.key === g.key"
          @click="change(g.key)"
        >
          <component :is="g.icon" />
          {{ g.name }}
          <span v-if="g.key === 'saved'">{{ count(g.entries.length) }}</span>
        </button>
      </div>
      <SavedSearches v-if="!reviewing && active.key === 'queries'" pinned />
      <template v-else>
        <div v-if="term || records.length" class="within-list">
          <label>
            <Search />
            <input
              v-model="term"
              type="search"
              :aria-label="t('清单内查找', 'Find in list')"
              :placeholder="t('查找题名、作者或笔记', 'Find a title, author or note')"
            />
            <button v-if="term" class="icon mini" :aria-label="t('清空', 'Clear')" @click="term = ''">
              <X />
            </button>
          </label>
          <small v-if="term || reviewing">{{ papers(records.length) }}</small>
        </div>
        <div v-if="!heads.length" class="blank">
          <component :is="reviewing ? FileCheck2 : active.icon" />
          <h2>
            {{
              term
                ? t('没有匹配的记录', 'No matches')
                : reviewing
                  ? t('没有符合条件的论文', 'No matching papers')
                  : group === 'notes'
                    ? t('还没有笔记', 'No notes yet')
                    : group === 'recent'
                      ? t('还没有阅读记录', 'No history yet')
                      : t('还没有收藏论文', 'No saved papers yet')
            }}
          </h2>
          <p v-if="!term && !reviewing">
            {{
              group === 'notes'
                ? t(
                    '在论文中写下想法，或选中摘要中的原句摘录到笔记。',
                    'Write a note or select an excerpt while reading.',
                  )
                : group === 'recent'
                  ? t('打开论文后，可以在这里继续阅读。', 'Opened papers will appear here.')
                  : t(
                      '点题名旁的书签，留到这里继续读。',
                      'Use the bookmark next to a title to keep it here.',
                    )
            }}
          </p>
          <button class="button" @click="term ? (term = '') : go('home')">
            {{ term ? t('清除查询', 'Clear search') : t('查找论文', 'Find papers') }}
          </button>
        </div>
        <div v-else class="papers">
          <PaperRow
            v-for="h in heads"
            :key="h.card.id"
            :hit="h"
            :unavailable="old(h.card.id)"
            :annotation="group === 'notes' ? items.get(h.card.id)?.note || '' : ''"
          />
        </div>
        <button v-if="limit < records.length" class="button show-more" @click="limit += 30">
          {{ t('显示更多', 'Show more') }} · {{ count(records.length - limit) }}
        </button>
      </template>
      <footer class="subtle-foot" v-if="!split && reviewing && imported">
        <span>{{ fmtDate(Date.parse(imported.created_at)) }}</span>
        <button @click="sheet = 'review'">{{ t('打开其他文件', 'Open another file') }}</button>
      </footer>
    </section>
  </div>
</template>
