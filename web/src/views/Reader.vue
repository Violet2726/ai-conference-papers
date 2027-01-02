<script setup lang="ts">
import {
  connection,
  jobFor,
  restoreCloud,
  getText,
  serviceIssue,
  cloudJobs,
  paperOf,
} from '../translation/client.ts'
import { activity, activityFor, activityLabel, openedPdfs } from '../translation/activity.ts'
import { cloudEnabled } from '../translation/profiles.ts'
import { reasonText, briefStatus } from '../translation/status.ts'
import { computed, ref, nextTick, watch, onBeforeUnmount, onMounted } from 'vue'
import {
  ChevronLeft,
  ChevronRight,
  ArrowLeft,
  ArrowUp,
  ArrowUpRight,
  X,
  Maximize2,
  Minimize2,
  Bookmark,
  BookmarkCheck,
  Columns2,
  Check,
  NotebookPen,
  Quote,
  Languages,
  FileText,
  ChevronUp,
  ChevronDown,
  Copy,
  Highlighter,
  Sigma,
  LoaderCircle,
  Ellipsis,
} from '@lucide/vue'
import {
  current,
  reviewState,
  route,
  result,
  closeReader,
  readerId,
  readerProblem,
  restoringSearch,
  opening,
  busy,
  listedCard,
  readingTranslation,
  split,
  selected,
  sheet,
  focused,
  preview,
  openPaper,
  step,
  paperPosition,
  shownTotal,
  info,
  localFilter,
  inSearch,
  inComparison,
} from '../workspace.ts'
import { toggleSave, items, toggleCompare, comparing, markRead } from '../library/library.ts'
import {
  t,
  count,
  issue,
  readerSize,
  wide,
  copy,
  notify,
  topicLabel,
  statusLabel,
} from '../ui/preferences.ts'
import PaperText from '../ui/PaperText.vue'
import AbstractSource from './AbstractSource.vue'
import PdfEditions from '../translation/PdfEditions.vue'
import { rememberPosition } from '../library/position.ts'
import NotePad from './NotePad.vue'
import {
  latestFor,
  translationRevision,
  showTranslation,
  storeTranslation,
} from '../library/translations.ts'
import type { Translation } from '../../../contracts/library.ts'
import { CatalogFailure } from '../../../contracts/catalog.ts'
import { texSelection } from '../ui/snippet.ts'
import { listMarks, localMarks } from '../ui/search.ts'
import AuthorNames from './AuthorNames.vue'
import FormulaReader from './FormulaReader.vue'
const p = computed(() => current.value?.paper)
const translation = ref<Translation>()
const translationProblem = ref<'mismatch' | 'storage'>()
const translationFilter = computed(() => (readingTranslation.value ? localFilter.value : undefined))
const show = ref(false)
const canPair = computed(
  () => !!translation.value?.abstract && !translation.value.retainedOnly && !!p.value?.abstract,
)
const task = computed(() => activityFor(p.value?.id))
if (cloudEnabled) void restoreCloud()
const recentPdf = computed(() => p.value && jobFor(p.value.id, 'pdf'))
const recentText = computed(() => p.value && !translation.value && jobFor(p.value.id, 'summary'))
const previousPdf = computed(
  () => p.value && (recentPdf.value || (!connection.value?.cloud && openedPdfs.has(p.value.id))),
)
const trouble = computed(
  () => p.value && cloudJobs.value.find((j) => paperOf(j) === p.value?.id)?.status === 'failed',
)
const readingPdf = ref(false)
const fetchingText = ref(false)
let fetching: AbortController | undefined
watch(
  () => p.value?.id,
  () => fetching?.abort(),
)
onBeforeUnmount(() => fetching?.abort())
async function openSummary() {
  const paper = p.value,
    item = recentText.value
  if (!paper || !item || fetchingText.value || readingPdf.value) return
  fetchingText.value = true
  fetching = new AbortController()
  const { signal } = fetching
  try {
    const text = await getText(item.id, signal)
    if (signal.aborted) return
    await storeTranslation(paper, item, text)
    if (p.value === paper) showTranslation.value = paper.id
  } catch (e) {
    if (!signal.aborted) notify(serviceIssue(e))
  } finally {
    fetching = undefined
    fetchingText.value = false
  }
}
const pdfFirst = computed(
  () =>
    !task.value &&
    (previousPdf.value || (translation.value && !translation.value.retainedOnly)) &&
    connection.value?.features.pdf !== false,
)
const translationAction = computed(() => {
  if (task.value)
    return task.value.id === activity.value?.id ? activityLabel.value : briefStatus(task.value)
  if (trouble.value) return t('查看失败任务', 'Review failure')
  if (previousPdf.value) return t('翻译任务', 'PDF job')
  return pdfFirst.value && connection.value ? t('翻译 PDF', 'Translate PDF') : t('翻译', 'Translate')
})
watch(
  [() => p.value?.id, translationRevision, showTranslation, readingTranslation],
  async ([id, , , key], previous, cleanup) => {
    let stale = false
    cleanup(() => {
      stale = true
    })
    translationProblem.value = undefined
    if (!p.value || !id) {
      translation.value = undefined
      show.value = false
      return
    }
    if (translation.value?.paperId !== id || (key && key !== translation.value.key)) {
      translation.value = undefined
      show.value = false
    }
    try {
      const value = await latestFor(p.value, key)
      if (stale) return
      translation.value = value
      if (key && !value) translationProblem.value = 'mismatch'
      if (key && (id !== previous?.[0] || key !== previous?.[3]))
        show.value = !!value && !value.retainedOnly
      if (value && showTranslation.value === id) {
        show.value = true
        showTranslation.value = ''
      }
    } catch {
      if (!stale) {
        translation.value = undefined
        translationProblem.value = 'storage'
      }
    }
  },
  { immediate: true },
)
const entry = computed(() => (p.value ? items.get(p.value.id) : undefined))
const returnLabel = computed(() =>
  inComparison.value ? t('返回比较', 'Back to comparison') : t('返回列表', 'Back to results'),
)
const compare = computed(() => p.value && comparing.value.includes(p.value.id))
const notes = ref<InstanceType<typeof NotePad>>()
const pane = ref<HTMLElement>(),
  abstract = ref<HTMLElement>()
