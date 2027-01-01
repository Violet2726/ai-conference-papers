<script setup lang="ts">
import FilePicker from '../ui/FilePicker.vue'
import PaperText from '../ui/PaperText.vue'
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { ClipboardCheck, Copy, Download, FileCheck2, ArrowUpRight } from '@lucide/vue'
import type { Review, Report } from '../../../contracts/catalog.ts'
import { CatalogFailure, fail } from '../../../contracts/catalog.ts'
import { catalog } from '../data/client.ts'
import { emptyQuery, queryFrom } from '../../../contracts/query.ts'
import { searchPath, review, parseReview } from '../data/exchange.ts'
import { formats } from '../../../contracts/formats.ts'
import type { Format } from '../../../contracts/formats.ts'
import {
  reviewState,
  route,
  result,
  info,
  go,
  sheet,
  selected,
  libraryOrder,
  catalogListIds,
  search,
  onlyUnread,
  readerId,
  inSearch,
} from '../workspace.ts'
import { comparing } from '../library/library.ts'
import { count, papers, copy, download, jsonFile, t, issue, citationFormat } from '../ui/preferences.ts'
import Modal from '../ui/Modal.vue'

const fromCompare = sheet.value === 'export-compare'
const isExport = fromCompare || sheet.value === 'export'
function dismiss() {
  sheet.value = fromCompare && comparing.value.length ? 'compare' : ''
}
const p = selected.value
const pin = info.value!.snapshot
const q = route.value.q
const subject = computed(() =>
  sheet.value === 'cite'
    ? t('引用论文', 'Cite paper')
    : sheet.value === 'review'
      ? t('打开复核文件', 'Open review')
      : isExport
        ? t('导出文献', 'Export papers')
        : t('分享检索', 'Share search'),
)
const done = ref(false),
  working = ref(false),
  error = ref('')
const controller = new AbortController()
onBeforeUnmount(() => controller.abort())
const format = ref<Format>('bibtex')
const labels: Record<Format | 'plain', string> = {
  plain: t('纯文本简引', 'Plain text'),
  bibtex: 'BibTeX',
  ris: 'RIS',
  'csl-json': 'CSL JSON',
  csv: 'CSV',
  jsonl: 'JSONL',
}
const extension = computed(() =>
  citationFormat.value === 'plain' ? 'txt' : formats[citationFormat.value],
)
const reference = ref('')
if (sheet.value === 'cite' && p)
  watch(
    citationFormat,
    async (format, _, onCleanup) => {
      const request = new AbortController()
      onCleanup(() => request.abort())
      reference.value = ''
      try {
        const value = await catalog.call('cite', { paper: p, format }, { signal: request.signal })
        if (!request.signal.aborted) reference.value = value
      } catch (e) {
        if (!request.signal.aborted) error.value = issue(e)
      }
    },
    { immediate: true },
  )
const text = ref<HTMLTextAreaElement>()
function saveCitation() {
  if (p)
    download(
      new Blob([reference.value], { type: 'text/plain;charset=utf-8' }),
      p.id + '.' + extension.value,
    )
}
async function clipboard(value: string) {
  done.value = await copy(value)
  if (!done.value) {
    text.value?.focus()
    text.value?.select()
    error.value = t('请选择文本手动复制。', 'Select and copy the text manually.')
  }
}
const range = ref<'page' | 'all' | 'library' | 'compare'>(
  fromCompare ? 'compare' : !inSearch.value ? 'library' : 'page',
)
const ids = computed(() =>
  range.value === 'library'
    ? catalogListIds.value
    : range.value === 'compare'
      ? comparing.value
      : range.value === 'page'
        ? result.value?.hits.map((h) => h.card.id)
        : undefined,
)
const total = computed(() => ids.value?.length ?? result.value?.publicTotal ?? 0)
const progress = ref(0)
const attach = ref(Boolean(readerId.value && !onlyUnread.value))
const link = computed(
  () =>
    new URL(
      searchPath(pin, q, attach.value && readerId.value ? readerId.value : undefined).slice(1),
      document.baseURI,
    ).href,
)
const shareable = computed(() => link.value.length <= 2000)
function reviewFile(scope: 'all' | 'current' | 'custom') {
  const chosen =
    scope === 'all'
      ? undefined
      : scope === 'current'
        ? result.value?.hits.map((h) => h.card.id)
        : ids.value
  // A comparison can span unrelated searches. A review subset, in contrast,
  // has already been checked against the file's public query.
  const conditions = scope === 'custom' && range.value === 'compare' ? emptyQuery() : q
  try {
    download(jsonFile(review(pin, conditions, chosen)), 'papers.review.json')
  } catch (e) {
    error.value = issue(e)
  }
}
async function exportData() {
  if (working.value) return
  const which = format.value
  working.value = true
  error.value = ''
  progress.value = 0
  try {
    const chosen = ids.value
    const out = await catalog.call(
      'export',
      { format: which, q, ...(chosen ? { ids: chosen } : {}) },
      {
        signal: controller.signal,
        progress: (n) => {
          progress.value = n
        },
      },
    )
    if (!controller.signal.aborted) {
      download(out.file, 'papers-' + out.count + '.' + formats[which])
      dismiss()
    }
  } catch (e) {
    if (controller.signal.aborted) return
    error.value =
      e instanceof CatalogFailure && e.code === 'DATA_INCOMPLETE'
        ? t(
            '部分论文资料无法读取，未生成文件。请检查网络或离线目录后重试。',
            'Some papers could not be loaded. No file was created. Check your connection or offline catalog and retry.',
          )
        : issue(e)
  } finally {
    working.value = false
  }
}
const doc = shallowRef<Review>(),
  report = shallowRef<Report>()
