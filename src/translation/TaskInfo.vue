<script setup lang="ts">
import PaperText from '../ui/PaperText.vue'
import { onBeforeUnmount, ref, shallowRef, computed, watch } from 'vue'
import { Download, RefreshCw, Trash2, BookOpen } from '@lucide/vue'
import { t, count, download, language } from '../ui/preferences.ts'
import { serviceMessage, serviceIssue, getPDF, getText, fetchTask, cancelJob, remove } from './client.ts'
import { ongoing } from './contract.ts'
import type { Task, TextArtifact } from './contract.ts'
import { statusOf, reasonText, rangeOf, dollars } from './status.ts'
import { sourceHash, showTranslation, storeTranslation } from '../library/translations.ts'
import { durable } from '../library/library.ts'
import { sheet, search, readerId } from '../workspace.ts'
import type { Paper } from '../data/types.ts'
const props = defineProps<{ initial: Task; paper?: Paper | undefined }>()
const emit = defineEmits<{ history: []; again: [task: Task] }>()
const task = shallowRef(props.initial),
  text = shallowRef<TextArtifact>()
const error = ref(''),
  working = ref(false),
  ask = ref<'cancel' | 'delete' | ''>(''),
  attached = ref(false)
const id = props.initial.id
const life = new AbortController()
let timer: ReturnType<typeof setTimeout>,
  ticket = 0