rememberPosition(pane, () => p.value?.id, show)
const heading = ref<HTMLElement>()
const pastTitle = ref(false)
watch(
  heading,
  (title, _, cleanup) => {
    pastTitle.value = false
    if (!title || !pane.value) return
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry?.rootBounds && title === heading.value)
          pastTitle.value = entry.boundingClientRect.bottom <= entry.rootBounds.top
      },
      { root: pane.value },
    )
    observer.observe(title)
    cleanup(() => observer.disconnect())
  },
  { flush: 'post' },
)
function toTitle() {
  if (pane.value) pane.value.scrollTop = 0
  heading.value?.focus({ preventScroll: true })
}
const hit = computed(() => {
  const id = readerId.value
  if (!id) return
  if (inSearch.value) return result.value?.hits.find((h) => h.card.id === id)
  if (route.value.view === 'review') return reviewState.value?.hits.get(id)
})
const card = computed(() => p.value ?? hit.value?.card ?? listedCard(readerId.value))
// A saved card and its notes live together on this device. Opening them
// does not require downloading an abstract or resolving an external URL.
const noteRecord = computed(() => {
  if (p.value) return { card: p.value, snapshot: info.value!.snapshot }
  if (route.value.view === 'library' && card.value) return items.get(card.value.id)
})
const missingRecord = computed(() => {
  const failure = readerProblem.value?.cause
  return (
    noteRecord.value &&
    noteRecord.value.snapshot !== info.value?.snapshot &&
    failure instanceof CatalogFailure &&
    failure.code === 'NOT_FOUND'
  )
})
const marks = computed(() =>
  card.value && localFilter.value ? listMarks(card.value, localFilter.value) : hit.value,
)
const matched = computed(() => (localFilter.value ? [] : (current.value?.abstractHits ?? [])))
const highlightAll = ref(true)
const matchPos = ref(-1),
  matchCount = ref(0)
