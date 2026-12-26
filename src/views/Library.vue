<script setup lang="ts">
import { computed, ref, watch, onBeforeUnmount } from 'vue'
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
import { catalog } from '../data/client.ts'
import { describeQuery } from '../ui/criteria.ts'
import { inList, listMarks } from '../ui/search.ts'
import { notebook } from '../library/notebook.ts'
import { pending } from '../library/notes.ts'
import type { Hit, Paper } from '../data/types.ts'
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
  libraryTerm as term,
  localFilter,
  libraryUnread,
  librarySection,
} from '../workspace.ts'
import { saved, annotated, recent, items } from '../library/library.ts'
import { t, papers, recordVisits, fmtDate, count, download, notify } from '../ui/preferences.ts'
import PaperRow from './PaperRow.vue'
import SavedSearches from './SavedSearches.vue'
type Group = 'saved' | 'notes' | 'recent' | 'queries'
const reviewMode = route.value.view === 'review'
const group = reviewMode ? ref<Group>('saved') : librarySection
const limit = ref(30)
const reviewing = computed(() => route.value.view === 'review' && reviewState.value)
const origin = computed(() => describeQuery(route.value.q))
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
const queue = computed(() => !reviewing.value && group.value === 'saved')
const unread = computed(() => queue.value && libraryUnread.value)
const records = computed(() => {
  const filter = localFilter.value
  const list = reviewing.value
    ? Array.from(reviewing.value.hits.values(), (h) => h.card)
    : active.value.entries.map((x) => x.card)
  return list.filter(
    (c) =>
      (!unread.value || !items.get(c.id)?.read) &&
      (!filter || inList(c, filter, reviewing.value ? undefined : items.get(c.id)?.note)),
  )
})
const exporting = ref(false)
const controller = new AbortController()
onBeforeUnmount(() => controller.abort())
async function downloadNotes() {
  if (exporting.value || pending.value || reviewing.value || group.value !== 'notes') return
  // Capture the exact visible selection before looking up source links.
  const matches = records.value.flatMap((c) => {
    const row = items.get(c.id)
    return row?.note ? [row] : []
  })
  if (!matches.length) return
  const ids = matches.filter((row) => row.snapshot === info.value!.snapshot).map((row) => row.card.id)
  const sources = new Map<string, Paper>()
  const { signal } = controller
  exporting.value = true
  try {
    for (let i = 0; i < ids.length; i += 32) {
      try {
        const block = await catalog.call('papers', { ids: ids.slice(i, i + 32) }, { signal })
        for (const p of block) sources.set(p.id, p)
      } catch {
        // The saved card, identifier and snapshot remain useful without a connection.
        if (signal.aborted) return
        break
      }
    }
    if (signal.aborted) return
    const rows = matches.map(({ card, note, snapshot }) => ({
      card,
      note,
      snapshot,
      source: sources.get(card.id),
    }))
    download(notebook(rows, t('我的论文笔记', 'My paper notes')), `paper-notes-${rows.length}.md`)
    if (sources.size < rows.length)
      notify(
        t(
          '部分论文暂缺原文链接，已保留题名、作者与论文 ID。',
          'Some links were unavailable. Titles, authors and IDs are included.',
        ),
      )
  } finally {
    exporting.value = false
  }
}
const keepOrder = computed(
  () =>
    readerId.value &&
    !reviewing.value &&
    (group.value === 'recent' || group.value === 'notes' || unread.value),
)
const shown = computed(() => (keepOrder.value ? libraryOrder.value : records.value))
const heads = computed<Hit[]>(() =>
  shown.value.slice(0, limit.value).map((c) => {
    if (reviewing.value && !localFilter.value) return reviewing.value.hits.get(c.id)!
    return { card: c, hasAbstract: false, ...listMarks(c, localFilter.value) }
  }),
)
const old = (id: string) => !reviewing.value && items.get(id)?.snapshot !== info.value?.snapshot
watch(
  [records, readerId, group, term, unread],
  ([list, id, section, text, filter], previous) => {
    const reset = section !== previous[2] || text !== previous[3] || filter !== previous[4]
    if (reset) limit.value = 30
    // Reading and note edits can reorder items. Freeze only until the user
    // changes the list or filter, or returns from the reader.
    if (reset || !keepOrder.value || !libraryOrder.value.length)
      libraryOrder.value = list.filter((c) => !old(c.id))
    const i = id ? shown.value.findIndex((x) => x.id === id) : -1
    if (i >= limit.value) limit.value = i + 30
  },
  { immediate: true },
)
function resetList() {
  if (term.value) term.value = ''
  else if (unread.value) libraryUnread.value = false
  else go('home')
}
function change(g: Group) {
  if (g === group.value) return
  group.value = g
  term.value = ''
  history.replaceState({ ...history.state, section: g }, '')
}
watch(
  recordVisits,
  (value) => {
    if (value === 'disabled' && group.value === 'recent') change('saved')
  },
  { immediate: true },
)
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
        <div class="source-query row">
          <p>
            <bdi>{{ origin.main }}</bdi>
            <template v-if="origin.detail">· {{ origin.detail }}</template>
          </p>
          <button class="link" @click="search(imported.query)">
            {{ t('查看原始检索', 'View source query') }} · {{ papers(report.count) }}
            <ChevronRight />
          </button>
        </div>
        <p class="hint">
          {{ t('已核对 ', 'Verified ') + papers(report.matched.length) }}
          · {{ t('按文件顺序', 'In file order') }}
          <template v-if="!split">· {{ t('未自动收藏', 'No automatic bookmarks') }}</template>
        </p>
        <p v-if="imported.reason" class="hint">
          {{ t('文件说明', 'File note') }} · {{ imported.reason }}
        </p>
        <details v-for="g in issues" :key="g.label">
          <summary>{{ g.label }} · {{ g.ids.length }}</summary>
          <p v-for="(id, i) in g.ids" :key="i">{{ id }}</p>
        </details>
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
          <span v-if="g.key === 'saved' || (g.key === 'notes' && g.entries.length)" aria-hidden="true">
            {{ count(g.entries.length) }}
          </span>
        </button>
      </div>
      <div class="library-entries">
        <SavedSearches v-if="!reviewing && active.key === 'queries'" pinned />
        <template v-else>
          <div v-if="term || records.length || unread" class="within-list">
            <label>
              <Search />
              <input
                v-model="term"
                type="search"
                :aria-label="t('清单内查找', 'Find in list')"
                :placeholder="
                  reviewing
                    ? t('查找题名、作者或会议', 'Find a title, author or conference')
                    : t('查找题名、作者或笔记', 'Find a title, author or note')
                "
                maxlength="512"
              />
              <button v-if="term" class="icon mini" :aria-label="t('清空', 'Clear')" @click="term = ''">
                <X />
              </button>
            </label>
            <button
              v-if="!reviewing && group === 'notes' && records.length"
              class="text download-notes"
              :disabled="pending || exporting"
              :title="
                t(
                  '保存当前筛选出的私人笔记与论文出处（Markdown）',
                  'Save the filtered private notes with sources as Markdown',
                )
              "
              @click="downloadNotes"
            >
              <Download />
              {{
                exporting
                  ? t('整理中…', 'Preparing…')
                  : t('下载笔记', 'Download notes') + ' · ' + count(records.length)
              }}
            </button>
            <button
              v-else-if="queue && (libraryUnread || saved.some((x) => x.read))"
              class="text queue-control"
              :aria-pressed="libraryUnread"
              :class="{ on: libraryUnread }"
              @click="libraryUnread = !libraryUnread"
            >
              {{ t('只看未读', 'Unread only') }}
            </button>
            <small v-else-if="term || reviewing">{{ papers(records.length) }}</small>
          </div>
          <div v-if="!heads.length" class="blank">
            <component :is="reviewing ? FileCheck2 : active.icon" />
            <h2>
              {{
                term
                  ? t('没有匹配的记录', 'No matches')
                  : unread
                    ? t('没有未读的收藏', 'No unread bookmarks')
                    : reviewing
                      ? t('没有符合条件的论文', 'No matching papers')
                      : group === 'notes'
                        ? t('还没有笔记', 'No notes yet')
                        : group === 'recent'
                          ? t('还没有阅读记录', 'No history yet')
                          : t('还没有收藏论文', 'No saved papers yet')
              }}
            </h2>
            <p v-if="!term && !reviewing && !unread">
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
            <button class="button" @click="resetList">
              {{
                term
                  ? t('清除查询', 'Clear search')
                  : unread
                    ? t('查看全部收藏', 'Show all saved')
                    : t('查找论文', 'Find papers')
              }}
            </button>
          </div>
          <div v-else class="papers">
            <PaperRow
              v-for="h in heads"
              :key="h.card.id"
              :hit="h"
              :q="reviewing ? route.q : undefined"
              :unavailable="old(h.card.id)"
              :annotation="group === 'notes' ? items.get(h.card.id)?.note || '' : ''"
            />
          </div>
          <button v-if="limit < shown.length" class="button show-more" @click="limit += 30">
            {{ t('显示更多', 'Show more') }} · {{ count(shown.length - limit) }}
          </button>
        </template>
      </div>
      <footer class="subtle-foot" v-if="!split && reviewing && imported">
        <span>{{ fmtDate(Date.parse(imported.created_at)) }}</span>
        <button @click="sheet = 'review'">{{ t('打开其他文件', 'Open another file') }}</button>
      </footer>
    </section>
  </div>
</template>
