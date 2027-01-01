<script setup lang="ts">
import {
  computed,
  onBeforeUnmount,
  ref,
  shallowRef,
  nextTick,
  watch,
  defineAsyncComponent,
  h,
  type AsyncComponentLoader,
  type Component,
} from 'vue'
import { loadModule } from '../ui/assets.ts'
import {
  ChevronRight,
  Download,
  Trash2,
  RefreshCw,
  Unplug,
  ArrowUpRight,
  Check,
  Languages,
  SlidersHorizontal,
  History,
  Plus,
} from '@lucide/vue'
import { selected, sheet, info, repositoryUrl, sourceRef } from '../workspace.ts'
import { t, language, small, fileSize, download } from '../ui/preferences.ts'
import { durable } from '../library/library.ts'
import Modal from '../ui/Modal.vue'
import PaperText from '../ui/PaperText.vue'
import {
  connection,
  cloudJobs,
  viewing,
  jobFor,
  paperOf,
  restoreCloud,
  refreshCloud,
  inspect,
  connect,
  openCloud,
  disconnect,
  serviceIssue,
  listJobs,
  fetchTask,
  pending as receipts,
  receiptProblem,
  retryReceipts,
  recover,
  forget,
  sending,
  uploadInfo,
  uploads,
  getUpload,
  keepUpload,
  remove,
} from './client.ts'
import type { Receipt } from './client.ts'
import type { Paper } from '../../../contracts/catalog.ts'
import { ongoing, type Task, type Upload } from '../../../contracts/translation.ts'
import {
  rangeOf,
  briefStatus,
  pdfName,
  documentName,
  editionRange,
  modelLabel,
  jobDate,
} from './status.ts'
import Login from '../account/Login.vue'
import { owner, expired } from '../account/session.ts'
import { cloudEnabled, profiles } from './profiles.ts'
import { fail } from '../../../contracts/catalog.ts'
import { activityFor, openedPdfs, pdfPaperId, forgetPdf, jobPapers } from './activity.ts'
import './translation.css'
// The connection form is also used from a local static copy. Only load the
// server-backed editors and job details when a connection actually exists.
function serviceView<T extends Component>(load: AsyncComponentLoader<T>) {
  return defineAsyncComponent({
    loader: () => loadModule(load),
    loadingComponent: () => h('p', { class: 'hint', role: 'status' }, t('正在载入…', 'Loading…')),
    errorComponent: () =>
      h(
        'p',
        { class: 'error', role: 'alert' },
        t('未能载入。联网后请重新打开。', 'Reconnect and reopen this view.'),
      ),
  })
}
const Prepare = serviceView(() => import('./Prepare.vue'))
const Models = serviceView(() => import('./Models.vue'))
const TaskInfo = serviceView(() => import('./TaskInfo.vue'))
const paper = selected.value
const last = paper ? cloudJobs.value.find((j) => paperOf(j) === paper.id) : undefined
const resume =
  cloudJobs.value.find((item) => item.id === viewing.value) ??
  activityFor(paper?.id) ??
  (last?.status === 'failed' ? last : undefined)
const previous =
  !resume && paper && sheet.value === 'translate-pdf'
    ? (jobFor(paper.id, 'pdf')?.id ?? openedPdfs.get(paper.id))
    : undefined
const mode = ref<'new' | 'history' | 'task'>(resume || previous ? 'task' : 'new')
const target = shallowRef<Awaited<ReturnType<typeof inspect>>>()
function pref(key: string) {
  try {
    return localStorage.getItem('papers.' + key)
  } catch {
    return null
  }
}
function remember(key: string, value: string) {
  try {
    localStorage.setItem('papers.' + key, value)
  } catch {
    /* Current tab only. */
  }
}
const cloud = ref(cloudEnabled && (connection.value?.cloud ?? pref('translation-mode') !== 'self'))
const origin = ref(pref('service-address') || 'http://127.0.0.1:8000')
const editing = ref<string>()
const configuring = computed(
  () =>
    connection.value?.cloud &&
    mode.value === 'new' &&
    (editing.value !== undefined || !profiles.value.length),
)
function editModel(id: string) {
  editing.value = id
  top()
}
function keepEditor() {
  // A profile may arrive while someone is typing into the first-model form.
  editing.value ??= ''
}
function finishEditing() {
  editing.value = undefined
  top()
}
const token = ref(''),
  error = ref(''),
  busy = ref(false)
