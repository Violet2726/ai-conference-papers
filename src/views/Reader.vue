<script setup lang="ts">
import { reasonText } from '../translation/status.ts'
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
  TextSearch,
  ChevronDown,
  Copy,
  Highlighter,
  Ellipsis,
} from '@lucide/vue'
import {
  current,
  result,
  closeReader,
  readerId,
  readerProblem,
  opening,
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
  findAuthor,
  inSearch,
  inComparison,
} from '../workspace.ts'
import { toggleSave, items, toggleCompare, comparing, markRead } from '../library/library.ts'
import { t, issue, readerSize, wide, copy, notify } from '../ui/preferences.ts'
import PaperText from '../ui/PaperText.vue'
import { rememberPosition } from '../library/position.ts'
import NotePad from './NotePad.vue'
import { latestFor, translationRevision, showTranslation } from '../library/translations.ts'
import type { Translation } from '../library/library.ts'
import type { Match } from '../data/types.ts'
const p = computed(() => current.value?.paper)
const translation = ref<Translation>()
const show = ref(false)
watch(
  [() => p.value?.id, translationRevision, showTranslation],
  async ([id], _, cleanup) => {
    let stale = false
    cleanup(() => {
      stale = true
    })
    if (!p.value || !id) {
      translation.value = undefined
      show.value = false
      return
    }
    if (translation.value?.paperId !== id) {
      translation.value = undefined
      show.value = false
    }
    try {
      const value = await latestFor(p.value)
      if (stale) return
      translation.value = value
      if (value && showTranslation.value === id) {
        show.value = true
        showTranslation.value = ''
      }
    } catch {
      if (!stale) translation.value = undefined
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
rememberPosition(pane, () => p.value?.id)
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
// Reuse the visible row's ranges, including repeated words and phrases.
const titleMatches = computed(() =>
  inSearch.value ? (result.value?.hits.find((h) => h.card.id === p.value?.id)?.titleHits ?? []) : [],
)
const matched = computed(
  () => current.value?.matches.filter((m): m is Match => m.field === 'abstract') || [],
)
const matchPos = ref(-1)
const selection = ref('')
const showAllAuthors = ref(false)
const sourceOpen = computed(() => !!p.value && !p.value.abstract)
const scopeText = computed(() =>
  p.value?.evidence.missing.abstract === 'withheld_rights'
    ? t(
        '当前目录仅提供该论文的书目信息。摘要请在出版页查看。',
        'This catalog can share bibliographic details only. Read the abstract at the publisher.',
      )
    : t(
        '本条记录没有提供摘要，请在原始来源核对。',
        'No abstract was supplied. Check the original source.',
      ),
)
function getSelection() {
  const s = window.getSelection()
  const valid =
    s &&
    s.anchorNode &&
    s.focusNode &&
    abstract.value?.contains(s.anchorNode) &&
    abstract.value?.contains(s.focusNode)
  selection.value = valid ? s.toString().trim().slice(0, 3600) : ''
}
function excerpt() {
  const text = selection.value
  window.getSelection()?.removeAllRanges()
  if (text) notes.value?.bring(text)
  selection.value = ''
}
function nextMatch() {
  const marks = abstract.value?.querySelectorAll('mark')
  if (marks?.length) {
    marks[matchPos.value]?.removeAttribute('data-current')
    matchPos.value = (matchPos.value + 1) % marks.length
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
  if (!p.value) return
  selected.value = p.value
  sheet.value = action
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
        ['OpenReview', p.value.openreview_id],
        [t('论文类别', 'Track'), p.value.track],
        [t('研究方向', 'Topic'), p.value.topic],
        [t('来源核验', 'Source checked'), p.value.evidence.observed_on],
        [t('收录状态', 'Status'), p.value.status],
      ].filter((x) => !!x[1]) as [string, string][])
    : [],
)
watch(
  () => p.value?.id,
  () => {
    showAllAuthors.value = false
    matchPos.value = -1
    selection.value = ''
  },
)
onMounted(() => document.addEventListener('selectionchange', getSelection))
onBeforeUnmount(() => document.removeEventListener('selectionchange', getSelection))
</script>
<template>
  <section class="reader" :aria-label="t('论文阅读', 'Paper')" :aria-busy="opening">
    <header class="reader-top">
      <div class="stepper">
        <button class="text return" :title="returnLabel" :aria-label="returnLabel" @click="closeReader">
          <X v-if="split" />
          <ArrowLeft v-else />
          <span v-if="!split" :class="{ 'comparison-return': inComparison }">
            {{ inComparison && wide ? returnLabel : t('返回', 'Back') }}
          </span>
        </button>
        <span class="vline"></span>
        <template v-if="paperPosition >= 0">
          <button
            class="icon"
            :aria-label="t('上一篇', 'Previous paper')"
            :title="t('上一篇', 'Previous paper')"
            :disabled="opening || paperPosition === 0"
            @click="step(-1)"
          >
            <ChevronLeft />
          </button>
          <button
            class="icon"
            :aria-label="t('下一篇', 'Next paper')"
            :title="t('下一篇', 'Next paper')"
            :disabled="opening || paperPosition === shownTotal - 1"
            @click="step(1)"
          >
            <ChevronRight />
          </button>
        </template>
        <span v-else-if="p && (inSearch || split)" class="outside">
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
        <span lang="en">{{ p.title }}</span>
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
    <div ref="pane" class="reader-body scroll" tabindex="0" :aria-label="t('阅读区', 'Paper content')">
      <div v-if="readerProblem" class="blank">
        <h2>{{ t('无法打开论文', 'Paper unavailable') }}</h2>
        <p>{{ issue(readerProblem) }}</p>
        <button class="button" @click="readerId && openPaper(readerId)">{{ t('重试', 'Retry') }}</button>
      </div>
      <div v-else-if="!p" class="blank" role="status">{{ t('打开论文中…', 'Opening paper…') }}</div>
      <article v-else :key="p.id" class="reader-page">
        <button v-if="preview" class="link" @click="openPaper(p.id)">
          {{ t('预览中 · 打开论文', 'Preview · Open paper') }}
          <ChevronRight />
        </button>
        <div class="metadata">
          <span class="venue">{{ p.venue }} {{ p.year }}</span>
          <span v-if="p.track && p.track !== 'Main'">{{ p.track }}</span>
          <span v-if="p.presentation && p.presentation !== p.track">{{ p.presentation }}</span>
        </div>
        <h1 id="reader-title" ref="heading" lang="en" tabindex="-1">
          <PaperText :text="p.title" :hits="titleMatches" math />
        </h1>
        <p class="for-print" lang="en">{{ p.authors.join(', ') }}</p>
        <p class="author-list">
          <template v-for="(author, i) in p.authors.slice(0, showAllAuthors ? undefined : 12)" :key="i">
            <template v-if="i">{{ ', ' }}</template>
            <button
              :title="t('在全库查找署名 ', 'Find this name across the catalog ') + author"
              lang="en"
              @click="findAuthor(author)"
            >
              {{ author }}
            </button>
          </template>
          <button
            v-if="p.authors.length > 12 && !showAllAuthors"
            class="link"
            @click="showAllAuthors = true"
            :aria-expanded="false"
          >
            {{ t('等 ' + p.authors.length + ' 位作者', 'Show all ' + p.authors.length + ' authors') }}
          </button>
          <button
            v-else-if="showAllAuthors"
            class="link"
            :aria-expanded="true"
            @click="showAllAuthors = false"
          >
            {{ t('收起作者', 'Show fewer authors') }}
          </button>
        </p>
        <div v-if="['withdrawn', 'retracted'].includes(p.status) || p.evidence.notice" class="notice">
          {{ p.status }} · {{ p.evidence.notice }}
        </div>
        <div class="paper-actions">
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
            {{ t('论文主页', 'Paper page') }}
            <ArrowUpRight />
          </a>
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
            {{ compare ? t('已选', 'Selected') : t('比较', 'Compare') }}
          </button>
          <button
            v-if="translation"
            class="text"
            :class="{ on: show }"
            :aria-pressed="show"
            @click="show = !show"
          >
            <Languages />
            {{ show ? t('收起译文', 'Hide translation') : t('查看译文', 'Show translation') }}
          </button>
          <button v-else class="text" @click="usePaper('translate')">
            <Languages />
            {{ t('翻译', 'Translate') }}
          </button>
        </div>
        <section v-if="translation && show" class="translation-block">
          <div class="section-heading">
            <h2>{{ t('机器译文', 'Machine translation') }}</h2>
            <button class="text" @click="usePaper('translate')">
              {{ t('翻译与任务', 'Translation and jobs') }}
            </button>
          </div>
          <p v-if="translation.retainedOnly" class="notice">
            {{ t('本次只保留了原文。', 'Only original content was retained.') }}
          </p>
          <p v-for="(item, i) in translation.signals" :key="i" class="hint">{{ reasonText(item) }}</p>
          <h3 lang="zh-CN">{{ translation.title }}</h3>
          <p v-if="translation.abstract" lang="zh-CN" class="abstract">{{ translation.abstract }}</p>
          <p class="hint">
            {{ translation.model }} ·
            {{
              t(
                '仅供参考，未经人工语义核对。请对照原文。',
                'For reference only. Not reviewed by a human.',
              )
            }}
          </p>
        </section>
        <section class="abstract-block">
          <div class="abstract-head">
            <h2>
              {{
                !p.abstract
                  ? t('原文', 'Original')
                  : show && translation
                    ? t('原文摘要', 'Original abstract')
                    : t('摘要', 'Abstract')
              }}
            </h2>
            <button
              v-if="matched.length"
              class="text locate"
              :aria-label="t('定位命中', 'Find matches')"
              @click="nextMatch"
            >
              <TextSearch />
              <span>{{ t('定位命中', 'Find matches') }}</span>
            </button>
            <div v-if="p.abstract" class="font-pair">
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
          <p v-if="p.abstract" ref="abstract" class="abstract" lang="en">
            <PaperText :text="p.abstract" :hits="matched" math />
          </p>
          <p v-else class="missing">
            {{ scopeText }}
            <a :href="p.url" rel="noopener noreferrer" target="_blank">
              {{ t('查看原始来源', 'View source') }}
              <ArrowUpRight />
            </a>
          </p>
          <p v-if="p.abstract && p.evidence.abstract.license" class="attribution">
            <a :href="p.url" target="_blank" rel="noopener noreferrer">{{ p.venue }} {{ p.year }}</a>
            <template v-if="p.evidence.abstract.license.includes('creativecommons.org/licenses/by/4.0')">
              ·
              <a
                href="https://creativecommons.org/licenses/by/4.0/"
                target="_blank"
                rel="noopener noreferrer"
              >
                CC BY 4.0
              </a>
            </template>
            <template v-else>· {{ p.evidence.abstract.license }}</template>
            <span>· {{ t('原文排版已规范化', 'Text layout normalized') }}</span>
          </p>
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
                {{ value }}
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
          </dl>
          <a :href="p.url" rel="noopener noreferrer" target="_blank">{{ p.url }}</a>
        </details>
        <NotePad ref="notes" :paper="p" :snapshot="info!.snapshot" />
        <footer class="reader-end">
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
      <button class="button primary excerpt" v-if="selection" @pointerdown.prevent @click="excerpt">
        <Highlighter />
        {{ t('摘录到笔记', 'Add to notes') }}
      </button>
    </div>
  </section>
</template>
