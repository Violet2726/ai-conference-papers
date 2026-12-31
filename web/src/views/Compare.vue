<script setup lang="ts">
import { owner } from '../account/session.ts'
import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import {
  ArrowUpRight,
  ArrowLeft,
  ArrowRight,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  ChevronDown,
  Download,
  Pin,
  X,
} from '@lucide/vue'
import Modal from '../ui/Modal.vue'
import AuthorNames from './AuthorNames.vue'
import PaperText from '../ui/PaperText.vue'
import CompareAbstract from './CompareAbstract.vue'
import { latestFor, translationRevision, showTranslation } from '../library/translations.ts'
import type { Translation } from '../../../contracts/library.ts'
import NotePad from './NotePad.vue'
import { catalog } from '../data/client.ts'
import type { Paper } from '../../../contracts/catalog.ts'
import { comparing, setCompare, toggleCompare } from '../library/library.ts'
import { searchPath } from '../data/exchange.ts'
import { emptyQuery } from '../../../contracts/query.ts'
import { go, sheet, inComparison, info } from '../workspace.ts'
import { t, issue, small, topicLabel, statusLabel, papers as paperCount } from '../ui/preferences.ts'
// Use the parent history entry as a single-use return point. No private note
// or list of selected papers becomes part of the paper URL.
type ReturnPoint = {
  id: string | null
  column: number
  y: number
  aspect: string
  mobile: boolean
  pin: boolean
}
let resume: ReturnPoint | undefined = history.state?.comparePosition
if (resume) history.replaceState({ ...history.state, comparePosition: undefined }, '')
const layout = ref<HTMLElement>()
const compactTools = ref(false)
const menuOnly = computed(() => small.value || compactTools.value)
const exportControl = ref<HTMLButtonElement>()
const firstColumn = ref(0),
  lastColumn = ref(0)