const translated = ref<HTMLElement>()
type Passage = { text: string; machine: boolean }
const selection = ref<Passage>()
const formulas = ref<{
  items: Passage[]
  start: number
  anchor: { frame: HTMLElement; top: number } | undefined
}>()
// Count rendered passages. Overlapping terms and one intact formula each
// have a single destination, regardless of how many words matched.
watch(
  [abstract, matched],
  () => {
    abstract.value?.querySelector('mark[data-current]')?.removeAttribute('data-current')
    matchPos.value = -1
    matchCount.value = abstract.value?.querySelectorAll('mark').length ?? 0
  },
  { flush: 'post' },
)
const sourceOpen = computed(() => !!p.value && !p.value.abstract)
const scopeText = computed(() =>
  p.value?.evidence.missing.abstract === 'ambiguous'
    ? t(
        '无法确认这份摘要是否属于该论文。请核对出版记录。',
        'We could not confirm that this abstract belongs to the paper. Check the publication record.',
      )
    : p.value?.evidence.missing.abstract === 'unverified'
      ? t(
          '尚未核实完整摘要，请查看原始来源。',
          'The complete abstract could not be verified. Check the original source.',
        )
      : t(
          '本条记录没有提供摘要，请在原始来源核对。',
          'No abstract was supplied. Check the original source.',
        ),
)
function getSelection() {
  const s = window.getSelection()

  selection.value = undefined
  if (!s || s.isCollapsed) return
  for (const node of [abstract.value, translated.value]) {
    if (!node?.contains(s.anchorNode) || !node.contains(s.focusNode)) continue
    const text = (texSelection(s) ?? s.toString()).trim()
    if (text) selection.value = { text, machine: node === translated.value }
    break
  }
}
function browseFormulas(event?: MouseEvent | KeyboardEvent) {
  const target = event?.target
  const frame = target instanceof Element ? target.closest<HTMLElement>('span.tex') : null
  if (event && (!frame || !window.getSelection()?.isCollapsed)) return
  // Read the actual frames, in reading order. A repeated expression can
  // occur on both sides of a translation or several times in one paragraph.
  const frames = [abstract.value, translated.value].flatMap((node) =>
    node?.getClientRects().length ? [...node.querySelectorAll<HTMLElement>('span.tex')] : [],
  )
  const start = frame ? frames.indexOf(frame) : 0
  if (!frames[start]) return
  // Opening the dialog moves focus. The same Enter must not activate
  // its first enabled button and change the expression before it is read.
  if (event instanceof KeyboardEvent) event.preventDefault()
  const items = frames.map((el) => ({ text: el.title, machine: !!translated.value?.contains(el) }))
  const anchor = frame ? { frame, top: frame.getBoundingClientRect().top } : undefined
  formulas.value = { items, start, anchor }
}
async function closeFormulas() {
  const anchor = formulas.value?.anchor
  formulas.value = undefined
  if (!anchor) return
  // A font swap or window resize may have wrapped the preceding lines.
  // Restore the actual occurrence after the dialog gives focus back.
  await nextTick()
  const box = pane.value
  if (!box?.contains(anchor.frame) || !anchor.frame.getClientRects().length) return
  const rect = anchor.frame.getBoundingClientRect()
  const view = box.getBoundingClientRect()
  const top = Math.max(view.top, Math.min(anchor.top, view.bottom - rect.height))
  box.scrollTop += rect.top - top
}
function excerpt({ text, machine }: Passage) {
  formulas.value = undefined
  const label = machine ? t('【机器译文】', '[Machine translation] ') : ''
  if (!notes.value?.bring(label + '“' + text + '”')) return
  window.getSelection()?.removeAllRanges()
  selection.value = undefined
}
function moveMatch(direction: number) {
  const marks = abstract.value?.querySelectorAll('mark')
  if (marks?.length) {
    marks[matchPos.value]?.removeAttribute('data-current')
    const from = matchPos.value < 0 && direction < 0 ? 0 : matchPos.value
    matchPos.value = (from + direction + marks.length) % marks.length
    const mark = marks[matchPos.value]!
    mark.dataset.current = ''
    mark.scrollIntoView({ block: 'center' })
  }
}
async function toggleFocus() {
  focused.value = !focused.value
  await nextTick()
  document.querySelector<HTMLElement>('#reader-title')?.focus({ preventScroll: true })
}
function usePaper(action: 'cite' | 'translate' | 'actions') {
  if (!p.value || p.value.id !== readerId.value || (restoringSearch.value && busy.value)) return
  selected.value = p.value
  sheet.value = action === 'translate' && pdfFirst.value ? 'translate-pdf' : action
}
async function copyID(id: string) {
  if (!(await copy(id)))
    notify(t('请选中标识后手动复制。', 'Select the identifier and copy it manually.'))
}
const rows = computed(() =>
  p.value
    ? ([
        [t('论文 ID', 'Paper ID'), p.value.id],
        ['DOI', p.value.doi],
        [t('DOI 未解析', 'DOI unresolved on'), p.value.evidence.doi_unresolved_on],
        ['OpenReview', p.value.openreview_id],
        [t('论文类别', 'Track'), p.value.track],
        [
          t('研究方向', 'Topic'),
          !marks.value?.topicHits.length && p.value.topic && topicLabel(p.value.topic),
        ],
        [t('书目核验', 'Record checked'), p.value.evidence.observed_on],
        [t('摘要核验', 'Abstract source checked'), p.value.evidence.abstract?.observed_on],
        [t('收录状态', 'Status'), statusLabel(p.value.status)],
      ].filter((x) => !!x[1]) as [string, string][])
    : [],
)
watch(
  () => p.value?.id,
  () => {
    selection.value = undefined
    formulas.value = undefined
  },
)
onMounted(() => document.addEventListener('selectionchange', getSelection))
onBeforeUnmount(() => document.removeEventListener('selectionchange', getSelection))
</script>
<template>
  <section class="reader" :aria-label="t('论文阅读', 'Paper')" :aria-busy="opening || busy">
    <header class="reader-top">
      <div class="stepper">
        <button class="text return" :title="returnLabel" :aria-label="returnLabel" @click="closeReader">
          <X v-if="split && shownTotal !== 1" />
          <template v-else>
            <ArrowLeft />
            <span :class="{ 'comparison-return': inComparison }">
              {{ (inComparison || split) && wide ? returnLabel : t('返回', 'Back') }}
            </span>
          </template>
        </button>
        <template v-if="paperPosition >= 0 && shownTotal > 1">
          <span class="vline"></span>
          <button
            class="icon"
            :aria-label="t('上一篇', 'Previous paper')"
            :title="t('上一篇', 'Previous paper')"
            :disabled="busy || paperPosition === 0"
            @click="step(-1)"
          >
            <ChevronLeft />
          </button>
          <span class="ordinal">
            {{ count(paperPosition + 1) }}
            <span aria-hidden="true">/</span>
            <span class="sr">{{ t('，共', ' of ') }}</span>
            {{ count(shownTotal) }}
          </span>
          <button
            class="icon"
            :aria-label="t('下一篇', 'Next paper')"
            :title="t('下一篇', 'Next paper')"
            :disabled="busy || paperPosition === shownTotal - 1"
            @click="step(1)"
          >
            <ChevronRight />
          </button>
        </template>
        <span v-else-if="paperPosition < 0 && p && (inSearch || split)" class="outside">
          {{
            inSearch ? t('不在当前结果中', 'Outside results') : t('不在当前清单中', 'Outside this list')
          }}
        </span>
      </div>
      <button
        v-if="p && pastTitle"
        class="reader-jump"
        :title="p.title"
        :aria-label="t('返回题名 ', 'Back to title ') + p.title"
        @click="toTitle"
      >
        <span lang="en"><PaperText :text="p.title" math /></span>
        <ArrowUp />
      </button>
      <div v-if="p" class="reader-tools">
        <button
          class="icon paper-options"
          :aria-label="t('论文操作', 'Paper actions')"
          :title="t('论文操作', 'Paper actions')"
          @click="usePaper('actions')"
        >
          <Ellipsis />
        </button>
        <button
          v-if="wide && !inComparison"
          class="icon"
          :title="focused ? t('退出专注', 'Exit focus') : t('专注阅读', 'Focus mode')"
          :aria-label="t('专注阅读', 'Focus mode')"
          :aria-pressed="focused"
          @click="toggleFocus"
        >
          <Minimize2 v-if="focused" />
          <Maximize2 v-else />
        </button>
        <button
          class="text"
          :aria-label="t('笔记', 'Notes')"
          :class="{ on: entry?.note }"
          @click="notes?.bring()"
        >
          <NotebookPen />
          <span>{{ t('笔记', 'Notes') }}</span>
        </button>
        <button
          class="button save-paper"
          :aria-pressed="!!entry?.saved"
          :class="{ on: entry?.saved }"
          @click="toggleSave(p, info!.snapshot)"
        >
          <BookmarkCheck v-if="entry?.saved" />
          <Bookmark v-else />
          {{ entry?.saved ? t('已收藏', 'Saved') : t('收藏', 'Save') }}
        </button>
      </div>
    </header>
    <div v-if="readerProblem && !missingRecord" class="reader-error notice">
      <span role="alert">{{ issue(readerProblem.cause) }}</span>
      <button class="link" @click="readerProblem.retry()">{{ t('重试', 'Retry') }}</button>
      <button
        v-if="p"
        class="icon"
        :aria-label="t('关闭提示', 'Dismiss')"
        @click="readerProblem = undefined"
      >
        <X />
      </button>
    </div>
    <div ref="pane" class="reader-body scroll" tabindex="0" :aria-label="t('阅读区', 'Paper content')">
      <article :key="card?.id" class="reader-page" :class="{ bilingual: canPair && show }">
        <div class="reader-paper">
          <template v-if="card">
            <button v-if="preview" class="link" @click="openPaper(card.id)">
              {{ t('预览中 · 打开论文', 'Preview · Open paper') }}
              <ChevronRight />
            </button>
            <div class="metadata">
              <span class="venue">
                <mark v-if="localFilter?.plain.test(card.venue + ' ' + card.year)">
                  {{ card.venue }} {{ card.year }}
                </mark>
                <template v-else>{{ card.venue }} {{ card.year }}</template>
              </span>
              <span v-if="card.track && card.track !== 'Main'">{{ card.track }}</span>
              <span v-if="card.presentation && card.presentation !== card.track">
                {{ card.presentation }}
              </span>
            </div>
            <h1 id="reader-title" ref="heading" lang="en" tabindex="-1">
              <PaperText :text="card.title" :hits="marks?.titleHits || []" math />
            </h1>
            <p
              v-if="translation && !translation.retainedOnly && translation.title !== card.title"
              class="translation-title"
            >
              <span class="translation-label">{{ t('机译', 'Machine translation') }}</span>
              <span lang="zh-CN">
                <PaperText
                  :text="translation.title"
                  :hits="localMarks(translation.title, translationFilter)"
                  math
                />
              </span>
            </p>
            <p v-if="translationProblem === 'storage'" role="status" class="hint translation-mismatch">
              {{ t('暂时无法读取已存译文。', 'Saved translations unavailable.') }}
              <button class="link" @click="translationRevision++">{{ t('重试', 'Retry') }}</button>
            </p>
            <p
              v-else-if="translationProblem === 'mismatch'"
              role="status"
              class="hint translation-mismatch"
            >
              {{
                t(
                  '这份译文与当前原文不匹配，仅显示原文。',
                  'The saved translation does not match this version. Showing the original.',
                )
              }}
            </p>
            <p class="for-print" lang="en">{{ card.authors.join(', ') }}</p>
            <p class="author-list">
              <AuthorNames :names="card.authors" :hits="marks?.authorHits || []" :limit="12" />
            </p>
            <p v-if="card.topic && marks?.topicHits.length" class="matched-topic">
              {{ t('研究方向', 'Topic') }} ·
              <PaperText :text="card.topic" :hits="marks.topicHits" topic />
            </p>
            <div v-if="['withdrawn', 'retracted'].includes(card.status)" class="notice">
              {{ statusLabel(card.status) }}
              <a v-if="p?.evidence.notice" :href="p.evidence.notice" target="_blank" rel="noreferrer">
                {{ t('查看公告', 'View notice') }}
              </a>
            </div>
          </template>
          <p v-if="missingRecord" class="reader-feedback" role="status">
            {{
              t(
                '当前目录未收录此论文。仍可编辑和导出笔记。',
                'This paper is absent from the current catalog. You can still edit and export your notes.',
              )
            }}
          </p>
          <div v-else-if="!p && !readerProblem" class="reader-feedback" role="status">
            <LoaderCircle class="activity-indicator" aria-hidden="true" />
            {{ t('正在加载论文详情…', 'Loading paper details…') }}
          </div>
          <template v-if="p">
            <div class="paper-actions" :inert="restoringSearch && busy">
              <a
                v-if="p.pdf_url"
                class="button primary"
                :href="p.pdf_url"
                target="_blank"
                rel="noopener noreferrer"
              >
                <FileText />
                PDF
                <ArrowUpRight />
              </a>
              <a
                class="button"
                :class="{ primary: !p.pdf_url }"
                :href="p.url"
                target="_blank"
                rel="noopener noreferrer"
              >
                {{
                  p.evidence.doi_unresolved_on
                    ? t('DBLP 书目', 'DBLP record')
                    : t('论文主页', 'Paper page')
                }}
                <ArrowUpRight />
              </a>
              <div class="paper-tools">
                <button class="text" @click="usePaper('cite')">
                  <Quote />
                  {{ t('引用', 'Cite') }}
                </button>
                <button
                  class="text"
                  :class="{ on: compare }"
                  :aria-pressed="!!compare"
                  @click="toggleCompare(p.id)"
                >
                  <Check v-if="compare" />
                  <Columns2 v-else />
                  {{ t('比较', 'Compare') }}
                </button>
                <button class="text" :class="{ on: !!task }" @click="usePaper('translate')">
                  <Languages />
                  {{ translationAction }}
                </button>
              </div>
            </div>
            <div
              v-if="recentPdf || recentText"
              class="row ready-translations"
              :inert="restoringSearch && busy"
            >
              <button
                v-if="recentText"
                class="link"
                :disabled="fetchingText || readingPdf"
                @click="openSummary"
              >
                {{ t('摘要对照', 'Compare abstract') }}
              </button>
              <PdfEditions
                v-if="recentPdf"
                :card="p"
                :recent-pdf="recentPdf"
                :disabled="fetchingText"
                @pending="readingPdf = $event"
              />
              <span v-if="fetchingText" class="row hint" role="status">
                <LoaderCircle class="activity-indicator" />
                {{ t('读取中', 'Loading') }}
              </span>
            </div>
            <section class="abstract-block" :class="{ 'has-translation': canPair }">
              <div v-if="p.abstract" class="abstract-head" :class="{ searchable: matchCount }">
                <h2>
                  {{
                    p.evidence.abstract?.provider === 'arxiv'
                      ? t('预印本摘要', 'Preprint abstract')
                      : t('摘要', 'Abstract')
                  }}
                </h2>
                <div
                  class="reading-language"
                  v-if="canPair"
                  role="group"
                  :aria-label="t('阅读内容', 'Abstract view')"
                >
                  <button :aria-pressed="!show" @click="show = false">
                    {{
                      p.evidence.abstract?.provider === 'arxiv'
                        ? t('预印本', 'Preprint')
                        : t('原文', 'Original')
                    }}
                  </button>
                  <button :aria-pressed="show" @click="show = true">
                    <span class="dual-label">{{ t('中英对照', 'Side by side') }}</span>
                    <span class="single-label">{{ t('机器译文', 'Translation') }}</span>
                  </button>
                </div>
                <div
                  v-if="matchCount"
                  class="locate"
                  role="group"
                  :aria-label="t('定位摘要命中', 'Find matches in abstract')"
                >
                  <button
                    class="icon highlight"
                    :aria-pressed="highlightAll"
                    :aria-label="t('高亮全部命中', 'Highlight all matches')"
                    :title="
                      highlightAll
                        ? t('只标记当前命中', 'Highlight only the current match')
                        : t('高亮全部命中', 'Highlight all matches')
                    "
                    @click="highlightAll = !highlightAll"
                  >
                    <Highlighter />
                  </button>
                  <span role="status" aria-atomic="true">
                    {{
                      matchPos < 0
                        ? t(matchCount + ' 处', matchCount === 1 ? '1 match' : matchCount + ' matches')
                        : matchPos + 1 + ' / ' + matchCount
                    }}
                  </span>
                  <button
                    v-if="matchCount > 1"
                    class="icon"
                    :aria-label="t('上一处命中', 'Previous match')"
                    :title="t('上一处命中', 'Previous match')"
                    @click="moveMatch(-1)"
                  >
                    <ChevronUp />
                  </button>
                  <button
                    class="icon"
                    :aria-label="t('下一处命中', 'Next match')"
                    :title="t('下一处命中', 'Next match')"
                    @click="moveMatch(1)"
                  >
                    <ChevronDown />
                  </button>
                </div>
                <div class="font-pair">
                  <button
                    class="icon browse-formulas"
                    :aria-label="t('浏览摘要公式', 'Browse abstract formulas')"
                    :title="t('浏览摘要公式', 'Browse abstract formulas')"
                    aria-haspopup="dialog"
                    @click="browseFormulas()"
                  >
                    <Sigma />
                  </button>
                  <button
                    :disabled="readerSize <= 15"
                    :aria-label="t('A− 缩小正文', 'A− Smaller text')"
                    @click="readerSize--"
                  >
                    A−
                  </button>
                  <button
                    :disabled="readerSize >= 24"
                    :aria-label="t('A+ 放大正文', 'A+ Larger text')"
                    @click="readerSize++"
                  >
                    A+
                  </button>
                </div>
              </div>
              <div class="abstract-pair" @click="browseFormulas" @keydown.enter="browseFormulas">
                <div class="original-block">
                  <p
                    v-if="p.abstract"
                    ref="abstract"
                    class="abstract"
                    :class="{ 'current-only': !highlightAll }"
                    lang="en"
                  >
                    <PaperText :text="p.abstract" :hits="matched" math links />
                  </p>
                  <p v-else class="missing">{{ scopeText }}</p>
                  <AbstractSource :paper="p" />
                </div>
                <section
                  v-if="translation && (!canPair || show)"
                  class="translation-block"
                  :aria-label="t('翻译结果', 'Translation result')"
                >
                  <p v-if="translation.retainedOnly" class="notice">
                    {{ t('本次只保留了原文。', 'Only original content was retained.') }}
                  </p>
                  <p v-for="(item, i) in translation.signals" :key="i" class="hint">
                    {{ reasonText(item) }}
                  </p>
                  <p
                    v-if="canPair && translation.abstract"
                    ref="translated"
                    lang="zh-CN"
                    class="abstract"
                  >
                    <PaperText
                      :text="translation.abstract"
                      :hits="localMarks(translation.abstract, translationFilter, 'abstract')"
                      math
                    />
                  </p>
                  <p v-if="!translation.retainedOnly" class="hint">
                    {{ translation.model }} ·
                    {{
                      t(
                        '仅供参考，未经人工语义核对。请对照原文。',
                        'For reference only. Not reviewed by a human.',
                      )
                    }}
                  </p>
                </section>
              </div>
            </section>
            <footer class="for-print print-source">
              <p v-if="p.doi">DOI {{ p.doi }}</p>
              <p>{{ p.url }}</p>
              <p>{{ p.id }} · AI Conference Papers · {{ info!.release }}</p>
            </footer>
            <details class="source-list" :open="sourceOpen">
              <summary>
                {{ t('论文信息', 'Paper details') }}
                <ChevronDown />
              </summary>
              <dl>
                <template v-for="[key, value] in rows" :key="key">
                  <dt>{{ key }}</dt>
                  <dd>
                    <a
                      v-if="value === p.doi && !p.evidence.doi_unresolved_on"
                      :href="'https://doi.org/' + value"
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      {{ value }}
                    </a>
                    <template v-else>{{ value }}</template>
                    <button
                      v-if="value === p.id || value === p.doi || value === p.openreview_id"
                      class="icon mini"
                      :aria-label="t('复制 ', 'Copy ') + key"
                      @click="copyID(value)"
                    >
                      <Copy />
                    </button>
                  </dd>
                </template>
                <template v-if="p.evidence.preprint">
                  <dt>{{ t('预印本', 'Preprint') }}</dt>
                  <dd>
                    <a :href="p.evidence.preprint" target="_blank" rel="noreferrer">
                      arXiv {{ p.evidence.preprint.split('/').at(-1) }}
                    </a>
                  </dd>
                </template>
                <template v-if="p.evidence.notice && !['withdrawn', 'retracted'].includes(p.status)">
                  <dt>{{ t('订正依据', 'Correction') }}</dt>
                  <dd>
                    <a :href="p.evidence.notice" target="_blank" rel="noreferrer">
                      {{
                        p.evidence.notice.startsWith('https://arxiv.org/')
                          ? t('预印本记录', 'Preprint record')
                          : p.evidence.abstract?.provider === 'publisher_pdf'
                            ? t('摘要核对', 'Abstract checked')
                            : t('书目核对', 'Record checked')
                      }}
                      · {{ p.evidence.effective_on }}
                    </a>
                  </dd>
                </template>
              </dl>
            </details>
          </template>
        </div>
        <NotePad
          v-if="noteRecord"
          ref="notes"
          :card="noteRecord.card"
          :source="p"
          :snapshot="noteRecord.snapshot"
        />
        <footer v-if="p" class="reader-end">
          <button class="text" @click="markRead(p, info!.snapshot)">
            {{ entry?.read ? t('标为未读', 'Mark unread') : t('标为已读', 'Mark read') }}
          </button>
          <button
            v-if="paperPosition >= 0 && paperPosition < shownTotal - 1"
            class="button"
            @click="step(1)"
          >
            {{ t('下一篇', 'Next paper') }}
            <ChevronRight />
          </button>
          <button v-else class="button" @click="closeReader">
            {{ returnLabel }}
          </button>
        </footer>
      </article>
      <FormulaReader
        v-if="formulas"
        :items="formulas.items"
        :start="formulas.start"
        @close="closeFormulas"
        @excerpt="excerpt"
      />
      <button
        class="button primary excerpt"
        v-if="selection"
        @pointerdown.prevent
        @click="excerpt(selection)"
      >
        <NotebookPen />
        {{
          selection.machine
            ? t('摘录机译到笔记', 'Add translation to notes')
            : t('摘录到笔记', 'Add to notes')
        }}
      </button>
    </div>
  </section>
</template>
