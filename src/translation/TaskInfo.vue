<script setup lang="ts">
import PaperText from '../ui/PaperText.vue'
import { onBeforeUnmount, ref, shallowRef, computed, watch } from 'vue'
import {
  Download,
  RefreshCw,
  Trash2,
  BookOpen,
  FileText,
  Columns2,
  ChevronRight,
  LoaderCircle,
  TriangleAlert,
  ArrowLeft,
  Plus,
  ArrowUpRight,
  Check,
} from '@lucide/vue'
import { t, count, download, language, fileSize, small } from '../ui/preferences.ts'
import {
  uploadInfo,
  cloudJobs,
  viewing,
  connection,
  paperOf,
  uploads,
  canResumeProgress,
  serviceMessage,
  serviceIssue,
  getPDF,
  getText,
  fetchTask,
  cancelJob,
  keepJob,
  remove,
} from './client.ts'
import { openDocument, prepareReader } from './reader.ts'
import { ongoing } from './contract.ts'
import {
  activity,
  follow,
  checkProgress,
  interrupted,
  openedPdfs,
  pdfPaperId,
  forgetPdf,
} from './activity.ts'
import { catalog } from '../data/client.ts'
import { isId } from '../data/types.ts'
import type { Task, TextArtifact, Output } from './contract.ts'
import {
  statusOf,
  phaseName,
  acceptsUpload,
  reasonText,
  sourceLabel,
  modelLabel,
  evidenceLabel,
  alignmentText,
  reviewPages,
  pageLabel,
  rangeOf,
  dollars,
  documentName,
  outputName,
  pdfName,
} from './status.ts'
import { sourceHash, showTranslation, storeTranslation } from '../library/translations.ts'
import { durable } from '../library/library.ts'
import { sheet, returnToPaper, visiblePaper, readerId } from '../workspace.ts'
import type { Paper } from '../data/types.ts'
const props = defineProps<{ initial: Task; paper?: Paper | undefined }>()
const emit = defineEmits<{
  history: [item?: Task]
  create: []
  again: [task: Task, paper: Paper | undefined, recovery?: 'upload' | 'resume' | 'repair']
}>()
const task = shallowRef(props.initial),
  text = shallowRef<TextArtifact>()
const error = ref(''),
  working = ref(false),
  ask = ref<'cancel' | 'delete' | ''>(''),
  attached = shallowRef<Paper>(),
  summaryStored = ref(false)