function columnSize(pane: HTMLElement) {
  // The table has equal paper columns. Use layout widths, independent of
  // subpixel changes to cell coordinates while scrolling.
  const table = pane.querySelector('table')
  const label = table?.tHead?.rows[0]?.cells[0]
  return table && label ? (table.offsetWidth - label.offsetWidth) / papers.value.length : 0
}
let columnWidth = 0
function columns() {
  const pane = layout.value
  if (!pane) return
  const width = columnSize(pane)
  if (!width) return
  // A scroll event can precede ResizeObserver. Always reconcile the new
  // width before deriving the visible paper numbers from a pixel offset.
  if (columnWidth !== width) {
    if (columnWidth) pane.scrollLeft = firstColumn.value * width
    columnWidth = width
  }
  firstColumn.value = Math.round(pane.scrollLeft / width)
  lastColumn.value =
    papers.value.length -
    Math.round((pane.scrollWidth - pane.clientWidth - pane.scrollLeft) / columnWidth)
}
function measureTable(pane: HTMLElement, table: HTMLTableElement) {
  const rem = parseFloat(getComputedStyle(document.documentElement).fontSize)
  const head = table.tHead!.offsetHeight
  const notes = table.querySelector<HTMLTableRowElement>('.compare-notes')
  // Leave room for the passage being read, including when a conflict opens.
  const anchor = notes && pane.clientHeight - head - notes.offsetHeight >= 10 * rem
  if (notes) {
    const detached = notes.style.position === 'sticky' && !anchor
    notes.style.position = anchor ? 'sticky' : 'static'
    if (detached && (notes.matches(':focus-within') || notes.querySelector('[role="alert"]')))
      pane.scrollTop = 0
  }
  pane.style.setProperty('--head-height', head + 'px')
  pane.style.setProperty('--reading-top', (anchor ? head + notes.offsetHeight : head) + 'px')
  compactTools.value = pane.clientWidth < (hasTranslations.value ? 58 : 48) * rem
  columns()
  return anchor
}
watch(
  layout,
  (pane, _, cleanup) => {
    const table = pane?.querySelector('table')
    if (!pane || !table) return
    const measure = () => measureTable(pane, table)
    // Establish sticky offsets before restoring a saved column.
    measure()
    const size = new ResizeObserver(measure)
    size.observe(pane)
    size.observe(table)
    size.observe(table.tHead!)
    cleanup(() => {
      size.disconnect()
      columnWidth = 0
    })
  },
  { flush: 'post' },
)
function pan(by: number) {
  layout.value?.scrollTo({ left: (firstColumn.value + by) * columnWidth })
}
function revealCell(event: FocusEvent) {
  const pane = layout.value
  if (!(event.target instanceof Element)) return
  const cell = event.target.closest<HTMLTableCellElement>('th,td')
  if (!pane || !cell || !columnWidth || !cell.cellIndex || (pinned.value && cell.cellIndex === 1)) return
  // Native tab navigation sees a cell under a frozen heading as visible.
  // Reveal the whole column without moving the reader vertically.
  columns()
  const first = firstColumn.value + (pinned.value ? 2 : 1)
  if (cell.cellIndex < first) pan(cell.cellIndex - first)
  else if (cell.cellIndex > lastColumn.value) pan(cell.cellIndex - lastColumn.value)
}
function scroller() {
  return small.value ? layout.value?.closest<HTMLElement>('.dialog-inner') : layout.value
}
async function restoreColumn() {
  if (!resume) return
  const pos = resume
  resume = undefined
  await nextTick()
  const pane = scroller()
  const col = papers.value.findIndex((p) => p.id === pos.id)
  const target =
    pos.id === null
      ? exportControl.value
      : layout.value?.querySelectorAll<HTMLElement>('.compare-title')[col]
  if (!pane || !target) return
  if (pos.mobile === small.value) pane.scrollTo(pos.column * columnSize(pane), pos.y)
  target.focus({ preventScroll: true })
  if (pos.id === null) return
  const rect = target.getBoundingClientRect(),
    view = pane.getBoundingClientRect()
  if (
    pos.mobile !== small.value ||
    rect.top < view.top ||
    rect.bottom > view.bottom ||
    rect.left < view.left ||
    rect.right > view.right
  )
    target.scrollIntoView({ block: 'nearest', inline: 'nearest' })
}
const pin = ref(resume?.pin ?? false)
const overflowing = computed(
  () => !small.value && !!lastColumn.value && lastColumn.value - firstColumn.value < papers.value.length,
)
const pinned = computed(() => pin.value && overflowing.value)
const visibleColumns = computed(() => {
  const apart = pinned.value && firstColumn.value > 0
  const start = firstColumn.value + (apart ? 2 : 1)
  const range = start === lastColumn.value ? String(start) : start + '–' + lastColumn.value
  return apart ? '1' + t('、', ', ') + range : range
})
const aspect = ref(resume?.aspect || 'overview')
const papers = shallowRef<Paper[]>([])
const translations = shallowRef(new Map<string, Translation>())
const translationError = ref(false)
const hasTranslations = computed(() => papers.value.some((p) => translations.value.has(p.id)))
const translated = computed(() => aspect.value === 'translation')
const readingAbstracts = computed(() => aspect.value === 'abstract' || translated.value)
const views = computed(() => [
  { id: 'overview', name: t('概览', 'Overview') },
  { id: 'abstract', name: t('摘要', 'Abstracts') },
  ...(hasTranslations.value
    ? [{ id: 'translation', name: t('机器译文', small.value ? 'Translated' : 'Machine translation') }]
    : []),
  { id: 'notes', name: owner ? t('我的笔记', 'My notes') : t('本机笔记', 'Local notes') },
])
const pending = ref(false),
  error = ref(''),
  ask = ref(false)