const current = shallowRef<Task | undefined>(resume),
  repeat = shallowRef<{
    task: Task
    paper: Paper | undefined
    recovery?: 'upload' | 'resume' | 'repair' | undefined
  }>()
const history = shallowRef<Task[]>([])
const filter = ref(!!paper)
const controller = new AbortController()
const { paperFor, titles } = jobPapers(controller.signal)
const jobs = computed(() => {
  const active = cloudJobs.value.filter(
    (j) => ongoing(j) && (!paper || !filter.value || paperOf(j) === paper.id),
  )
  const ids = new Set(active.map((j) => j.id))
  return [...active, ...history.value.filter((j) => !ids.has(j.id))].map((listed) => {
    const item = cloudJobs.value.find((j) => j.id === listed.id) ?? listed
    const { source } = item
    const entry = paperFor(item)
    const scoped = filter.value && paper && entry?.id === paper.id
    const upload = source.type === 'upload'
    let name = documentName(item, uploadInfo.value, entry)
    let range = rangeOf(item)
    if (connection.value?.cloud && entry && !scoped) name = entry.title
    if (scoped && (!upload || connection.value?.cloud)) {
      if (item.kind === 'summary') {
        name = range
        range = ''
      } else {
        name =
          item.outputs.length > 1
            ? t('双语 PDF 和译文 PDF', 'Bilingual and translated PDFs')
            : pdfName(item.outputs.includes('bilingual') ? 'bilingual' : 'monolingual')
      }
    }
    return {
      item,
      name,
      detail: [
        item.kind === 'pdf' ? editionRange(item, name !== item.file_label) : range,
        modelLabel(item),
        item.kind === 'pdf' &&
          item.artifact_state === 'available' &&
          !item.expires_at &&
          t('已长期保存', 'Kept'),
      ]
        .filter(Boolean)
        .join(' · '),
      related: upload && !scoped && !connection.value?.cloud ? entry?.title : undefined,
      date: jobDate(item.created_at),
    }
  })
})
watch(cloudJobs, (next, prior) => {
  if (!connection.value?.cloud || mode.value !== 'history') return
  const visible = next.filter(
    (j) => (!filter.value || !paper || paper.id === paperOf(j)) && !prior.some((p) => p.id === j.id),
  )
  const ids = new Set(next.map((j) => j.id))
  const added = visible.filter((j) => !history.value.some((h) => h.id === j.id))
  if (added.length) void titles(added)
  history.value = [...added, ...history.value.filter((h) => ids.has(h.id))]
})
const appending = ref(false)
const cursor = ref<string | null>(null)
const clearId = ref('')
const body = ref<HTMLElement>()
const pending = computed(() =>
  !connection.value?.cloud
    ? receipts.value
    : receipts.value.filter((r) => {
        if (mode.value === 'task' || configuring.value) return false
        if (mode.value === 'history' && !filter.value) return true
        return r.paper === (repeat.value?.paper ?? paper)?.id
      }),
)
const recovery = ref<HTMLElement>()
watch(
  () => pending.value.length,
  (n, previous) => {
    // The submission button can be several screens below the receipt.
    if (n > previous) recovery.value?.focus()
  },
  { flush: 'post' },
)
onBeforeUnmount(() => {
  controller.abort()
  token.value = ''
})
const title = computed(() =>
  !connection.value
    ? t('连接翻译服务', 'Connect translation service')
    : configuring.value
      ? t('个人模型', 'Personal models')
      : mode.value === 'task'
        ? t('翻译任务', 'Translation job')
        : mode.value === 'history'
          ? t('任务记录', small.value ? 'History' : 'Job history')
          : t('新建翻译', small.value ? 'Translate' : 'New translation'),
)
const locked = computed(() => busy.value || sending.value)
async function action(fn: () => Promise<void>) {
  if (locked.value) return
  busy.value = true
  error.value = ''
  try {
    await fn()
  } catch (e) {
    error.value = serviceIssue(e)
  } finally {
    busy.value = false
  }
}
async function reopen() {
  if (!previous || !paper) return
  await action(async () => {
    const item = await fetchTask(previous, controller.signal)
    if (controller.signal.aborted) return
    if (pdfPaperId(item) !== paper.id) fail('INVALID_SERVICE_RESPONSE')
    show(item)
  })
  if (error.value) body.value?.querySelector<HTMLElement>('.job-error')?.focus()
}
if (previous) void reopen()