const lookupProblem = ref('')
const id = props.initial.id
const life = new AbortController()
if (connection.value?.cloud) viewing.value = id
watch(cloudJobs, (jobs, previous) => {
  if (!connection.value?.cloud) return
  const latest = jobs.find((j) => j.id === id)
  if (latest && latest !== task.value) task.value = latest
  if (!latest && previous.some((j) => j.id === id) && !working.value) {
    release()
    text.value = undefined
    forgetPdf(task.value)
    emit('history')
  }
})
const tracking = computed(() => activity.value?.id === id)
const paused = computed(() => tracking.value && interrupted.value)
watch(activity, (item) => {
  if (item?.id === id) task.value = item
})
type PdfKind = Exclude<Output, 'text'>
const inApp = !!connection.value?.cloud
const canOpen = inApp || navigator.pdfViewerEnabled
// A file keeps its own identity. A reading association is only navigation.
const related = computed(() => {
  const id = connection.value?.cloud ? paperOf(task.value) : pdfPaperId(task.value)
  if (!id) return
  return { id, card: attached.value ?? visiblePaper(id) }
})
function toReader() {
  if (!related.value) return
  sheet.value = ''
  void returnToPaper(related.value.id)
}
const fetching = ref<PdfKind>()
const received = ref(0)
const ready = shallowRef<{ kind: PdfKind; file: Blob; url: string }>()
function release() {
  if (ready.value?.url) URL.revokeObjectURL(ready.value.url)
  ready.value = undefined
}
onBeforeUnmount(() => {
  if (viewing.value === id) viewing.value = ''
  life.abort()
  release()
})
async function command(fn: () => Promise<void>) {
  if (working.value) return
  working.value = true
  error.value = ''
  try {
    await fn()
  } catch (e) {
    if (!life.signal.aborted) error.value = serviceIssue(e)
  } finally {
    working.value = false
  }
}
async function refresh() {
  if (tracking.value) {
    error.value = ''
    await checkProgress()
    return
  }
  await command(async () => {
    const item = await fetchTask(id, life.signal)
    if (!life.signal.aborted) task.value = item
  })
}
async function originalPaper() {
  lookupProblem.value = ''
  const { source, source_sha256 } = task.value
  // An upload identifies a file. Reusing its settings must not associate
  // a new file with whichever paper happened to open the job history.
  if (source.type === 'upload' && (!connection.value?.cloud || !source.reader_paper_id))
    return source.reader_paper_id === props.paper?.id ? props.paper : undefined
  const id = source.type === 'paper' ? source.paper_id : source.reader_paper_id
  if (!isId(id)) {
    lookupProblem.value = t('任务没有可核对的论文标识。', 'This job has no verifiable paper ID.')
    return
  }
  try {
    const paper =
      props.paper?.id === id
        ? props.paper
        : (await catalog.call('detail', { id }, { signal: life.signal })).paper
    if (paper.id === id && (source.type !== 'text' || source_sha256 === (await sourceHash(paper))))
      return paper
    lookupProblem.value = t(
      '原文版本与当前目录不同，译文未关联到论文。',
      'The source differs from this catalog. Translation kept separate.',
    )
  } catch {
    lookupProblem.value = t(
      '暂时无法从目录核对原文。',
      'Unable to check the source against this catalog.',
    )
  }
}
// A task reopened from another device may still be queued. Resolve its
// title now, while keeping local summary availability tied to the write.
if (
  connection.value?.cloud &&
  related.value &&
  !related.value.card &&
  !task.value.available_outputs.includes('text')
) {
  void originalPaper().then((p) => {
    if (!life.signal.aborted && p) attached.value = p
  })
}
function again(recovery?: 'upload' | 'resume' | 'repair') {
  void command(async () => {
    const paper = attached.value ?? (await originalPaper())
    if (!life.signal.aborted && !lookupProblem.value) emit('again', task.value, paper, recovery)
  })
}
async function getSummary() {
  await command(async () => {
    const result = text.value ?? (await getText(id, life.signal))
    if (life.signal.aborted) return
    text.value = result
    if (task.value.source.type !== 'text') return
    const source = attached.value ?? (await originalPaper())
    if (!source || life.signal.aborted) return
    try {
      await storeTranslation(source, task.value, result)
      attached.value = source
      summaryStored.value = true
    } catch {
      error.value = t(
        '译文已取回但本机保存失败，请先下载。',
        'Translation retrieved but not saved. Download a copy.',
      )
    }
  })
}
watch(
  task,
  (item) => {
    if (
      ready.value &&
      (item.artifact_state !== 'available' || !item.available_outputs.includes(ready.value.kind))
    )
      release()
    if (ongoing(item)) {
      if (activity.value !== item) follow(item)
      return
    }
    if (tracking.value) follow()
    const reader = pdfPaperId(item)
    if (reader && item.artifact_state === 'available') {
      if (!connection.value?.cloud) openedPdfs.set(reader, item.id)
    } else forgetPdf(item)
    if (ask.value === 'cancel') ask.value = ''
    if (item.artifact_state === 'available' && item.available_outputs.includes('text') && !text.value)
      void getSummary()
  },
  { immediate: true },
)
function keep() {
  void command(async () => {
    task.value = await keepJob(id)
  })
}
function act() {
  void command(async () => {
    const action = ask.value
    if (action === 'cancel') {
      const item = await cancelJob(id)
      if (tracking.value) follow(item)
      if (!life.signal.aborted) task.value = item
    }
    if (action === 'delete') {
      await remove('translations', id)
      forgetPdf(task.value)
      if (!life.signal.aborted) emit('history')
    }
    ask.value = ''
  })
}
function reviewTitle(kind: PdfKind, page: number) {
  const source = task.value.quality?.page_mapping[page - 1]?.source_page
  const target = pdfName(kind) + ' · ' + pageLabel(page, page)
  return source && source !== page
    ? t('原文第 ' + source + ' 页', 'Source page ' + source) + ' → ' + target
    : target
}
const reviewKind = computed<PdfKind>(
  () =>
    ready.value?.kind ??
    (small.value && task.value.available_outputs.includes('monolingual')
      ? 'monolingual'
      : task.value.available_outputs.includes('bilingual')
        ? 'bilingual'
        : 'monolingual'),
)
const timings = computed(() =>
  Object.entries(task.value.usage.metrics?.seconds ?? {})
    .filter(([, s]) => s >= 0.1)
    .map(([key, s]) => phaseName(key) + ' ' + Number(s.toFixed(1)) + 's')
    .join(' · '),
)
const repaired = computed(() =>
  Object.entries(task.value.usage.metrics?.completed ?? {}).reduce(
    (sum, [k, n]) => sum + (k.includes('repair') ? n : 0),
    0,
  ),
)
function pdfURL(kind: PdfKind, page?: number) {
  const source = ready.value
  if (source?.kind === kind && source.url) return source.url + (page ? '#page=' + page : '')
}
function pdf(kind: PdfKind, action: 'read' | 'download', page?: number, trigger?: EventTarget | null) {
  void command(async () => {
    // Reserve a tab in the click event. Only the verified local blob may be
    // navigated to, never a service URL carrying a job ID or credentials.
    const viewer = !inApp && action === 'read' ? window.open('about:blank', '_blank') : null
    const waiting = viewer?.document
    if (viewer && waiting) {
      viewer.opener = null
      waiting.title = pdfName(kind)
      waiting.documentElement.lang = language.value
      waiting.body.textContent = t('正在取回并校验 PDF…', 'Retrieving and verifying PDF…')
      waiting.body.style.cssText =
        'font:1rem/1.6 system-ui;color-scheme:light dark;margin:3rem auto;padding:0 1.25rem;max-width:40rem'
    }
    if (inApp && action === 'read') prepareReader()
    received.value = 0
    fetching.value = kind
    try {
      if (inApp || ready.value?.kind !== kind) {
        const file = await getPDF(id, kind, life.signal, (n) => {
          received.value = n
        })
        if (life.signal.aborted) return
        release()
        ready.value = { kind, file, url: !inApp && canOpen ? URL.createObjectURL(file) : '' }
      }
      const filename = outputName(task.value, uploadInfo.value, kind)
      if (action === 'download') download(ready.value.file, filename)
      else if (inApp)
        openDocument(ready.value.file, task.value, kind, page, related.value?.card, trigger)
      else if (!waiting)
        error.value = t(
          '已校验文件。新标签页被阻止，请再次选择打开。',
          'File verified. The browser blocked the new tab. Select Open again.',
        )
      else if (waiting.location) {
        // A browser may hand the document to its download manager instead.
        waiting.title = filename
        waiting.body.textContent = t(
          'PDF 已通过校验。若浏览器选择下载，请从下载记录中打开。',
          'PDF verified. If your browser downloaded it, open the file from Downloads.',
        )
        waiting.location.replace(pdfURL(kind, page)!)
      }
    } finally {
      if (waiting?.location && (life.signal.aborted || ready.value?.kind !== kind))
        waiting.defaultView?.close()
      fetching.value = undefined
    }
  })
}
function pdfLink(kind: PdfKind, page?: number) {
  const href = pdfURL(kind, page)
  return href
    ? { href, target: '_blank', rel: 'noopener noreferrer' }
    : { disabled: working.value, onClick: (e: MouseEvent) => pdf(kind, 'read', page, e.currentTarget) }
}
function read() {
  const paper = attached.value
  if (!paper) return
  showTranslation.value = paper.id
  sheet.value = ''
  void returnToPaper(paper.id)
}
function downloadSource() {
  void command(async () => {
    const file = await getPDF(id, 'original', life.signal)
    if (life.signal.aborted) return
    download(file, 'original-' + task.value.source_sha256.slice(0, 12) + '.pdf')
  })
}
function downloadText() {
  if (text.value)
    download(
      new Blob([text.value.title + '\n\n' + text.value.abstract], { type: 'text/plain;charset=utf-8' }),
      outputName(task.value, uploadInfo.value, 'text'),
    )
}
</script>
<template>
  <div class="form-flow job-page">
    <section class="job-identity">
      <div class="row job-back">
        <button class="link" :disabled="working" @click="emit('history', task)">
          <ArrowLeft />
          {{ t('任务记录', 'Job history') }}
        </button>
        <button
          class="text grow new-job"
          :disabled="working"
          :aria-label="t('新建翻译', 'New translation')"
          @click="emit('create')"
        >
          <Plus />
          <span>{{ t('新建', 'New') }}</span>
        </button>
        <button
          class="icon"
          :disabled="working"
          :aria-label="t('刷新任务', 'Refresh job')"
          @click="refresh"
        >
          <RefreshCw />
        </button>
      </div>
      <h3 data-first class="job-heading" tabindex="-1">
        <bdi>
          <PaperText
            :text="
              task.file_label ||
              (connection?.cloud && related?.card?.title) ||
              documentName(task, uploadInfo, attached ?? related?.card ?? paper)
            "
            :math="task.source.type !== 'upload'"
          />
        </bdi>
      </h3>
      <button
        v-if="
          related &&
          (related.id !== readerId ||
            !related.card ||
            (!connection?.cloud && task.source.type === 'upload'))
        "
        class="job-context"
        :disabled="working"
        @click="toReader"
      >
        <BookOpen />
        <span>
          {{
            task.source.type === 'paper' ? t('打开论文', 'Open paper') : t('关联论文', 'Related paper')
          }}
        </span>
        <bdi
          v-if="related.card && (!connection?.cloud || task.file_label) && task.source.type === 'upload'"
          lang="en"
        >
          <PaperText :text="related.card.title" math />
        </bdi>
        <ChevronRight />
      </button>
      <div class="row job-state">
        <span role="status">{{ paused ? t('进度未更新', 'Status unavailable') : statusOf(task) }}</span>
        <span class="hint job-range">{{ rangeOf(task) }}</span>
        <strong
          v-if="ongoing(task) && !paused && task.progress.percent > 0 && task.kind === 'pdf'"
          class="grow"
        >
          {{ Math.floor(task.progress.percent) }}%
        </strong>
      </div>
      <p
        v-if="connection?.cloud && task.kind === 'pdf' && (task.source_version || task.source_pages)"
        class="hint receipt-value"
      >
        {{ sourceLabel(task) }}
        <template v-if="task.source_pages">
          · {{ task.source_pages }} {{ t('页原文', 'source pages') }}
        </template>
      </p>
      <p v-if="paused" class="error" role="alert">
        {{
          canResumeProgress(paused)
            ? t(
                '连接中断，将自动重新获取进度。',
                'Connection interrupted. Status checks will resume automatically.',
              )
            : serviceIssue(paused)
        }}
        <button class="link" @click="refresh">{{ t('重新获取进度', 'Check again') }}</button>
      </p>
      <template v-else-if="ongoing(task)">
        <progress
          :max="100"
          :value="task.progress.percent || undefined"
          :aria-label="t('翻译进度', 'Translation progress')"
        ></progress>
        <p v-if="task.progress.part_first && task.progress.part_last" class="hint">
          {{ t('当前页段', 'Processing') }}
          {{ pageLabel(task.progress.part_first, task.progress.part_last) }}
          <template v-if="task.progress.blocks_total">
            · {{ t('本段已处理', 'Processed') }} {{ count(task.progress.blocks_done ?? 0) }} /
            {{ count(task.progress.blocks_total) }} {{ t('个文本块', 'blocks') }}
          </template>
        </p>
        <p class="hint">
          {{
            connection?.cloud
              ? t(
                  '可关闭网页，稍后在任务记录查看进度和文件。',
                  'You can close this tab. Return to job history for progress and files.',
                )
              : t(
                  '可关闭窗口继续阅读，任务会继续运行。',
                  'You can close this dialog and keep reading while the job runs.',
                )
          }}
        </p>
      </template>
      <p v-else-if="task.artifact_state === 'available'" class="hint">
        <template v-if="task.expires_at">
          {{ t('文件保留至', 'Available until') }}
          {{ new Date(task.expires_at).toLocaleString(language) }}
          <button class="link" v-if="connection?.cloud" :disabled="working" @click="keep">
            {{ t('长期保存', 'Keep files') }}
          </button>
        </template>
        <span v-else>
          {{ t('已保存到账号，删除前可随时访问。', 'Saved to your account until deleted.') }}
        </span>
      </p>
    </section>
    <p v-if="ongoing(task) && task.saved_responses" class="hint">
      {{ t('已保存进度，可复用 ', 'Progress saved · ') }}{{ count(task.saved_responses)
      }}{{ t(' 条回复', ' reusable responses') }}
    </p>
    <p v-if="task.segments && task.segments > 1" class="hint">
      {{ t('已接续执行 ', 'Continued across ') }}{{ task.segments
      }}{{ t(' 个计算会话', ' compute sessions') }}
    </p>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <section v-if="task.error" class="job-problem">
      <p class="error" role="alert">
        <strong v-if="phaseName(task.error.stage)">{{ phaseName(task.error.stage) }} ·</strong>
        {{
          serviceMessage(task.error.code) ||
          t(
            '任务未完成。请核对用量和任务详情后再决定是否重试。',
            'Check the usage and job details before trying again.',
          )
        }}
      </p>
      <p
        v-if="task.status === 'failed' && task.usage_state === 'known' && !task.usage.model_requests"
        class="hint"
      >
        {{ t('本次未调用模型。', 'No model requests were made.') }}
      </p>
      <p class="hint" v-else-if="task.status === 'failed' && task.usage_state !== 'known'">
        {{
          t(
            '部分请求结果不明，请先向模型提供方核对用量。',
            'Some requests have unknown outcomes. Check usage with your provider first.',
          )
        }}
      </p>
      <div v-if="acceptsUpload(task)" class="row">
        <a
          v-if="(attached ?? paper)?.id === task.source.paper_id && (attached ?? paper)?.pdf_url"
          class="button"
          target="_blank"
          rel="noopener noreferrer"
          :href="(attached ?? paper)?.pdf_url ?? undefined"
        >
          {{ t('打开原文', 'Open original') }}
          <ArrowUpRight />
        </a>
        <button class="button primary" type="button" :disabled="working" @click="again('upload')">
          {{ t('上传原文继续', 'Continue with upload') }}
        </button>
      </div>
      <template
        v-if="task.saved_responses && (!connection?.cloud || task.engine === connection.features.engine)"
      >
        <p class="hint">
          {{
            t(
              '已保存 ' +
                task.saved_responses +
                ' 条模型回复。继续时会复用匹配的内容，其余调用可能计费。',
              'Saved ' +
                task.saved_responses +
                ' responses. Matching results will be reused. Other calls may incur charges.',
            )
          }}
        </p>
        <button type="button" class="button primary" :disabled="working" @click="again('resume')">
          {{ t('继续翻译', 'Resume translation') }}
        </button>
      </template>
      <small v-if="connection?.cloud" class="hint">
        {{ task.error.code }}
        <template v-if="task.error.http_status">· HTTP {{ task.error.http_status }}</template>
        <template v-if="task.error.attempts && task.error.attempts > 1">
          · {{ t('共尝试 ', 'Attempts ') }}{{ task.error.attempts }}{{ t(' 次', '') }}
        </template>
      </small>
      <span v-else class="hint">{{ task.error.code }}</span>
    </section>
    <div v-if="task.artifact_state === 'available'" class="row job-files">
      <button v-if="summaryStored" class="button primary" @click="read">
        <BookOpen />
        {{ t('对照阅读', 'Read side by side') }}
      </button>
      <button
        v-if="text && !summaryStored && !lookupProblem && durable"
        class="button"
        :disabled="working"
        @click="getSummary"
      >
        {{ t('重新保存译文', 'Retry saving') }}
      </button>
      <template v-for="kind in task.available_outputs" :key="kind">
        <button
          v-if="kind === 'text'"
          class="button"
          :disabled="working"
          @click="text ? downloadText() : getSummary()"
        >
          <Download />
          {{ text ? t('下载译文', 'Download text') : t('获取译文', 'Retrieve text') }}
        </button>
        <div v-else class="job-document" :class="{ verified: ready?.kind === kind }">
          <Columns2 v-if="kind === 'bilingual'" />
          <FileText v-else />
          <div class="document-description">
            <b>{{ pdfName(kind) }}</b>
            <span role="status" class="file-receipt">
              <template v-if="fetching === kind">
                <LoaderCircle class="activity-indicator" />
                {{
                  received === 100
                    ? t('正在校验…', 'Verifying…')
                    : received
                      ? received + '%'
                      : t('读取中…', 'Loading…')
                }}
              </template>
              <template v-else-if="ready?.kind === kind">
                <Check />
                {{ t('已校验', 'Verified') }} · {{ fileSize(ready.file.size) }}
              </template>
            </span>
          </div>
          <component
            v-if="canOpen"
            :is="pdfURL(kind) ? 'a' : 'button'"
            v-bind="pdfLink(kind)"
            class="button"
            :class="{ primary: kind === reviewKind }"
            :aria-label="t('打开', 'Open ') + pdfName(kind)"
          >
            {{ t('打开', 'Open') }}
            <ArrowUpRight />
          </component>
          <button
            class="text save-document"
            :disabled="working"
            :title="t('下载', 'Download ') + pdfName(kind)"
            :aria-label="t('下载', 'Download ') + pdfName(kind)"
            @click="pdf(kind, 'download')"
          >
            <Download />
            <span>{{ t('下载', 'Download') }}</span>
          </button>
        </div>
      </template>
      <button
        v-if="
          connection?.cloud &&
          task.kind === 'pdf' &&
          (task.source.type === 'paper' || uploads.some((u) => u.upload_id === task.source.upload_id))
        "
        class="text"
        :disabled="working"
        @click="downloadSource"
      >
        <Download />
        {{ t('下载原文 PDF', 'Download original PDF') }}
      </button>
      <button
        class="button"
        v-if="
          connection?.cloud &&
          task.kind === 'pdf' &&
          task.source_pages &&
          (task.source.type === 'paper' || uploads.some((u) => u.upload_id === task.source.upload_id))
        "
        :disabled="working"
        @click="again('repair')"
      >
        {{ t('局部重译', 'Retranslate pages') }}
      </button>
    </div>
    <div
      v-if="task.status === 'succeeded' && task.artifact_state === 'available'"
      class="quality-report"
    >
      <p v-if="task.quality?.level === 'retained_only'" class="error">
        {{
          t(
            '文件仅包含原始内容，未生成译文。',
            'The file contains only original content. No translation was produced.',
          )
        }}
      </p>
      <p v-else-if="task.quality?.level === 'review'" class="review-flag">
        <TriangleAlert />
        {{
          task.kind === 'pdf' && canOpen && task.quality?.reasons.some((r) => r.output_pages?.length)
            ? t('对照原文核对', 'Check against the original') + ' · ' + pdfName(reviewKind)
            : t('请对照原文核对以下内容', 'Check these items against the original')
        }}
      </p>
      <p v-else class="hint">
        {{
          t(
            '机器译文未经人工核对，请参照原文。',
            'Machine translation, not reviewed by a person. Check the original.',
          )
        }}
      </p>
      <section v-if="task.quality?.reasons.length" class="job-review">
        <div v-for="(item, i) in task.quality?.reasons" :key="i" class="quality-signal">
          <div class="quality-text">
            <p>
              <strong>{{ evidenceLabel(item) }}</strong>
              · {{ reasonText(item) }}
            </p>
            <p v-if="item.unverified_block_count != null || item.unverified_source_char_share">
              {{ alignmentText(item) }}
            </p>
            <p v-for="(term, index) in item.terminology_terms" :key="index">
              <bdi>{{ term.src }}</bdi>
              →
              <bdi>{{ term.tgt }}</bdi>
              · {{ t('译文采用', 'Rendered') }} {{ term.rendered_rows }} / {{ term.source_rows }}
            </p>
          </div>
          <component
            v-if="
              canOpen &&
              task.kind === 'pdf' &&
              task.available_outputs.length &&
              item.output_pages?.length
            "
            :is="item.output_pages.length > 6 ? 'details' : 'div'"
            class="review-pages"
          >
            <summary v-if="item.output_pages.length > 6">
              {{
                t(
                  '涉及 ' + item.output_pages.length + ' 页',
                  item.output_pages.length + ' pages to check',
                )
              }}
            </summary>
            <div class="review-targets">
              <span>
                {{
                  t(
                    task.pages && task.pages !== 'all' && task.pages.first > 1 ? 'PDF 页码' : '页码',
                    item.output_pages.length === 1 ? 'Page' : 'Pages',
                  )
                }}
              </span>
              <component
                v-for="page in item.output_pages"
                :is="pdfURL(reviewKind) ? 'a' : 'button'"
                :key="page"
                :aria-label="reviewTitle(reviewKind, page)"
                :title="reviewTitle(reviewKind, page)"
                v-bind="pdfLink(reviewKind, page)"
                class="review-jump"
              >
                {{ page }}
              </component>
            </div>
          </component>
          <span
            v-else-if="item.source_pages?.length || item.output_pages?.length"
            class="review-location"
          >
            {{ reviewPages(item) }}
          </span>
        </div>
      </section>
    </div>
    <div v-if="text" class="translated">
      <h3 lang="zh-CN"><PaperText :text="text.title" math /></h3>
      <p lang="zh-CN" v-if="text.abstract"><PaperText :text="text.abstract" math /></p>
      <small v-if="summaryStored && !connection?.cloud">
        {{ durable ? t('已保存至本机', 'Saved locally') : t('仅当前页可用', 'Available in this tab') }}
      </small>
    </div>
    <p v-if="lookupProblem" role="alert" class="error">{{ lookupProblem }}</p>
    <div class="row job-controls">
      <details class="job-details">
        <summary>
          {{ t('用量与任务详情', 'Usage and job details') }}
          <small>{{ modelLabel(task) }}</small>
        </summary>
        <dl class="facts">
          <dt>{{ t('模型', 'Model') }}</dt>
          <dd>
            {{ connection?.cloud ? t('个人模型', 'Personal model') : task.provider_id }} /
            {{ task.model }}
          </dd>
          <template v-if="task.profile_version">
            <dt>{{ t('配置版本', 'Profile version') }}</dt>
            <dd>
              v{{ task.profile_version }} ·
              {{ task.temporary_key ? t('单次密钥', 'Single use') : t('账号密钥', 'Account key') }}
            </dd>
          </template>
          <template v-if="task.engine">
            <dt>{{ t('翻译引擎', 'Engine') }}</dt>
            <dd>{{ task.engine.slice(0, 10) }}</dd>
          </template>
          <dt>{{ t('模型请求', 'Requests') }}</dt>
          <dd>
            {{
              connection?.cloud &&
              task.usage_state === 'unknown' &&
              !ongoing(task) &&
              !task.usage.model_requests
                ? t('未知', 'Unknown')
                : count(task.usage.model_requests)
            }}
            <template v-if="task.limits.requests !== 2147483647">
              / {{ count(task.limits.requests) }}
            </template>
          </dd>
          <template v-if="timings">
            <dt>{{ t('阶段用时', 'Phase times') }}</dt>
            <dd>{{ timings }}</dd>
          </template>
          <template v-if="repaired">
            <dt>{{ t('其中局部修复', 'Of which repairs') }}</dt>
            <dd>{{ repaired }}</dd>
          </template>
          <template v-if="task.usage.reused">
            <dt>{{ t('复用回复', 'Reused responses') }}</dt>
            <dd>{{ count(task.usage.reused) }}</dd>
          </template>
          <template v-if="task.usage.retries">
            <dt>{{ t('连接或限流重试', 'Safe retries') }}</dt>
            <dd>{{ count(task.usage.retries) }}</dd>
          </template>
          <dt>{{ t('输入 Token', 'Input tokens') }}</dt>
          <dd>
            {{
              task.usage.prompt_tokens == null
                ? t('未报告', 'Not reported')
                : count(task.usage.prompt_tokens)
            }}
            <template v-if="task.limits.input_tokens !== 2147483647">
              / {{ count(task.limits.input_tokens) }}
            </template>
          </dd>
          <dt>{{ t('输出 Token', 'Output tokens') }}</dt>
          <dd>
            {{
              task.usage.completion_tokens == null
                ? t('未报告', 'Not reported')
                : count(task.usage.completion_tokens)
            }}
            <template v-if="task.limits.output_tokens !== 2147483647">
              / {{ count(task.limits.output_tokens) }}
            </template>
          </dd>
          <template v-if="connection?.cloud && task.usage_state === 'unknown' && !ongoing(task)">
            <dt>{{ t('用量', 'Usage') }}</dt>
            <dd>
              {{
                t('未获得完整用量，请向提供方核对。', 'Usage is incomplete. Check with your provider.')
              }}
            </dd>
          </template>
          <template v-if="task.usage_state === 'partial'">
            <dt>{{ t('用量', 'Usage') }}</dt>
            <dd>{{ t('仅含已报告的用量', 'Reported usage only') }}</dd>
          </template>
          <dt>{{ t('估算费用', 'Est. cost') }}</dt>
          <dd>
            {{ dollars(task.usage.estimated_cost_usd) }}
            <span v-if="task.usage.unreported_requests">
              · {{ task.usage.unreported_requests }} {{ t('次未报告用量', 'requests without usage') }}
            </span>
          </dd>
          <template v-if="!connection?.cloud || task.kind === 'summary' || task.source_pages">
            <dt>{{ t('原文指纹', 'Source SHA-256') }}</dt>
            <dd>{{ task.source_sha256 }}</dd>
          </template>
          <template v-if="task.repair_from || task.resumed_from">
            <dt>
              {{
                task.repair_from
                  ? t('局部重译来源', 'Revised pages from')
                  : t('接续任务', 'Resumed from')
              }}
            </dt>
            <dd>{{ task.repair_from || task.resumed_from }}</dd>
          </template>
          <dt>{{ t('任务 ID', 'Job ID') }}</dt>
          <dd>{{ task.id }}</dd>
        </dl>
      </details>
      <div v-if="!ask" class="row grow job-options">
        <button
          v-if="ongoing(task)"
          class="text grow danger"
          :disabled="working || task.status === 'cancelling'"
          @click="ask = 'cancel'"
        >
          {{ t('取消任务', 'Cancel job') }}
        </button>
        <template v-else>
          <button class="text grow" :disabled="working" @click="again()">
            {{
              task.status === 'failed'
                ? task.saved_responses
                  ? t('从头翻译', 'Start over')
                  : t('调整设置后重试', 'Review and retry')
                : t('按原设置重译', 'Translate again')
            }}
          </button>
          <button
            class="icon danger"
            :disabled="working"
            :aria-label="t('删除服务任务', 'Delete job on service')"
            @click="ask = 'delete'"
          >
            <Trash2 />
          </button>
        </template>
      </div>
    </div>
    <section class="setting-group" v-if="ask">
      <p class="hint">
        {{
          ask === 'delete'
            ? t(
                '将删除服务中的任务和产物，已下载的文件和书库译文不受影响。',
                'Remove the server job and artifacts. Copies on this device stay intact.',
              )
            : t(
                '取消不会撤销已发出的模型请求或已产生的费用。',
                'Cancellation cannot reverse model requests or costs already incurred.',
              )
        }}
      </p>
      <div class="row">
        <button class="button" @click="ask = ''">{{ t('返回', 'Back') }}</button>
        <button class="text danger" :disabled="working" @click="act">
          {{ ask === 'delete' ? t('确认删除', 'Delete job') : t('确认取消', 'Confirm cancellation') }}
        </button>
      </div>
    </section>
  </div>
</template>