const different = computed(() => doc.value && doc.value.snapshot !== pin)
const requestText = computed(() => (doc.value ? JSON.stringify(doc.value.query, null, 2) : ''))
async function check(file: File) {
  working.value = true
  error.value = ''
  doc.value = undefined
  report.value = undefined
  try {
    if (file.size > 2 * 1024 * 1024) fail('INVALID_REVIEW')
    const parsed = parseReview(JSON.parse(await file.text()))
    if (controller.signal.aborted) return
    doc.value = parsed
    if (parsed.snapshot !== pin) return
    report.value = await catalog.call('review', parsed, { signal: controller.signal })
  } catch (e) {
    error.value =
      e instanceof SyntaxError ? t('文件内容不是有效的 JSON。', 'Not a valid JSON file.') : issue(e)
  } finally {
    working.value = false
  }
}
async function open() {
  const item = doc.value
  if (!item) return
  const rep = report.value
  if (different.value || item.selection === 'all') {
    sheet.value = ''
    await search(queryFrom(item.query))
    return
  }
  if (!rep) return
  working.value = true
  error.value = ''
  try {
    const hits = await catalog.call(
      'reviewHits',
      { ids: rep.matched, q: queryFrom(item.query) },
      { signal: controller.signal },
    )
    if (controller.signal.aborted) return
    if (hits.length !== rep.matched.length || hits.some((hit, i) => hit.card.id !== rep.matched[i]))
      fail('INTEGRITY_FAILED')
    reviewState.value = { document: item, report: rep, hits: new Map(hits.map((h) => [h.card.id, h])) }
    libraryOrder.value = []
    go('review')
  } catch (e) {
    if (!controller.signal.aborted) error.value = issue(e)
  } finally {
    working.value = false
  }
}
function resetFeedback() {
  done.value = false
  error.value = ''
}
</script>
<template>
  <Modal :title="subject" @close="dismiss">
    <div class="form-flow">
      <template v-if="sheet === 'cite' && p">
        <h3 lang="en"><PaperText :text="p.title" math /></h3>
        <label class="stack">
          {{ t('引用格式', 'Citation format') }}
          <select v-model="citationFormat" @change="resetFeedback">
            <option v-for="k in ['bibtex', 'ris', 'csl-json', 'plain'] as const" :key="k" :value="k">
              {{ labels[k] }}
            </option>
          </select>
        </label>
        <textarea
          v-if="reference"
          class="code"
          ref="text"
          :rows="citationFormat === 'plain' ? 7 : 9"
          :class="{ 'plain-citation': citationFormat === 'plain' }"
          :aria-label="labels[citationFormat]"
          readonly
          :value="reference"
          spellcheck="false"
        ></textarea>
        <p v-else-if="!error" role="status">{{ t('正在生成引用…', 'Formatting reference…') }}</p>
        <p class="hint">
          {{
            t(
              '题录来自当前目录。投稿前请核对出版信息与页码。',
              'Check publication details and page numbers at the source before submitting.',
            )
          }}
          <a :href="p.url" target="_blank" rel="noopener noreferrer">
            {{ t('查看原文', 'View source') }}
            <ArrowUpRight />
          </a>
        </p>
      </template>
      <template v-else-if="sheet === 'share'">
        <p class="muted">
          {{
            t(
              '链接包含目录版本、公开检索条件和排序。笔记、收藏、未读状态及译文不会分享。',
              'This shares the snapshot, public query and sort. It excludes notes, bookmarks, read state and translations.',
            )
          }}
        </p>
        <label v-if="readerId" class="choice">
          <input v-model="attach" type="checkbox" @change="done = false" />
          {{ t('附上正在阅读的论文', 'Include the open paper') }}
        </label>
        <textarea
          v-if="shareable"
          class="code"
          ref="text"
          :aria-label="t('检索链接', 'Search link')"
          readonly
          rows="5"
          :value="link"
        ></textarea>
        <p v-else class="hint">
          {{
            t(
              '链接太长。下载复核文件即可保留本次检索。',
              'Link too long. Download a review file instead.',
            )
          }}
        </p>
        <p v-if="onlyUnread" class="notice">
          {{
            t(
              '链接使用公开结果，未读筛选仅在本机生效。',
              'The link opens public results without the local unread filter.',
            )
          }}
        </p>
        <section class="setting-group">
          <h3>{{ t('交给他人或 Agent 复核', 'Review file') }}</h3>
          <p class="hint">
            {{
              t(
                '文件只记录公开条件与选定论文的 ID。它不能替代私人备份。',
                'Stores public criteria and optional paper IDs. No private backup data.',
              )
            }}
          </p>
          <div class="row">
            <button class="button" @click="reviewFile('all')">
              <Download />
              {{ t('整个检索', 'Entire search') }}
            </button>
            <button v-if="result?.hits.length" class="button" @click="reviewFile('current')">
              {{ t('当前页', 'Current page') }} · {{ papers(result.hits.length) }}
            </button>
          </div>
        </section>
      </template>
      <template v-else-if="isExport">
        <label class="stack">
          {{ t('导出范围', 'What to export') }}
          <select v-model="range" :disabled="working" @change="resetFeedback">
            <option v-if="inSearch" value="page">{{ t('当前页', 'Current page') }}</option>
            <option v-if="inSearch" value="all">{{ t('全部公开结果', 'All public results') }}</option>
            <option v-if="route.view === 'library' || route.view === 'review'" value="library">
              {{ t('当前清单', 'Current list') }}
            </option>
            <option v-if="comparing.length" value="compare">{{ t('已选比较', 'Comparison') }}</option>
          </select>
        </label>
        <label class="stack">
          {{ t('文件格式', 'File format') }}
          <select v-model="format" :disabled="working" @change="resetFeedback">
            <option v-for="(_, k) in formats" :value="k" :key="k">{{ labels[k] }}</option>
          </select>
        </label>
        <p v-if="onlyUnread && range === 'all'" class="notice">
          {{
            t(
              '全部公开结果不使用本机的未读筛选。',
              'Exporting all public results ignores the local unread filter.',
            )
          }}
        </p>
        <p class="hint">
          {{
            t(
              '仅导出当前目录的公开论文资料，保留原始作者顺序。文件不含私人笔记或译文。',
              'Public catalog data only, in the original author order. Notes and translations stay private.',
            )
          }}
        </p>
        <p class="hint" v-if="range === 'library' && libraryOrder.length > total">
          {{
            t(
              '另有 ' + count(libraryOrder.length - total) + ' 篇题录来自其他目录版本，未列入此次导出。',
              'Excluded records from other catalog versions (' +
                count(libraryOrder.length - total) +
                ').',
            )
          }}
        </p>
        <p class="hint" v-if="range === 'library' && route.view === 'review'">
          {{
            t(
              '复核文件保留原检索条件和当前清单的顺序。文件说明与清单内查找的文字不会转发。',
              'The review keeps the original query and current order. The file note and local filter text are omitted.',
            )
          }}
        </p>
        <p class="hint" v-if="total > 1000">
          {{
            t(
              '将逐批读取目录，完成前请保持页面打开。取消不会生成残缺文件。',
              'Keep this tab open while the export is prepared. Cancelling will discard the partial output.',
            )
          }}
        </p>
        <button
          v-if="ids?.length && ids.length <= 5000"
          class="link align-left"
          :disabled="working"
          @click="reviewFile('custom')"
        >
          <FileCheck2 />
          {{ t('下载这些论文的复核文件', 'Download a review with these IDs') }}
        </button>
        <div v-if="working">
          <progress
            :value="progress || undefined"
            :max="total"
            :aria-label="t('导出进度', 'Export progress')"
          ></progress>
          <p class="hint" role="status">
            {{
              progress
                ? count(progress) + ' / ' + count(total)
                : t('正在读取和核验论文资料…', 'Loading and verifying papers…')
            }}
          </p>
        </div>
      </template>
      <template v-else-if="sheet === 'review'">
        <p class="muted">
          {{
            t(
              '选择本产品或 confpapers 导出的 review 文件。只在浏览器内核对，不上传文件，也不改变阅读清单。',
              'Check a review file exported here or by confpapers. Your file stays on this device. Your reading list is unchanged.',
            )
          }}
        </p>
        <FilePicker
          :label="t('选择复核文件', 'Choose review file')"
          accept=".json,application/json"
          :disabled="working"
          @pick="check"
        />
        <p v-if="working" role="status">
          {{ t('正在核对目录和论文…', 'Checking the snapshot and papers…') }}
        </p>
        <template v-if="doc">
          <p v-if="different" class="notice">
            {{
              t(
                '文件的目录版本不在本站。可以在当前目录重查检索条件，原清单不会被视为已核对。',
                'The original snapshot is unavailable. You can search this catalog, but the selection cannot be verified.',
              )
            }}
          </p>
          <p v-else-if="report && doc.selection === 'all'">
            {{ t('检索条件有效，共 ', 'Verified search · ') + papers(report.count) }}
          </p>
          <dl v-else-if="report" class="facts">
            <dt>{{ t('符合条件', 'Verified') }}</dt>
            <dd>{{ report.matched.length }}</dd>
            <dt>{{ t('重复', 'Duplicates') }}</dt>
            <dd>{{ report.duplicate.length }}</dd>
            <dt>{{ t('未收录', 'Missing') }}</dt>
            <dd>{{ report.missing.length }}</dd>
            <dt>{{ t('不符合检索条件', 'Outside query') }}</dt>
            <dd>{{ report.outside.length }}</dd>
          </dl>
          <p v-if="doc.reason" class="hint">{{ t('文件说明', 'File note') }} · {{ doc.reason }}</p>
          <details>
            <summary>{{ t('查看检索条件与版本', 'Query and snapshot') }}</summary>
            <pre class="code">{{ requestText }}</pre>
            <p class="hint">{{ doc.snapshot }}</p>
          </details>
        </template>
        <button class="link align-left" v-if="reviewState" @click="go('review')">
          {{ t('返回已打开的复核清单', 'Return to open review') }}
        </button>
      </template>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
    </div>
    <template #actions>
      <button v-if="sheet === 'cite' && p" class="button" :disabled="!reference" @click="saveCitation">
        <Download />
        {{ t('下载', 'Download') }}
      </button>
      <button
        v-if="sheet === 'cite' || (sheet === 'share' && shareable)"
        class="button primary"
        :disabled="sheet === 'cite' && !reference"
        @click="clipboard(sheet === 'cite' ? reference : link)"
      >
        <ClipboardCheck v-if="done" />
        <Copy v-else />
        {{
          done
            ? t('已复制', 'Copied')
            : sheet === 'cite'
              ? t('复制引用', 'Copy citation')
              : t('复制链接', 'Copy link')
        }}
      </button>
      <button v-if="isExport || sheet === 'review'" class="text" @click="dismiss">
        {{ t('取消', 'Cancel') }}
      </button>
      <button v-if="isExport" class="button primary" :disabled="!total || working" @click="exportData">
        <Download />
        {{ working ? t('正在导出…', 'Exporting…') : t('导出 ', 'Export ') + papers(total) }}
      </button>
      <button
        v-if="sheet === 'review'"
        class="button primary"
        :disabled="(!report && !different) || working"
        @click="open"
      >
        {{ different ? t('在当前目录重查', 'Run in this snapshot') : t('打开结果', 'Open results') }}
      </button>
    </template>
  </Modal>
</template>