const fields = computed(() =>
  [
    { id: 'authors', name: t('作者', 'Authors'), value: (p: Paper) => p.authors.join(', ') },
    { id: 'track', name: t('论文类别', 'Track'), value: (p: Paper) => p.track },
    { id: 'presentation', name: t('报告形式', 'Presentation'), value: (p: Paper) => p.presentation },
    { id: 'topic', name: t('研究方向', 'Topic'), value: (p: Paper) => p.topic && topicLabel(p.topic) },
    { id: 'doi', name: 'DOI', value: (p: Paper) => p.doi },
    ...(papers.value.some((p) => p.status !== 'published')
      ? [{ id: 'status', name: t('状态', 'Status'), value: (p: Paper) => statusLabel(p.status) }]
      : []),
  ].filter((f) => papers.value.some((p) => f.value(p))),
)
const selection = computed(() => fields.value.find((f) => f.id === aspect.value))
const overview = computed(() => aspect.value === 'overview')
const bodyFields = computed(() =>
  overview.value
    ? fields.value.filter((f) => f.id !== 'authors' && f.id !== 'status')
    : selection.value && aspect.value !== 'authors'
      ? [selection.value]
      : [],
)
watch([fields, hasTranslations], () => {
  if (!selection.value && !views.value.some((v) => v.id === aspect.value))
    aspect.value = translated.value ? 'abstract' : 'overview'
})
// A change of field should keep the same paper in view on a phone.
let jump: HTMLElement | undefined
watch(aspect, async (next, previous) => {
  const pane = scroller()
  if (!pane) return
  const both = [next, previous]
  const abstract = (id: string) => id === 'abstract' || id === 'translation'
  const parallel = both.every(abstract)
  const reading = both.every((id) => abstract(id) || id === 'notes')
  // The reading views expose different amounts of the same abstract.
  // Keep its beginning, middle or end visible even at the scroll limit.
  const progress = pane.scrollTop / Math.max(1, pane.scrollHeight - pane.clientHeight)
  const top = pane.getBoundingClientRect().top
  const article = small.value
    ? (jump ??
      Array.from(layout.value!.querySelectorAll('article')).find(
        (a) => a.getBoundingClientRect().bottom > top + 32,
      ))
    : undefined
  const bounds = parallel && article?.getBoundingClientRect()
  const fraction = bounds ? (top - bounds.top) / Math.max(1, bounds.height) : 0
  const focus = !!jump
  jump = undefined
  await nextTick()
  if (article) {
    // The abstracts can differ greatly in length between languages.
    const current = article.getBoundingClientRect()
    pane.scrollTop += current.top - top + current.height * fraction
    if (focus) article.querySelector<HTMLElement>('.compare-title')?.focus({ preventScroll: true })
  } else {
    const table = pane.querySelector('table')
    const pinnedNotes = table && measureTable(pane, table)
    pane.scrollTop =
      reading && (next !== 'notes' || pinnedNotes)
        ? progress * (pane.scrollHeight - pane.clientHeight)
        : 0
  }
})
function compareAbstract(event: MouseEvent) {
  jump = (event.currentTarget as HTMLElement).closest('article') ?? undefined
  aspect.value = 'abstract'
}
let verifiedRevision: number | undefined
watch(
  [comparing, translationRevision],
  async ([ids, revision], _, cleanup) => {
    if (!ids.length) {
      sheet.value = ''
      return
    }
    // Reordering or removing a paper should not unmount the table or
    // fetch data again. Keep the current scroll position and expanded names.
    ask.value = false
    error.value = ''
    const ordered = ids.flatMap((id) => papers.value.filter((p) => p.id === id))
    const local = ordered.length === ids.length
    pending.value = !local
    if (local) {
      papers.value = ordered
      if (revision === verifiedRevision && !translationError.value) return
    }
    const job = new AbortController()
    cleanup(() => job.abort())
    try {
      const list = local ? ordered : await catalog.call('papers', { ids }, { signal: job.signal })
      if (job.signal.aborted) return
      const verified = new Map<string, Translation>()
      let failed = false
      await Promise.all(
        list.map(async (paper) => {
          if (!paper.abstract) return
          const entry = await latestFor(paper).catch(() => {
            failed = true
            return undefined
          })
          if (entry?.abstract && !entry.retainedOnly) verified.set(paper.id, entry)
        }),
      )
      if (job.signal.aborted) return
      translationError.value = failed
      verifiedRevision = revision
      translations.value = verified
      if (!local) papers.value = list
    } catch (e) {
      if (!job.signal.aborted) error.value = issue(e)
    } finally {
      if (!job.signal.aborted) {
        pending.value = false
        if (!error.value) void restoreColumn()
      }
    }
  },
  { immediate: true },
)
async function rearrange(i: number, by: -1 | 0 | 1) {
  const ids = [...comparing.value],
    id = ids.splice(i, 1)[0]!
  if (by) ids.splice(i + by, 0, id)
  const control = document.activeElement
  setCompare(ids)
  await nextTick()
  const at = Math.min(i + by, ids.length - 1)
  const title = layout.value?.querySelectorAll<HTMLElement>('.compare-title')[at]
  if (!title) return
  const target =
    by && control instanceof HTMLButtonElement && !control.disabled && layout.value?.contains(control)
      ? control
      : title
  target.focus({ preventScroll: true })
  target.scrollIntoView({ block: 'nearest', inline: 'nearest' })
}
function sources(p: Paper) {
  return [
    {
      label: p.evidence.doi_unresolved_on ? t('DBLP 书目', 'DBLP record') : t('论文主页', 'Paper page'),
      url: p.url,
    },
    ...(p.pdf_url ? [{ label: 'PDF', url: p.pdf_url }] : []),
  ]
}
function href(id: string) {
  return searchPath(info.value!.snapshot, { ...emptyQuery(), q: id }, id).slice(1)
}
function remember(id: string | null) {
  const el = scroller()
  if (el && (!inComparison.value || id === null)) {
    if (!small.value) columns()
    const comparePosition: ReturnPoint = {
      id,
      column: firstColumn.value,
      y: el.scrollTop,
      aspect: aspect.value === 'notes' ? 'overview' : aspect.value,
      mobile: small.value,
      pin: pinned.value,
    }
    history.replaceState({ ...history.state, comparePosition }, '')
  }
}
function exportSelection() {
  remember(null)
  sheet.value = 'export-compare'
}
function read(id: string) {
  remember(id)
  if (translated.value && translations.value.has(id)) showTranslation.value = id
  go('compare', inComparison.value ? 'replace' : 'push', id)
}
</script>
<template>
  <Modal wide :title="t('比较论文', small ? 'Compare' : 'Compare papers')" @close="sheet = ''">
    <template #tools v-if="!pending && !error && papers.length">
      <div
        class="compare-chooser"
        :class="{ 'compare-views': !menuOnly }"
        role="group"
        :aria-label="t('比较内容', 'Compare by')"
      >
        <template v-if="!menuOnly">
          <button
            v-for="v in views"
            :key="v.id"
            :aria-pressed="aspect === v.id"
            :aria-label="
              v.id === 'notes'
                ? owner
                  ? t('显示我的笔记', 'Show my notes')
                  : t('显示本机笔记', 'Show local notes')
                : undefined
            "
            @click="aspect = v.id"
          >
            {{ v.name }}
          </button>
        </template>
        <select
          v-if="menuOnly || fields.length"
          class="compare-aspect"
          :class="{ selected: selection }"
          :value="menuOnly ? aspect : (selection?.id ?? '')"
          :aria-label="menuOnly ? t('比较内容', 'Compare by') : t('单项比较', 'Compare one field')"
          @change="aspect = ($event.target as HTMLSelectElement).value"
        >
          <template v-if="menuOnly">
            <option v-for="v in views" :value="v.id" :key="v.id">{{ v.name }}</option>
          </template>
          <option v-else disabled value="">{{ t('单项比较', 'By field') }}</option>
          <option v-for="f in fields" :key="f.id" :value="f.id">{{ f.name }}</option>
        </select>
      </div>
      <button v-if="overflowing" class="text keep-first" :aria-pressed="pinned" @click="pin = !pin">
        <Pin />
        {{ t('固定首篇', 'Pin first paper') }}
      </button>
    </template>
    <p v-if="pending" role="status">{{ t('正在读取论文…', 'Loading papers…') }}</p>
    <div v-else-if="error" class="form-flow">
      <p class="error">{{ error }}</p>
      <button v-for="id in comparing" :key="id" class="link align-left" @click="toggleCompare(id)">
        {{ t('移除', 'Remove') }} {{ id }}
        <X />
      </button>
      <button class="button align-left" @click="setCompare([...comparing])">
        {{ t('重试', 'Retry') }}
      </button>
    </div>
    <template v-else>
      <p v-if="translationError" role="status" class="hint">
        {{ t('部分已存译文暂时无法读取。', 'Some saved translations are unavailable.') }}
        <button class="link" @click="translationRevision++">{{ t('重试', 'Retry') }}</button>
      </p>
      <p v-if="papers.length === 1" class="hint">
        {{
          t(
            '在结果中再选一篇，就能逐项对照。最多比较五篇。',
            'Select another result to compare. Choose up to five.',
          )
        }}
      </p>
      <div
        v-if="small"
        ref="layout"
        class="comparison-mobile"
        :class="{ reading: readingAbstracts || aspect === 'notes' }"
      >
        <article v-for="(p, i) in papers" :key="p.id">
          <header class="row">
            <span>
              <bdi lang="en">{{ p.venue }} {{ p.year }}</bdi>
              <em v-if="p.status !== 'published' && aspect !== 'status'">{{ statusLabel(p.status) }}</em>
            </span>
            <button
              class="icon grow"
              :disabled="i === 0"
              :aria-label="t('上移 ', 'Move up ') + p.title"
              @click="rearrange(i, -1)"
            >
              <ChevronUp />
            </button>
            <button
              class="icon"
              :disabled="i === papers.length - 1"
              :aria-label="t('下移 ', 'Move down ') + p.title"
              @click="rearrange(i, 1)"
            >
              <ChevronDown />
            </button>
            <button class="icon" :aria-label="t('移除 ', 'Remove ') + p.title" @click="rearrange(i, 0)">
              <X />
            </button>
          </header>
          <h3>
            <a
              class="compare-title"
              lang="en"
              :title="p.title"
              :href="href(p.id)"
              @click.exact.prevent="read(p.id)"
            >
              <PaperText :text="p.title" math />
            </a>
          </h3>
          <p v-if="selection" class="comparison-value" dir="auto">
            <AuthorNames
              v-if="selection.id === 'authors' && p.authors.length"
              :names="p.authors"
              :limit="12"
            />
            <template v-else>{{ selection.value(p) || '—' }}</template>
          </p>
          <NotePad
            v-else-if="aspect === 'notes'"
            inline
            :card="p"
            :source="p"
            :snapshot="info!.snapshot"
          />
          <CompareAbstract
            v-else-if="readingAbstracts"
            :paper="p"
            :translated="translated"
            :entry="translations.get(p.id)"
          />
          <dl v-else class="facts">
            <template
              v-for="f in fields.filter((field) => field.id !== 'status' && field.value(p))"
              :key="f.id"
            >
              <dt>{{ f.name }}</dt>
              <dd dir="auto">
                <AuthorNames
                  v-if="f.id === 'authors' && p.authors.length"
                  :names="p.authors"
                  :limit="4"
                />
                <template v-else>{{ f.value(p) || '—' }}</template>
              </dd>
            </template>
          </dl>
          <div class="row comparison-sources">
            <button v-if="!readingAbstracts && p.abstract" class="link" @click="compareAbstract">
              {{ t('摘要', 'Abstract') }}
            </button>
            <a
              v-for="source in sources(p)"
              :key="source.label"
              target="_blank"
              rel="noreferrer"
              :href="source.url"
            >
              {{ source.label }}
              <ArrowUpRight />
            </a>
          </div>
        </article>
      </div>
      <div
        v-else
        ref="layout"
        class="compare-scroll"
        :class="{ pinned }"
        @scroll.passive="columns"
        @focusin="revealCell"
        tabindex="0"
        role="region"
        :aria-label="t('论文对照表', 'Paper comparison')"
      >
        <table class="comparison" :style="{ '--papers': papers.length }">
          <caption class="sr">{{ t('按字段比较所选论文', 'Compare selected papers by field') }}</caption>
          <thead>
            <tr>
              <th scope="col">
                <template v-if="overflowing">
                  <span class="column-range" role="status">
                    {{ visibleColumns }} / {{ papers.length }}
                  </span>
                  <div class="row pan-columns">
                    <button
                      class="icon mini"
                      :aria-disabled="!firstColumn"
                      :tabindex="firstColumn ? 0 : -1"
                      :aria-label="t('查看前一列', 'Scroll to previous column')"
                      :title="t('查看前一列', 'Scroll to previous column')"
                      @click="firstColumn && pan(-1)"
                    >
                      <ChevronLeft />
                    </button>
                    <button
                      class="icon mini"
                      :aria-disabled="lastColumn >= papers.length"
                      :tabindex="lastColumn < papers.length ? 0 : -1"
                      :aria-label="t('查看后一列', 'Scroll to next column')"
                      :title="t('查看后一列', 'Scroll to next column')"
                      @click="lastColumn < papers.length && pan(1)"
                    >
                      <ChevronRight />
                    </button>
                  </div>
                </template>
                <template v-else>{{ paperCount(papers.length) }}</template>
              </th>
              <th v-for="(p, i) in papers" :key="p.id" scope="col">
                <div class="row compare-metadata">
                  <span>
                    <bdi lang="en">{{ p.venue }} {{ p.year }}</bdi>
                    <em v-if="p.status !== 'published' && aspect !== 'status'">
                      {{ statusLabel(p.status) }}
                    </em>
                  </span>
                  <button
                    class="icon mini"
                    :disabled="i === 0"
                    :title="t('将论文左移', 'Move paper left')"
                    :aria-label="t('左移 ', 'Move left ') + p.title"
                    @click="rearrange(i, -1)"
                  >
                    <ArrowLeft />
                  </button>
                  <button
                    class="icon mini"
                    :disabled="i === papers.length - 1"
                    :title="t('将论文右移', 'Move paper right')"
                    :aria-label="t('右移 ', 'Move right ') + p.title"
                    @click="rearrange(i, 1)"
                  >
                    <ArrowRight />
                  </button>
                  <button
                    class="icon mini"
                    :aria-label="t('移除 ', 'Remove ') + p.title"
                    @click="rearrange(i, 0)"
                  >
                    <X />
                  </button>
                </div>
                <a
                  class="compare-title"
                  lang="en"
                  :href="href(p.id)"
                  :title="p.title"
                  @click.exact.prevent="read(p.id)"
                >
                  <PaperText :text="p.title" math />
                </a>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="overview || aspect === 'authors'">
              <th scope="row">
                <div>{{ t('作者', 'Authors') }}</div>
              </th>
              <td v-for="p in papers" :key="p.id">
                <AuthorNames v-if="p.authors.length" :names="p.authors" :limit="overview ? 3 : 6" />
                <template v-else>—</template>
              </td>
            </tr>
            <tr v-for="f in bodyFields" :key="f.id">
              <th scope="row">
                <div>{{ f.name }}</div>
              </th>
              <td v-for="p in papers" :key="p.id">
                {{ f.value(p) || '—' }}
              </td>
            </tr>
            <tr v-if="overview">
              <th scope="row">{{ t('原文', 'Source') }}</th>
              <td v-for="p in papers" :key="p.id">
                <div class="row">
                  <a
                    v-for="source in sources(p)"
                    :key="source.label"
                    target="_blank"
                    rel="noreferrer"
                    :href="source.url"
                  >
                    {{ source.label }}
                    <ArrowUpRight />
                  </a>
                </div>
              </td>
            </tr>
            <tr v-if="aspect === 'notes'" class="compare-notes">
              <th scope="row">
                {{ t('我的笔记', 'My notes') }}
              </th>
              <td v-for="p in papers" :key="p.id">
                <NotePad inline :card="p" :source="p" :snapshot="info!.snapshot" />
              </td>
            </tr>
            <tr v-if="!selection" class="compare-abstracts">
              <th scope="row">
                <div>{{ translated ? t('机器译文', 'Translation') : t('摘要', 'Abstract') }}</div>
              </th>
              <td v-for="p in papers" :key="p.id">
                <CompareAbstract :paper="p" :translated="translated" :entry="translations.get(p.id)" />
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
    <template #actions>
      <button v-if="ask" class="text" @click="ask = false">{{ t('取消', 'Cancel') }}</button>
      <button class="text danger" @click="ask ? setCompare([]) : (ask = true)">
        {{ ask ? t('确认清空', 'Confirm clear') : t('清空选择', small ? 'Clear' : 'Clear selection') }}
      </button>
      <button
        v-if="!pending && !error && !ask"
        ref="exportControl"
        class="button"
        @click="exportSelection"
      >
        <Download />
        {{ t('导出', 'Export') }}
      </button>
      <button v-if="!ask" class="button primary" @click="sheet = ''">
        {{ t('完成', 'Done') }}
      </button>
    </template>
  </Modal>
</template>
