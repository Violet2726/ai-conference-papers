<script setup lang="ts">
import { owner } from '../account/session.ts'
import { offline, syncFailed, conflicts, pendingCount, lastSync, syncing } from '../library/sync.ts'
import { computed, ref, watch, onBeforeUnmount } from 'vue'
import {
  Bookmark,
  ChevronRight,
  Download,
  NotebookPen,
  History,
  Languages,
  FileCheck2,
  DatabaseBackup,
  FileDown,
  HardDrive,
  SearchCheck,
} from '@lucide/vue'
import { catalog } from '../data/client.ts'
import { describeQuery } from '../ui/criteria.ts'
import { inList, listMarks } from '../ui/search.ts'
import { notebook } from '../library/notebook.ts'
import { pending } from '../library/notes.ts'
import type { Hit, Paper, Card } from '../../../contracts/catalog.ts'
import {
  info,
  showSearch,
  search,
  reviewState,
  readerId,
  route,
  split,
  sheet,
  libraryOrder,
  catalogListIds,
  fromOtherCatalog,
  libraryTerm as term,
  localFilter,
  libraryUnread,
  librarySection,
} from '../workspace.ts'
import { translationRevision } from '../library/translations.ts'
import { sizeOf } from '../library/database.ts'
import { saved, annotated, recent, items, searches } from '../library/library.ts'
import { t, papers, recordVisits, fmtDate, count, download, notify, issue } from '../ui/preferences.ts'
import LocalSearch from '../ui/LocalSearch.vue'
import PaperRow from './PaperRow.vue'
import SavedSearches from './SavedSearches.vue'
import type { LibrarySection as Group } from '../workspace.ts'
import SavedTranslations from './SavedTranslations.vue'
import PdfShelf from './PdfShelf.vue'
const reviewMode = route.value.view === 'review'
const group = reviewMode ? ref<Group>('saved') : librarySection
const showPdfs = ref(!!owner && !readerId.value)
function selectArchive(pdf: boolean) {
  if (pdf === showPdfs.value) return
  showPdfs.value = pdf
  term.value = ''
  libraryOrder.value = []
}
const limit = ref(30)
const pane = ref<HTMLElement>()
const reviewing = computed(() => route.value.view === 'review' && reviewState.value)
// Membership and order are already verified. Only a local filter needs
// the content of every card, and its text never leaves this component.
const reviewOrder = computed(() =>
  reviewing.value && !localFilter.value
    ? reviewing.value.report.matched.map((id) => ({ id }))
    : undefined,
)
const requested = computed(() =>
  reviewing.value
    ? Math.min(reviewing.value.report.matched.length, localFilter.value ? Infinity : limit.value)
    : 0,
)
const awaitingCards = computed(() => reviewing.value && reviewing.value.hits.size < requested.value)
const retry = ref(0)
const cardError = ref('')
if (reviewMode)
  watch(
    [reviewing, requested, retry],
    async ([review, end], _, cleanup) => {
      cardError.value = ''
      if (!review || review.hits.size >= end) return
      const request = new AbortController()
      cleanup(() => request.abort())
      const ids = review.report.matched.slice(review.hits.size, end)
      try {
        const hits = await catalog.call(
          'reviewHits',
          { ids, q: route.value.q },
          { signal: request.signal },
        )
        if (!request.signal.aborted) for (const hit of hits) review.hits.set(hit.card.id, hit)
      } catch (error) {
        if (!request.signal.aborted) cardError.value = issue(error)
      }
    },
    { immediate: true },
  )
const origin = computed(() => describeQuery(route.value.q))
const localCount = ref<number | undefined>(0)
if (!reviewMode)
  watch(
    translationRevision,
    async (_, __, cleanup) => {
      let stale = false
      cleanup(() => {
        stale = true
      })
      const count = await sizeOf('translations').catch(() => undefined)
      if (!stale) localCount.value = count
    },
    { immediate: true },
  )