async function join() {
  if (!owner || expired.value) return
  await action(async () => {
    await restoreCloud()
    if (controller.signal.aborted) return
    const active = connection.value?.cloud
      ? cloudJobs.value.filter(ongoing)
      : await openCloud(controller.signal)
    const same = active?.find((item) => !paper || paper.id === paperOf(item))
    if (same) show(same)
  })
  if (!controller.signal.aborted) top()
}
if (cloud.value && !connection.value) void join()
else if (connection.value?.cloud) void refreshCloud()
function switchMode(useCloud: boolean) {
  if (cloud.value === useCloud || locked.value) return
  cloud.value = useCloud
  remember('translation-mode', useCloud ? 'cloud' : 'self')
  changeAddress()
  if (useCloud) void join()
}
async function login() {
  await action(async () => {
    if (!target.value) {
      target.value = await inspect(origin.value, controller.signal)
      return
    }
    try {
      await connect(target.value, token.value.trim(), controller.signal)
      remember('service-address', target.value.origin)
    } finally {
      token.value = ''
    }
  })
  top()
}
async function reset() {
  disconnect()
  if (connection.value) return
  editing.value = undefined
  target.value = undefined
  error.value = ''
  history.value = []
  current.value = undefined
  repeat.value = undefined
  mode.value = 'new'
  top()
}
function top() {
  void nextTick(() => {
    const root = body.value
    if (!root) return
    root.parentElement?.scrollTo(0, 0)
    const target =
      recovery.value ??
      root.querySelector<HTMLElement>(
        '.job-heading, .job, .cloud-models select, .preparation button[aria-pressed="true"], input:not(:disabled)',
      ) ??
      root.closest('dialog')?.querySelector<HTMLButtonElement>('button:not(:disabled)')
    target?.focus({ preventScroll: true })
  })
}
let historyScroll = 0
function show(item: Task) {
  if (mode.value === 'history') historyScroll = body.value?.parentElement?.scrollTop ?? 0
  current.value = item
  mode.value = 'task'
  error.value = ''
  top()
}
function create(again?: Task, original?: Paper, recovery?: 'upload' | 'resume' | 'repair') {
  editing.value = undefined
  repeat.value = again ? { task: again, paper: original, recovery } : undefined
  mode.value = 'new'
  current.value = undefined
  error.value = ''
  top()
}
// Returning from a detail updates only that row. A successful deletion
// removes it without losing the later pages fetched in this dialog.
async function backToJobs(item?: Task) {
  const index = history.value.findIndex((job) => job.id === current.value?.id)
  if (index < 0) return loadHistory()
  const rows = history.value.slice()
  if (item) rows[index] = item
  else rows.splice(index, 1)
  history.value = rows
  current.value = item
  mode.value = 'history'
  error.value = ''
  await nextTick()
  const scroller = body.value?.parentElement
  if (!scroller) return
  scroller.scrollTop = historyScroll
  const target = scroller.querySelectorAll<HTMLButtonElement>('.job')[Math.min(index, rows.length - 1)]
  if (!target) return top()
  target.focus({ preventScroll: true })
  target.scrollIntoView({ block: 'nearest' })
}
async function loadHistory(more = false, scope = filter.value) {
  if (locked.value) return
  const switching = mode.value === 'history' && scope !== filter.value
  if (mode.value !== 'history' || switching) {
    mode.value = 'history'
    filter.value = scope
    history.value = []
    cursor.value = null
  }
  appending.value = more
  const first = more ? history.value.length : 0
  await action(async () => {
    const data = await listJobs(
      controller.signal,
      scope ? paper?.id : undefined,
      more ? (cursor.value ?? undefined) : undefined,
    )
    for (const job of data.items) if (job.artifact_state !== 'available') forgetPdf(job)
    history.value = more
      ? [...new Map([...history.value, ...data.items].map((j) => [j.id, j])).values()]
      : data.items
    cursor.value = data.next_cursor
    void titles(data.items)
  })
  await nextTick()
  const root = body.value
  if (!root) return
  if (error.value) {
    const message = root.querySelector<HTMLElement>('.job-error')
    message?.focus({ preventScroll: true })
    message?.scrollIntoView({ block: 'center' })
    return
  }
  appending.value = false
  if (more) {
    const added = root.querySelectorAll<HTMLButtonElement>('.job')[first]
    added?.focus({ preventScroll: true })
    added?.scrollIntoView({ block: 'start' })
    return
  }
  root.parentElement?.scrollTo(0, 0)
  if (switching) {
    root
      .closest('dialog')
      ?.querySelector<HTMLButtonElement>('.job-scope [aria-pressed="true"]')
      ?.focus({ preventScroll: true })
    return
  }
  const previous = root.querySelector<HTMLButtonElement>('.job[aria-current="true"]')
  if (previous) previous.focus()
  else top()
}
async function lookup(r: Receipt) {
  await action(async () => {
    const record = await recover(r)
    if ('upload_id' in record) {
      uploadInfo.value = record
      create()
    } else show(record)
  })
}
const deletingUpload = ref('')
function saveFile(item: Upload) {
  void action(async () => {
    const file = await getUpload(item, controller.signal)
    if (!controller.signal.aborted) download(file, 'original-' + item.sha256.slice(0, 12) + '.pdf')
  })
}
function eraseFile(item: Upload) {
  void action(async () => {
    await remove('uploads', item.upload_id)
    deletingUpload.value = ''
  })
}
function changeAddress() {
  target.value = undefined
  token.value = ''
  error.value = ''
  top()
}
</script>
<template>
  <Modal :title="title" :locked="sending" @close="sheet = ''">
    <template #tools v-if="connection && mode !== 'task'">
      <button
        v-if="mode === 'new'"
        class="text grow job-switch"
        :aria-label="t('任务记录', 'Job history')"
        :title="t('任务记录', 'Job history')"
        :disabled="locked"
        @click="loadHistory()"
      >
        <History />
        <span>{{ t('任务记录', 'Job history') }}</span>
      </button>
      <template v-else>
        <button
          class="text grow job-switch"
          :title="t('新建翻译', 'New translation')"
          :disabled="locked"
          @click="create()"
          :aria-label="t('新建翻译', 'New translation')"
        >
          <Plus />
          <span>{{ t('新建翻译', 'New') }}</span>
        </button>
        <button
          class="icon mini"
          :disabled="busy"
          :aria-label="t('刷新记录', 'Refresh jobs')"
          @click="loadHistory()"
        >
          <RefreshCw />
        </button>
      </template>
    </template>
    <template v-if="connection && mode === 'history' && paper" #navigation>
      <div class="tabs job-scope" role="group" :aria-label="t('任务范围', 'Job scope')">
        <button
          v-for="scope in [true, false]"
          :key="String(scope)"
          :aria-pressed="scope === filter"
          :disabled="locked"
          @click="scope !== filter && loadHistory(false, scope)"
        >
          {{ scope ? t('当前论文', 'Current paper') : t('全部任务', 'All jobs') }}
        </button>
      </div>
    </template>
    <div class="translation-sheet" ref="body" :class="{ connected: connection }">
      <div
        v-if="!connection && cloudEnabled"
        class="tabs control-pair mode-switch"
        role="group"
        :aria-label="t('翻译方式', 'Translation mode')"
      >
        <button :aria-pressed="cloud" :disabled="busy" @click="switchMode(true)">
          {{ t('云端翻译', 'Cloud') }}
        </button>
        <button :aria-pressed="!cloud" :disabled="busy" @click="switchMode(false)">
          {{ t('自托管', 'Self-hosted') }}
        </button>
      </div>
      <div v-if="!connection && cloud" class="form-flow">
        <Login v-if="!owner || expired" :back-to="sheet" :paper-id="paper?.id" />
        <template v-else>
          <p v-if="error" class="error" role="alert">{{ error }}</p>
          <button class="button primary" :disabled="busy" @click="join">
            {{ busy ? t('正在连接…', 'Connecting…') : t('连接云端', 'Connect to cloud') }}
          </button>
        </template>
      </div>
      <form v-else-if="!connection" class="form-flow" @submit.prevent="login">
        <p>
          {{
            target
              ? t(
                  '确认下方地址后，使用该服务的客户端令牌连接。',
                  'Confirm the address and use the token issued by this service.',
                )
              : t(
                  '请先启动独立翻译服务，再填入服务地址。',
                  'Start your translation service, then enter its address.',
                )
          }}
          <a
            class="setup-guide"
            :href="
              repositoryUrl +
              t(
                '/blob/' + sourceRef + '/web/README.md#连接翻译服务',
                '/blob/' + sourceRef + '/web/README.en.md#connect-a-translation-service',
              )
            "
            target="_blank"
            rel="noopener noreferrer"
          >
            {{ t('查看配置教程', 'Setup guide') }}
            <ArrowUpRight aria-hidden="true" />
          </a>
        </p>
        <template v-if="!target">
          <label class="stack">
            {{ t('服务地址', 'Service address') }}
            <input
              type="url"
              data-first
              autocomplete="off"
              spellcheck="false"
              v-model="origin"
              required
            />
          </label>
          <p class="hint">
            {{
              t(
                '只检查服务版本与能力。此时不会发送论文、文件或令牌。',
                'Checks service capabilities only. No paper, file or token is sent.',
              )
            }}
          </p>
          <button type="submit" class="button primary" :disabled="busy">
            {{ busy ? t('正在检查…', 'Checking…') : t('检查服务', 'Check service') }}
          </button>
        </template>
        <template v-else>
          <div class="service-address">
            <Check />
            <strong>{{ target.origin }}</strong>
            <button type="button" class="link grow" @click="changeAddress">
              {{ t('更换', 'Change') }}
            </button>
          </div>
          <p class="hint">
            {{
              [
                target.features.summary ? t('题名和摘要', 'Titles and abstracts') : '',
                target.features.pdf ? 'PDF' : '',
                t('简体中文', 'Simplified Chinese'),
              ]
                .filter(Boolean)
                .join(' · ')
            }}
          </p>
          <label class="stack">
            {{ t('服务令牌', 'Service token') }}
            <input type="password" v-model="token" autocomplete="off" spellcheck="false" required />
          </label>
          <p class="hint">
            {{
              t(
                '请填服务签发的客户端令牌。模型密钥另行填写。令牌只发往上方地址，刷新或断开后清除。',
                'Enter the client token issued by the service. Model keys have a separate field. The token goes only to this address and is cleared on reload or disconnect.',
              )
            }}
          </p>
          <button type="submit" class="button primary" :disabled="busy || !token.trim()">
            {{ busy ? t('正在连接…', 'Connecting…') : t('连接服务', 'Connect') }}
          </button>
        </template>
        <p v-if="error" class="error" role="alert">{{ error }}</p>
      </form>
      <template v-else>
        <TaskInfo
          @vue:mounted="top"
          v-if="mode === 'task' && current"
          :initial="current"
          :key="current.id"
          :paper="paper"
          @history="backToJobs"
          @create="create()"
          @again="create"
        />

        <div v-if="pending.length" ref="recovery" tabindex="-1" class="form-flow recovery">
          <strong>{{ t('提交结果待确认', 'Submission not confirmed') }}</strong>
          <p>
            {{
              t(
                '请求可能已经到达服务。请先查回执，避免重复计费。',
                'The service may have received the request. Check its receipt to avoid duplicate charges.',
              )
            }}
          </p>
          <div v-for="r in pending" :key="r.id">
            <small>
              {{ r.kind === 'upload' ? t('上传', 'Upload') : t('翻译', 'Translation') }} ·
              {{ new Date(r.when).toLocaleString(language) }}
            </small>
            <div class="row">
              <button class="button" :disabled="locked" @click="lookup(r)">
                {{ t('核对回执', 'Check receipt') }}
              </button>
              <button class="text" :disabled="locked" @click="clearId = r.id">
                {{ t('忽略', 'Dismiss') }}
              </button>
            </div>
            <div v-if="clearId === r.id">
              <p>
                {{
                  t(
                    '忽略不会撤销已发请求。再次翻译可能重复计费。',
                    'Dismissing does not cancel the request. Submitting again may incur charges.',
                  )
                }}
              </p>
              <button class="link" @click="clearId = ''">{{ t('保留', 'Keep') }}</button>
              <button class="text danger" @click="action(() => forget(r))">
                {{ t('确认忽略', 'Dismiss receipt') }}
              </button>
            </div>
          </div>
        </div>
        <p
          v-if="error && !(mode === 'history' && appending)"
          class="error job-error"
          role="alert"
          tabindex="-1"
        >
          {{ error }}
        </p>
        <div class="job-page" v-if="mode === 'task' && !current">
          <p v-if="busy" role="status">{{ t('正在读取任务…', 'Loading job…') }}</p>
          <div v-else class="row">
            <button class="button" @click="reopen">{{ t('重试', 'Retry') }}</button>
            <button class="text" @click="loadHistory()">{{ t('任务记录', 'Job history') }}</button>
          </div>
        </div>
        <div v-if="mode === 'history'" class="job-list">
          <details v-if="connection.cloud && !filter && uploads.length" class="cloud-files">
            <summary>{{ t('上传的原件', 'Uploaded originals') }} · {{ uploads.length }}</summary>
            <p class="hint">
              {{
                t(
                  '原件和译稿分别保留。删除原件不会删除已有译稿。',
                  'Originals and translations are kept separately. Removing an original keeps its translations.',
                )
              }}
            </p>
            <div v-for="item in uploads" :key="item.upload_id" class="row cloud-file">
              <span class="flex">
                <bdi v-if="item.label">{{ item.label }} ·</bdi>
                {{ item.pages }} {{ t('页', 'pages') }} · {{ fileSize(item.bytes) }} ·
                {{ item.sha256.slice(0, 12) }}
                <small>
                  <template v-if="item.expires_at">
                    {{ t('可用至', 'Available until') }}
                    {{ new Date(item.expires_at).toLocaleString(language) }}
                    <button
                      class="link"
                      :disabled="locked"
                      @click="action(() => keepUpload(item.upload_id))"
                    >
                      {{ t('长期保存', 'Keep file') }}
                    </button>
                  </template>
                  <span v-else>{{ t('长期保存中', 'Kept until deleted') }}</span>
                </small>
              </span>
              <template v-if="deletingUpload === item.upload_id">
                <button type="button" class="link" :disabled="locked" @click="deletingUpload = ''">
                  {{ t('保留', 'Keep') }}
                </button>
                <button type="button" class="text danger" :disabled="locked" @click="eraseFile(item)">
                  {{ t('确认删除原件', 'Delete original') }}
                </button>
              </template>
              <template v-else>
                <button
                  type="button"
                  class="icon mini"
                  :disabled="locked"
                  :aria-label="t('下载原件', 'Download original')"
                  @click="saveFile(item)"
                >
                  <Download />
                </button>
                <button
                  type="button"
                  class="icon mini danger"
                  :disabled="locked"
                  :aria-label="t('删除原件', 'Remove original')"
                  @click="deletingUpload = item.upload_id"
                >
                  <Trash2 />
                </button>
              </template>
            </div>
          </details>
          <h3 v-if="paper && filter" class="job-paper">
            <bdi lang="en"><PaperText :text="paper.title" math /></bdi>
          </h3>
          <p v-if="!jobs.length && !busy && !error" class="blank">
            {{
              paper && filter
                ? t('当前论文暂无翻译任务', 'No translations for this paper yet')
                : t('暂无翻译任务', 'No translations yet')
            }}
          </p>
          <button
            v-for="{ item, name, related, detail, date } in jobs"
            class="job"
            :aria-current="current?.id === item.id ? 'true' : undefined"
            :key="item.id"
            :disabled="busy"
            @click="show(item)"
          >
            <span class="job-main">
              <strong>
                <bdi>
                  <PaperText :text="name" :math="item.source.type !== 'upload'" />
                </bdi>
              </strong>
              <small v-if="related" class="job-related">
                {{ t('关联论文', 'Related paper') }} ·
                <bdi lang="en"><PaperText :text="related" math /></bdi>
              </small>
              <small>
                <bdi>{{ detail }}</bdi>
              </small>
            </span>
            <span class="job-meta">
              <span
                class="job-status"
                :class="{
                  active: ongoing(item),
                  failed: item.status === 'failed' || item.artifact_state === 'unavailable',
                }"
              >
                {{ briefStatus(item) }}
              </span>
              <time :datetime="item.created_at">{{ date }}</time>
            </span>
            <ChevronRight aria-hidden="true" />
          </button>
          <p v-if="error && appending" class="error job-error" role="alert" tabindex="-1">{{ error }}</p>
          <p v-if="busy" role="status">{{ t('正在读取…', 'Loading…') }}</p>
          <button v-if="cursor" class="link" :disabled="busy" @click="loadHistory(true)">
            {{ appending && error ? t('重试', 'Retry') : t('更多记录', 'More jobs') }}
          </button>
        </div>
        <div class="service-address service-active">
          <Languages />
          <template v-if="connection.cloud">
            <span>{{ t('云端翻译', 'Cloud translation') }}</span>
            <button
              v-if="mode === 'new' && profiles.length"
              type="button"
              class="text cloud-edit"
              :disabled="locked"
              @click="configuring ? finishEditing() : editModel(profiles[0]!.id)"
            >
              <SlidersHorizontal />
              {{ configuring ? t('返回翻译', 'Back') : t('管理模型', 'Manage models') }}
            </button>
          </template>
          <span v-else>
            {{ connection.origin }}
            <small class="service-label">{{ connection.identity.label }}</small>
          </span>
          <button
            class="icon mini grow"
            :title="
              connection.cloud
                ? t('切换翻译服务', 'Switch translation service')
                : t('断开连接', 'Disconnect')
            "
            :aria-label="
              connection.cloud
                ? t('切换翻译服务', 'Switch translation service')
                : t('断开连接', 'Disconnect')
            "
            :disabled="locked"
            @click="reset"
          >
            <Unplug />
          </button>
        </div>
        <p v-if="!durable && mode === 'new'" class="notice" role="status">
          {{
            t(
              '本机无法保存回执，已暂停新提交。仍可查看任务记录和下载译稿。',
              'New submissions require local receipt storage. Job history and downloads remain available.',
            )
          }}
        </p>
        <p v-else-if="receiptProblem" class="notice" role="status">
          {{
            t(
              '本机回执未同步。重试只更新本机记录。',
              'Local receipts are out of sync. Retrying only updates local records.',
            )
          }}
          <button class="link" @click="action(retryReceipts)">{{ t('重试同步', 'Retry sync') }}</button>
        </p>
        <Models
          v-if="configuring"
          @vue:mounted="top"
          :initial="editing ?? ''"
          @draft="keepEditor"
          @done="finishEditing"
        />
        <Prepare
          @vue:mounted="top"
          v-else-if="mode === 'new'"
          v-show="durable && !receiptProblem"
          :key="repeat?.task.id ?? 'new'"
          :paper="repeat ? repeat.paper : paper"
          :snapshot="info!.snapshot"
          :repeat="repeat?.task"
          :recovery="repeat?.recovery"
          :prefer-pdf="sheet === 'translate-pdf'"
          @created="show"
          @edit="editModel"
        />
      </template>
    </div>
  </Modal>
</template>