const paperId = computed(() => task.value.source.reader_paper_id ?? task.value.source.paper_id)
const canRead = computed(() => props.paper && paperId.value === props.paper.id && attached.value)
onBeforeUnmount(() => {
  clearTimeout(timer)
  life.abort()
  ticket++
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
  clearTimeout(timer)
  const version = ++ticket
  try {
    error.value = ''
    const item = await fetchTask(id, life.signal)
    if (version === ticket) task.value = item
  } catch (e) {
    if (version === ticket) error.value = serviceIssue(e)
  }
}
async function getSummary() {
  await command(async () => {
    const result = await getText(id)
    if (life.signal.aborted) return
    text.value = result
    if (
      props.paper &&
      props.paper.id === paperId.value &&
      task.value.source_sha256 === (await sourceHash(props.paper))
    ) {
      try {
        await storeTranslation(props.paper, task.value, result)
        attached.value = true
      } catch {
        error.value = t(
          '译文已取回但本机保存失败，请先下载。',
          'Translation retrieved but not saved. Download a copy.',
        )
      }
    }
  })
}
watch(
  task,
  (item) => {
    clearTimeout(timer)
    if (ongoing(item)) timer = setTimeout(refresh, 1600)
    else if (
      item.artifact_state === 'available' &&
      item.available_outputs.includes('text') &&
      !text.value
    )
      void getSummary()
  },
  { immediate: true },
)
function act() {
  void command(async () => {
    clearTimeout(timer)
    ticket++
    const action = ask.value
    if (action === 'cancel') task.value = await cancelJob(id)
    if (action === 'delete') {
      await remove('translations', id)
      if (!life.signal.aborted) emit('history')
    }
    ask.value = ''
  })
}
function pdf(kind: 'bilingual' | 'monolingual') {
  void command(async () => {
    const file = await getPDF(id, kind)
    if (life.signal.aborted) return
    const pages = task.value.pages
    const label = pages && pages !== 'all' ? pages.first + '-' + pages.last : 'all'
    download(file, (paperId.value || id).replace(/[^\w.-]/g, '_') + '-' + label + '-' + kind + '.pdf')
  })
}
function read() {
  if (!canRead.value || !props.paper) return
  showTranslation.value = props.paper.id
  sheet.value = ''
  if (readerId.value !== props.paper.id) void search({ q: props.paper.id }, { anchor: props.paper.id })
}
function downloadText() {
  if (text.value)
    download(
      new Blob([text.value.title + '\n\n' + text.value.abstract], { type: 'text/plain;charset=utf-8' }),
      id + '.txt',
    )
}
</script>
<template>
  <div class="form-flow">
    <div class="row">
      <h3>{{ statusOf(task) }} · {{ rangeOf(task) }}</h3>
      <button
        class="icon grow"
        :disabled="working"
        :aria-label="t('刷新任务', 'Refresh job')"
        @click="refresh"
      >
        <RefreshCw />
      </button>
    </div>
    <template v-if="ongoing(task)">
      <progress
        :max="100"
        :value="task.progress.percent"
        :aria-label="t('翻译进度', 'Translation progress')"
      ></progress>
      <p class="hint">
        {{ Math.floor(task.progress.percent) }}% ·
        {{
          t(
            '关闭后服务会继续处理，可从任务记录找回。',
            'The service keeps working after you close this window. Reopen from history.',
          )
        }}
      </p>
    </template>
    <p v-if="task.error" class="error" role="alert">
      {{ serviceMessage(task.error.code) || task.error.message }} ({{ task.error.code }})
    </p>
    <div v-if="text" class="translated">
      <h3 lang="zh-CN"><PaperText :text="text.title" math /></h3>
      <p lang="zh-CN" v-if="text.abstract"><PaperText :text="text.abstract" math /></p>
      <small v-if="attached">
        {{ durable ? t('已保存至本机', 'Saved locally') : t('仅当前页可用', 'Available in this tab') }}
      </small>
    </div>
    <div v-if="task.status === 'succeeded'" class="hint">
      <p>
        {{
          t(
            '机器翻译，未经人工语义核对。请对照原文。',
            'Machine translation. Meaning has not been checked by a person. Verify the original.',
          )
        }}
      </p>
      <p v-if="task.quality?.level === 'review'" class="notice">
        {{ t('以下位置需要对照原文核验。', 'Check the following passages against the original.') }}
      </p>
      <div v-for="(item, i) in task.quality?.reasons" :key="i" class="quality-signal">
        <p>{{ reasonText(item) }}</p>
        <p v-for="(term, index) in item.terminology_terms" :key="index">
          <bdi>{{ term.src }}</bdi>
          →
          <bdi>{{ term.tgt }}</bdi>
          · {{ t('译文采用', 'Rendered') }} {{ term.rendered_rows }} / {{ term.source_rows }}
        </p>
      </div>
      <details v-if="task.quality?.page_mapping.length" class="page-map">
        <summary>
          {{ t('页码对照', 'Page mapping') }} · {{ task.quality.page_mapping.length }}
          {{ t('页', 'pages') }}
        </summary>
        <table>
          <thead>
            <tr>
              <th scope="col">{{ t('原文页', 'Source page') }}</th>
              <th scope="col">{{ t('输出页', 'Output page') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="v in task.quality.page_mapping" :key="v.output_page">
              <td>{{ v.source_page }}</td>
              <td>{{ v.output_page }}</td>
            </tr>
          </tbody>
        </table>
      </details>
      <p v-if="task.quality?.level === 'retained_only'" class="error">
        {{ t('仅保留了原始内容。', 'Only original content retained.') }}
      </p>
    </div>
    <div v-if="task.artifact_state === 'available'" class="row">
      <button v-if="canRead" class="button primary" @click="read">
        <BookOpen />
        {{ t('对照阅读', 'Read side by side') }}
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
        <button v-else class="button" :disabled="working" @click="pdf(kind)">
          <Download />
          {{ kind === 'bilingual' ? t('双语 PDF', 'Bilingual PDF') : t('译文 PDF', 'Translated PDF') }}
        </button>
      </template>
    </div>
    <dl class="facts">
      <dt>{{ t('模型', 'Model') }}</dt>
      <dd>{{ task.provider_id }} / {{ task.model }}</dd>
      <dt>{{ t('模型请求', 'Requests') }}</dt>
      <dd>{{ task.usage.model_requests ?? '—' }} / {{ task.limits.requests }}</dd>
      <dt>{{ t('输入 Token', 'Input tokens') }}</dt>
      <dd>
        {{
          task.usage.prompt_tokens == null
            ? t('未报告', 'Not reported')
            : count(task.usage.prompt_tokens)
        }}
        / {{ count(task.limits.input_tokens) }}
      </dd>
      <dt>{{ t('输出 Token', 'Output tokens') }}</dt>
      <dd>
        {{
          task.usage.completion_tokens == null
            ? t('未报告', 'Not reported')
            : count(task.usage.completion_tokens)
        }}
        / {{ count(task.limits.output_tokens) }}
      </dd>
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
      <dt>{{ t('到期时间', 'Expires') }}</dt>
      <dd>{{ new Date(task.expires_at).toLocaleString(language) }}</dd>
      <dt>{{ t('任务 ID', 'Job ID') }}</dt>
      <dd>{{ task.id }}</dd>
    </dl>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <div v-if="!ask" class="row">
      <button class="link" @click="emit('history')">{{ t('返回任务记录', 'Job history') }}</button>
      <button
        v-if="ongoing(task)"
        class="text grow danger"
        :disabled="working || task.status === 'cancelling'"
        @click="ask = 'cancel'"
      >
        {{ t('取消任务', 'Cancel job') }}
      </button>
      <template v-else>
        <button class="text grow" @click="emit('again', task)">
          {{ t('按原设置重译', 'Translate again') }}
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
    <section class="setting-group" v-else>
      <p class="hint">
        {{
          ask === 'delete'
            ? t(
                '将删除服务中的任务和产物，已下载的文件和本机译文不受影响。',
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