const groups = computed(
  () =>
    [
      { key: 'saved', icon: Bookmark, name: t('已收藏', 'Saved'), entries: saved.value },
      { key: 'notes', icon: NotebookPen, name: t('有笔记', 'Notes'), entries: annotated.value },
      ...(owner || localCount.value !== 0 || group.value === 'translations'
        ? [
            {
              key: 'translations' as const,
              icon: Languages,
              name: owner ? t('译稿', 'Translations') : t('本机译文', 'Translations'),
              entries: [] as const,
            },
          ]
        : []),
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
const pinned = computed(() => searches.value.filter((s) => s.pinned).length)
function amount(group: (typeof groups.value)[number]) {
  if (group.key === 'translations') return owner ? 0 : (localCount.value ?? 0)
  if (group.key === 'queries') return pinned.value
  return group.entries.length
}
const active = computed(() => groups.value.find((g) => g.key === group.value) ?? groups.value[0]!)
const queue = computed(() => !reviewing.value && group.value === 'saved')
const unread = computed(() => queue.value && libraryUnread.value)
const records = computed(() => {
  const filter = localFilter.value
  if (filter && awaitingCards.value) return []
  const list = reviewing.value
    ? Array.from(reviewing.value.hits.values(), (h) => h.card)
    : active.value.entries.map((x) => x.card)
  return list.filter(
    (c) =>
      (!unread.value || !items.get(c.id)?.read) &&
      (!filter ||
        inList(
          c,
          filter,
          reviewing.value
            ? undefined
            : [items.get(c.id)?.note, ...(items.get(c.id)?.tags ?? [])].join(' '),
        )),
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
const shown = computed(() =>
  keepOrder.value ? libraryOrder.value.filter((row): row is Card => 'title' in row) : records.value,
)
const listSize = computed(() => reviewOrder.value?.length ?? shown.value.length)
const heads = computed<Hit[]>(() =>
  shown.value.slice(0, limit.value).map((c) => {
    if (reviewing.value && !localFilter.value) return reviewing.value.hits.get(c.id)!
    return { card: c, hasAbstract: false, ...listMarks(c, localFilter.value) }
  }),
)
watch(
  [records, readerId, group, term, unread, reviewing],
  ([list, id, section, text, filter, review], previous) => {
    const reset =
      section !== previous[2] || text !== previous[3] || filter !== previous[4] || review !== previous[5]
    if (reset) {
      limit.value = 30
      if (pane.value) pane.value.scrollTop = 0
    }
    if (section === 'translations') {
      if (section !== previous[2]) libraryOrder.value = []
      return
    }
    // Reading and note edits can reorder items. Freeze only until the user
    // changes the list or filter, or returns from the reader.
    if (reset || !keepOrder.value || !libraryOrder.value.length)
      libraryOrder.value = reviewOrder.value ?? list
    const i = id ? libraryOrder.value.findIndex((x) => x.id === id) : -1
    if (i >= limit.value) limit.value = i + 30
  },
  { immediate: true },
)
function resetList() {
  if (term.value) term.value = ''
  else if (unread.value) libraryUnread.value = false
  else showSearch()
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
  <div ref="pane" class="library-scroll scroll">
    <section class="library-content" :class="{ personal: !reviewing }">
      <header v-if="reviewing" class="page-heading">
        <h1 id="view-title" tabindex="-1">{{ t('论文复核', 'Review papers') }}</h1>
        <button v-if="heads.length" class="button" @click="sheet = 'export'">
          <Download />
          {{ t('导出', 'Export') }}
        </button>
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

      <aside v-else class="library-side">
        <div class="library-side-inner">
          <h1 id="view-title" tabindex="-1">{{ t('阅读清单', 'Reading list') }}</h1>
          <div
            class="tabs"
            :class="{ extended: groups.length > 4 }"
            role="group"
            :aria-label="t('清单分类', 'Library sections')"
          >
            <button
              v-for="g in groups"
              :key="g.key"
              :aria-pressed="active.key === g.key"
              @click="change(g.key)"
            >
              <component :is="g.icon" />
              {{ g.name }}
              <span v-if="g.key === 'saved' || amount(g)" aria-hidden="true">
                {{ count(amount(g)) }}{{ g.key === 'translations' ? t(' 份', '') : '' }}
              </span>
            </button>
          </div>

          <div class="library-admin" v-if="!split">
            <button class="text import-review" @click="sheet = 'review'">
              <FileCheck2 />
              <span>{{ t('打开复核文件', 'Open review') }}</span>
            </button>
            <button
              class="text to-data"
              @click="sheet = 'backup'"
              :aria-label="t('备份与恢复', 'Backup and restore')"
            >
              <DatabaseBackup />
              <span>{{ t('备份与恢复', 'Backup and restore') }}</span>
              <span>{{ t('备份', 'Backup') }}</span>
            </button>
            <button class="text" v-if="owner" @click="sheet = 'account'">
              {{
                conflicts.length
                  ? t('有冲突待处理', 'Resolve conflicts')
                  : syncFailed
                    ? t('同步失败', 'Sync failed')
                    : offline
                      ? t('等待同步', 'Sync pending')
                      : syncing
                        ? t('同步中', 'Syncing')
                        : pendingCount
                          ? t('等待上传', 'Pending changes')
                          : lastSync
                            ? t('已同步', 'Synced')
                            : t('账号书库', 'Account library')
              }}
            </button>
            <small v-else>
              <HardDrive />
              {{ t('仅保存在当前浏览器', 'Stored in this browser') }}
            </small>
          </div>
        </div>
      </aside>
      <div class="library-entries">
        <template v-if="!reviewing && active.key === 'translations'">
          <div
            v-if="owner"
            class="archive-switch"
            role="group"
            :aria-label="t('译稿类型', 'Translation type')"
          >
            <button :aria-pressed="showPdfs" @click="selectArchive(true)">PDF</button>
            <button :aria-pressed="!showPdfs" @click="selectArchive(false)">
              {{ t('题名与摘要', 'Title and abstract') }}
            </button>
          </div>
          <PdfShelf v-if="owner && showPdfs" />
          <SavedTranslations v-else />
        </template>
        <template v-else-if="!reviewing && active.key === 'queries'">
          <div class="library-summary" v-if="!split && pinned">
            <h2>{{ active.name }}</h2>
            <span>{{ count(pinned) }}</span>
            <button v-if="recordVisits === 'enabled'" class="text grow" @click="sheet = 'saved'">
              <History />
              {{ t('全部记录', 'All searches') }}
            </button>
          </div>
          <SavedSearches pinned />
        </template>
        <template v-else>
          <div v-if="term || listSize || unread" class="within-list">
            <div v-if="!reviewing && !split" class="library-summary">
              <h2>{{ active.name }}</h2>
              <span>{{ papers(records.length) }}</span>
            </div>
            <LocalSearch
              v-model="term"
              :label="t('清单内查找', 'Find in list')"
              :placeholder="
                reviewing
                  ? t('查找题名、作者或会议', 'Find a title, author or conference')
                  : t('查找题名、作者、标签或笔记', 'Find a title, author, tag or note')
              "
            />
            <div v-if="!reviewing" class="library-actions">
              <button
                v-if="group === 'notes' && records.length"
                class="text download-notes"
                :aria-label="t('下载笔记', 'Download notes') + ' · ' + count(records.length)"
                :disabled="pending || exporting"
                :title="
                  t(
                    '保存当前筛选出的私人笔记与论文出处（Markdown）',
                    'Save the filtered private notes with sources as Markdown',
                  )
                "
                @click="downloadNotes"
              >
                <FileDown />
                <span>
                  {{ exporting ? t('整理中…', 'Preparing…') : t('下载笔记', 'Download notes') }}
                  <template v-if="term">· {{ count(records.length) }}</template>
                </span>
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
              <button
                v-if="catalogListIds.length"
                class="text export-list"
                @click="sheet = 'export'"
                :aria-label="t('导出文献', 'Export papers')"
                :title="t('导出文献', 'Export papers')"
              >
                <Download />
                <span>{{ t('导出文献', 'Export papers') }}</span>
              </button>
            </div>
            <small v-else-if="!localFilter || !awaitingCards">{{ papers(listSize) }}</small>
          </div>
          <div v-if="!heads.length && !awaitingCards" class="blank">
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
          <div v-else-if="heads.length" class="papers">
            <PaperRow
              v-for="h in heads"
              :key="h.card.id"
              :hit="h"
              :q="reviewing ? route.q : undefined"
              :unavailable="fromOtherCatalog(h.card.id)"
              :annotation="group === 'notes' ? items.get(h.card.id)?.note || '' : ''"
              :opened="group === 'recent' ? items.get(h.card.id)?.opened : undefined"
            />
          </div>
          <div v-if="cardError" class="notice" role="alert">
            {{ cardError }}
            <button class="link" @click="retry++">{{ t('重试', 'Retry') }}</button>
          </div>
          <p v-else-if="awaitingCards" class="muted" role="status">
            {{
              localFilter
                ? t('正在核对整份清单…', 'Checking the full list…')
                : t('正在读取题录…', 'Loading papers…')
            }}
          </p>
          <button v-else-if="limit < listSize" class="button show-more" @click="limit += 30">
            {{ t('显示更多', 'Show more') }} · {{ count(listSize - limit) }}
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
