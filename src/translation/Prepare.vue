<script setup lang="ts">
import PaperText from '../ui/PaperText.vue'
import { computed, ref, shallowRef, watch, onBeforeUnmount, nextTick } from 'vue'
import FilePicker from '../ui/FilePicker.vue'
import { FileText, Trash2, Upload as UploadIcon } from '@lucide/vue'
import { digest } from '../data/snapshot.ts'
import type { Paper } from '../data/types.ts'
import { t, count, language, fileSize } from '../ui/preferences.ts'
import {
  connection,
  pending,
  sending,
  uploadInfo,
  uploads,
  remove,
  serviceIssue,
  sendOrder,
  sendUpload,
} from './client.ts'
import { hasKey } from './profiles.ts'
import type { Order, Task, Output, ModelLimits, Source } from './contract.ts'
import { dollars, pageLabel, wholeDocument } from './status.ts'
const props = defineProps<{
  paper?: Paper | undefined
  snapshot: string
  preferPdf?: boolean
  repeat?: Task | undefined
}>()
const emit = defineEmits<{ created: [task: Task]; edit: [id: string] }>()
const conn = connection.value!
const { features, identity } = conn
const caps = identity.limits
const history = props.repeat
const canFetch = Boolean(
  features.paper_source && props.paper?.pdf_url && features.snapshot === props.snapshot,
)
const kind = ref<'summary' | 'pdf'>(
  !features.summary ||
    !props.paper ||
    (history ? history.kind === 'pdf' : props.preferPdf && features.pdf)
    ? 'pdf'
    : 'summary',
)
const fromCatalog = ref(canFetch && (history ? history.source.type === 'paper' : !!conn.cloud))
const file = shallowRef<File>()
const receiptLabel = ref<HTMLElement>()
const enabled = ref(false),
  consent = ref(false)
const busy = ref(false),
  error = ref('')
const password = ref('')
let active = true
onBeforeUnmount(() => {
  active = false
  password.value = ''
})
const removeAsk = ref(false),
  replaceAsk = ref(false)
const acceptedUpload = ref('')
const useUpload = computed(() =>
  Boolean(
    uploadInfo.value &&
    acceptedUpload.value === uploadInfo.value.upload_id &&
    !removeAsk.value &&
    !replaceAsk.value,
  ),
)
function forgetRecent() {
  acceptedUpload.value = ''
  uploadInfo.value = undefined
  removeAsk.value = false
  replaceAsk.value = false
}
const preview = ref(history?.pages !== 'all')
const first = ref(history?.pages && history.pages !== 'all' ? history.pages.first : 1)
const last = ref(
  history?.pages && history.pages !== 'all' ? history.pages.last : Math.min(2, caps.preview_pages),
)
const bilingual = ref(!history || history.outputs.includes('bilingual') || history.kind === 'summary')
const mono = ref(history?.outputs.includes('monolingual') ?? false)
const providerId = ref(
  identity.providers.find((p) => p.id === history?.provider_id)?.id ?? identity.providers[0]!.id,
)
const provider = computed(() => identity.providers.find((p) => p.id === providerId.value)!)
const model = ref(
  history && provider.value.models.includes(history.model) ? history.model : provider.value.models[0]!,
)
const missingKey = computed(
  () => provider.value.requires_key && (!conn.cloud || !hasKey.value.has(provider.value.id)),
)
const priced = computed(
  () =>
    provider.value.input_usd_per_million_tokens != null &&
    provider.value.output_usd_per_million_tokens != null,
)
const previousCost = history?.limits.max_cost_usd
const money = ref<number | undefined>(
  previousCost == null
    ? (caps.max_cost_usd ?? undefined)
    : Math.min(previousCost, caps.max_cost_usd ?? previousCost),
)
const maxPages = computed(() =>
  fromCatalog.value ? caps.max_pdf_pages : (uploadInfo.value?.pages ?? 1),
)
const canSubmit = computed(() =>
  kind.value === 'summary'
    ? !!props.paper && features.summary
    : features.pdf && (fromCatalog.value ? canFetch : useUpload.value),
)
const pageError = computed(() => {
  if (kind.value !== 'pdf' || !preview.value) return ''
  const a = first.value,
    z = last.value
  if (
    !Number.isSafeInteger(a) ||
    !Number.isSafeInteger(z) ||
    a < 1 ||
    a > maxPages.value ||
    z < 1 ||
    z > maxPages.value
  ) {
    return t('页码须在 1–', 'Enter page numbers in the range 1–') + maxPages.value
  }
  if (z < a) return t('结束页不能早于起始页。', 'The last page must follow or match the first.')
  if (z - a + 1 > caps.preview_pages)
    return t(
      '一次最多预览 ' + caps.preview_pages + ' 页。',
      'Preview up to ' + caps.preview_pages + ' pages at a time.',
    )
  return ''
})
const needsOutput = computed(() => kind.value === 'pdf' && !bilingual.value && !mono.value)
const fields = computed(
  () =>
    [
      { key: 'requests', label: t('请求次数', 'Requests'), min: 1 },
      { key: 'input_tokens', label: t('输入 Token', 'Input tokens'), min: 128 },
      { key: 'output_tokens', label: t('输出 Token', 'Output tokens'), min: 128 },
      { key: 'seconds', label: t('秒数', 'Seconds'), min: 1 },
    ] as const,
)
// A PDF can involve dozens of batches, even for a short preview. Use
// the operator's limits. A summary can repair the title and abstract once each.
function limitsFor(type: Order['kind']) {
  return {
    requests: type === 'summary' ? Math.min(3, caps.requests) : caps.requests,
    input_tokens: caps.input_tokens,
    output_tokens: caps.output_tokens,
    seconds: caps.seconds,
  }
}
const budgets = ref({ summary: limitsFor('summary'), pdf: limitsFor('pdf') })
if (history) {
  const previous = budgets.value[history.kind]
  for (const { key } of fields.value) previous[key] = Math.min(previous[key], history.limits[key])
}
const ceiling = computed(() => limitsFor(kind.value))
const budget = computed(() => budgets.value[kind.value])
const changed = computed(() => fields.value.some(({ key }) => budget.value[key] !== ceiling.value[key]))
const previousLimit =
  history?.error?.code === 'MODEL_BUDGET_EXCEEDED' ||
  history?.error?.code === 'MODEL_COST_BUDGET_EXCEEDED'
const summaryText = computed(() =>
  props.paper?.abstract ? t('题名和摘要', 'Title and abstract') : t('仅题名', 'Title only'),
)
const estimate = computed(() =>
  priced.value
    ? dollars(
        (budget.value.input_tokens * provider.value.input_usd_per_million_tokens! +
          budget.value.output_tokens * provider.value.output_usd_per_million_tokens!) /
          1000000,
      )
    : '',
)
const locked = computed(() => busy.value || sending.value)
watch(provider, (now) => {
  model.value = now.models[0]!
  password.value = ''
})
watch(kind, () => {
  password.value = ''
  error.value = ''
})
watch(
  [
    kind,
    file,
    fromCatalog,
    preview,
    first,
    last,
    model,
    providerId,
    mono,
    bilingual,
    budget,
    money,
    password,
    uploadInfo,
    acceptedUpload,
    useUpload,
  ],
  () => {
    consent.value = false
  },
  { deep: true, flush: 'sync' },
)
watch(
  uploadInfo,
  (x) => {
    removeAsk.value = false
    replaceAsk.value = false
    if (x) {
      first.value = Math.max(1, Math.min(first.value, x.pages))
      last.value = Math.min(
        x.pages,
        first.value + caps.preview_pages - 1,
        Math.max(first.value, last.value),
      )
    }
  },
  { immediate: true },
)
function selectFile(chosen: File) {
  file.value = chosen
  enabled.value = false
  error.value = ''
  if (!chosen.size || chosen.size > caps.max_pdf_bytes) {
    file.value = undefined
    error.value = t('文件为空或超过服务大小上限。', 'Empty file or larger than the service limit.')
  }
}
async function uploadFile() {
  const chosen = file.value
  if (!chosen || locked.value || !enabled.value) return
  busy.value = true
  error.value = ''
  try {
    const bytes = new Uint8Array(await chosen.arrayBuffer())
    if (new TextDecoder().decode(bytes.slice(0, 5)) !== '%PDF-') {
      error.value = t('请选择 PDF 文件。', 'Select a PDF file.')
      return
    }
    const hash = await digest(bytes)
    // Local reading and hashing can outlive this dialog or its connection.
    if (!active || connection.value !== conn) return
    const receipt = await sendUpload(chosen, hash)
    if (connection.value !== conn) return
    uploadInfo.value = { ...receipt, name: chosen.name }
    acceptedUpload.value = receipt.upload_id
    file.value = undefined
    await nextTick()
    if (document.activeElement === document.body) receiptLabel.value?.focus()
  } catch (e) {
    error.value = serviceIssue(e)
  } finally {
    busy.value = false
    enabled.value = false
  }
}
async function deleteFile() {
  if (!uploadInfo.value || locked.value) return
  busy.value = true
  error.value = ''
  const previous = uploadInfo.value
  try {
    await remove('uploads', previous.upload_id)
    if (uploadInfo.value === previous) forgetRecent()
  } catch (e) {
    error.value = serviceIssue(e)
  } finally {
    busy.value = false
  }
}
async function submit() {
  if (
    !canSubmit.value ||
    pageError.value ||
    needsOutput.value ||
    locked.value ||
    !consent.value ||
    pending.value.length
  )
    return
  const limits: ModelLimits = { ...budget.value }
  if (
    fields.value.some(
      (f) =>
        !Number.isSafeInteger(limits[f.key]) ||
        limits[f.key] < f.min ||
        limits[f.key] > ceiling.value[f.key],
    )
  ) {
    error.value = t('请检查预算，需为上限内的整数。', 'Enter whole numbers within the limits.')
    return
  }
  if (priced.value && money.value) limits.max_cost_usd = money.value
  const paper = props.paper
  const source: Source =
    kind.value === 'summary'
      ? {
          type: 'text',
          reader_paper_id: paper!.id,
          title: paper!.title,
          abstract: paper!.abstract ?? '',
        }
      : fromCatalog.value
        ? { type: 'paper', paper_id: paper!.id, snapshot: props.snapshot }
        : {
            type: 'upload',
            upload_id: uploadInfo.value!.upload_id,
            ...(paper ? { reader_paper_id: paper.id } : {}),
          }
  const outputs: Output[] = []
  if (source.type === 'text') outputs.push('text')
  else {
    if (bilingual.value) outputs.push('bilingual')
    if (mono.value) outputs.push('monolingual')
  }
  const order: Order = {
    kind: kind.value,
    source,
    provider_id: provider.value.id,
    model: model.value,
    target_language: 'zh-CN',
    outputs,
    limits,
    rights_confirmed: true,
  }
  if (source.type !== 'text')
    order.pages = preview.value ? { first: first.value, last: last.value } : 'all'
  busy.value = true
  error.value = ''
  try {
    emit('created', await sendOrder(order, provider.value.requires_key ? password.value.trim() : ''))
  } catch (e) {
    error.value = serviceIssue(e)
  } finally {
    password.value = ''
    consent.value = false
    busy.value = false
  }
}
</script>
<template>
  <form class="form-flow preparation" @submit.prevent="submit">
    <fieldset :disabled="locked" class="order-grid">
      <section class="order-source" :class="{ 'select-file': !canSubmit && paper }">
        <div
          v-if="features.pdf && paper && features.summary"
          class="tabs control-pair"
          role="group"
          :aria-label="t('翻译内容', 'Translate')"
        >
          <button type="button" :aria-pressed="kind === 'summary'" @click="kind = 'summary'">
            {{ summaryText }}
          </button>
          <button type="button" :aria-pressed="kind === 'pdf'" @click="kind = 'pdf'">PDF</button>
        </div>
        <div v-if="paper" class="order-paper">
          <small>
            <template v-if="kind === 'pdf' && !fromCatalog">
              {{ t('关联论文', 'Linked paper') }} ·
            </template>
            <bdi lang="en">{{ paper.venue }} {{ paper.year }}</bdi>
          </small>
          <p class="service-title" lang="en"><PaperText :text="paper.title" math /></p>
          <details v-if="kind === 'summary' && paper.abstract">
            <summary>{{ t('核对原文摘要', 'Review original abstract') }}</summary>
            <p lang="en"><PaperText :text="paper.abstract" math /></p>
          </details>
        </div>
        <p v-if="history" class="hint">
          {{
            t(
              '重译会产生新任务。已按当前服务上限调整设置，请重新核对文件、模型和费用。',
              'A new job will be created. Limits are capped by this service. Recheck the document, model and cost.',
            )
          }}
        </p>
        <p v-if="!features.pdf && !paper">
          {{
            t(
              '此服务没有启用 PDF 翻译。请从一篇论文打开文本翻译，或查看任务记录。',
              'PDF translation is disabled. Open a paper to translate text or check the job history.',
            )
          }}
        </p>
        <section v-if="kind === 'pdf' && features.pdf" class="setting-group order-file">
          <h3 v-if="!uploadInfo || fromCatalog">{{ t('原文 PDF', 'Source PDF') }}</h3>
          <label class="choice" v-if="canFetch">
            <input type="checkbox" v-model="fromCatalog" />
            {{ t('由服务从出版方获取原文', 'Allow service to retrieve the paper from its publisher') }}
          </label>
          <p class="hint" v-else-if="paper && features.paper_source && features.snapshot !== snapshot">
            {{
              t(
                '目录版本不一致，请自行选择有权处理的文件。',
                'Snapshot mismatch. Select a file you may process.',
              )
            }}
          </p>
          <p v-if="fromCatalog" class="hint">
            {{ paper?.id }} ·
            {{
              t(
                '提交后服务会取得完整 PDF。',
                'The service will retrieve the complete PDF upon submission.',
              )
            }}
          </p>
          <template v-else-if="uploadInfo">
            <div class="row upload-info">
              <FileText />
              <span class="flex" role="status" ref="receiptLabel" tabindex="-1">
                <bdi>{{ uploadInfo.name || t('已找回的上传文件', 'Recovered upload') }}</bdi>
                <small>
                  · {{ uploadInfo.pages }} {{ t('页', uploadInfo.pages === 1 ? 'page' : 'pages') }} ·
                  <span class="receipt-value">{{ fileSize(uploadInfo.bytes) }}</span>
                </small>
              </span>
              <button
                type="button"
                v-if="!removeAsk && !replaceAsk"
                class="link change-upload"
                @click="replaceAsk = true"
              >
                {{ t('更换', 'Change') }}
              </button>
              <button
                type="button"
                class="icon mini danger"
                :aria-label="t('移除上传文件', 'Remove upload')"
                @click="removeAsk = true"
              >
                <Trash2 />
              </button>
            </div>
            <p class="hint">
              {{ t('原件保留至', 'Upload expires') }}
              {{ new Date(uploadInfo.expires_at).toLocaleString(language) }} ·
              <span class="receipt-value">SHA-256 {{ uploadInfo.sha256.slice(0, 12) }}…</span>
            </p>
            <div v-if="!useUpload && !replaceAsk && !removeAsk" class="form-flow">
              <p>
                {{
                  t(
                    '原件来自之前的上传。请先核对文件名、页数和指纹，再决定是否用于这次翻译。',
                    'This file was uploaded earlier. Verify its name, pages and fingerprint before reuse.',
                  )
                }}
              </p>
              <button
                type="button"
                class="button align-left"
                @click="acceptedUpload = uploadInfo.upload_id"
              >
                {{ t('已核对，使用此文件', 'Verified, use this PDF') }}
              </button>
            </div>
            <template v-if="replaceAsk && !removeAsk">
              <p class="hint">
                {{
                  t(
                    '更换后这里将不再显示原件。服务会保留到过期，也可先点上方删除。',
                    'Replacing hides this receipt. The upload remains on the service until expiry unless you delete it first.',
                  )
                }}
              </p>
              <div class="row">
                <button type="button" class="text" @click="replaceAsk = false">
                  {{ t('取消', 'Cancel') }}
                </button>
                <button type="button" class="button" @click="forgetRecent">
                  {{ t('继续更换', 'Replace file') }}
                </button>
              </div>
            </template>
            <div v-if="removeAsk" class="row">
              <button type="button" class="text" @click="removeAsk = false">
                {{ t('取消', 'Cancel') }}
              </button>
              <button type="button" class="button danger" @click="deleteFile">
                {{ t('从服务删除原件', 'Delete original on service') }}
              </button>
            </div>
          </template>
          <template v-else>
            <label v-if="conn.cloud && uploads.length" class="stack">
              {{ t('已上传的原件', 'Recent uploads') }}
              <select
                @change="
                  uploadInfo = uploads.find(
                    (u) => u.upload_id === ($event.target as HTMLSelectElement).value,
                  )
                "
              >
                <option value="">
                  {{ t('选择原件或上传新文件', 'Choose an existing file or upload') }}
                </option>
                <option v-for="u in uploads" :key="u.upload_id" :value="u.upload_id">
                  {{ u.pages }} {{ t('页', 'pages') }} · {{ fileSize(u.bytes) }} ·
                  {{ u.sha256.slice(0, 12) }}
                </option>
              </select>
            </label>
            <FilePicker
              :label="t('选择 PDF', 'Choose PDF')"
              accept="application/pdf,.pdf"
              :disabled="locked"
              @pick="selectFile"
            />
            <p class="hint">
              {{ t('上限', 'Limit') }} {{ fileSize(caps.max_pdf_bytes) }} · {{ caps.max_pdf_pages }}
              {{ t('页', 'pages') }} · {{ t('服务保留', 'Retained for') }} {{ identity.retention_hours }}
              {{ t('小时', 'hours') }}
            </p>
            <label class="choice">
              <input type="checkbox" v-model="enabled" :disabled="!file || locked" />
              {{
                t(
                  '我有权将整个文件发送至此服务以校验页数。此步不调用模型。',
                  'I may send the whole file to this service for inspection. This step does not use a model.',
                )
              }}
            </label>
            <button
              type="button"
              class="button align-left"
              :class="{ primary: enabled && file && !pending.length }"
              :disabled="!enabled || !file || locked || !!pending.length"
              @click="uploadFile"
            >
              <UploadIcon />
              {{ locked ? t('上传中…', 'Uploading…') : t('确认上传', 'Upload PDF') }}
            </button>
          </template>
        </section>
        <section class="setting-group scope-output" v-if="kind === 'pdf' && canSubmit">
          <div class="setting-group">
            <h3>{{ t('送译范围', 'Translation scope') }}</h3>
            <div class="row output-options">
              <label class="choice">
                <input v-model="preview" name="scope" type="radio" :value="true" />
                {{ t('指定页码', 'Page range') }}
              </label>
              <label class="choice">
                <input v-model="preview" name="scope" type="radio" :value="false" />
                {{ t('全部页面', 'All pages') }}
              </label>
            </div>
            <div v-if="preview" class="input-pair page-range">
              <label class="stack">
                {{ t('起始页', 'First page') }}
                <input required type="number" min="1" :max="maxPages" v-model.number="first" />
              </label>
              <label class="stack">
                {{ t('结束页', 'Last page') }}
                <input required type="number" :min="first" :max="maxPages" v-model.number="last" />
              </label>
            </div>
            <p v-if="pageError" class="error" role="alert">{{ pageError }}</p>
            <small v-else-if="preview">
              {{ t('最多预览 ', 'Preview up to ') + caps.preview_pages + t(' 页。', ' pages. ') }}
              {{ t('仅保留所选页之间的文内跳转。', 'Internal links only work between selected pages.') }}
            </small>
          </div>
          <div class="setting-group">
            <h3>{{ t('输出文件', 'Output files') }}</h3>
            <div class="row output-options">
              <label class="choice">
                <input type="checkbox" v-model="bilingual" />
                {{ t('双语 PDF', 'Bilingual PDF') }}
              </label>
              <label class="choice">
                <input type="checkbox" v-model="mono" />
                {{ t('译文 PDF', 'Translated PDF') }}
              </label>
            </div>
            <p v-if="needsOutput" class="error" role="alert">
              {{ t('至少选择一种输出文件。', 'Choose at least one output file.') }}
            </p>
          </div>
        </section>
      </section>
      <section v-if="canSubmit" class="setting-group model-choice">
        <h3>{{ t('模型与费用', 'Model and cost') }}</h3>
        <div class="model-input" v-if="conn.cloud">
          <label class="stack">
            {{ t('常用配置', 'Model profile') }}
            <select v-model="providerId">
              <option v-for="p in identity.providers" :key="p.id" :value="p.id">
                {{ p.label }} · {{ p.models[0] }}
              </option>
            </select>
          </label>
          <button type="button" class="link" @click="emit('edit', providerId)">
            {{ t('编辑', 'Edit') }}
          </button>
        </div>
        <p
          class="provider-name"
          v-else-if="identity.providers.length === 1 && provider.models.length === 1"
        >
          {{ provider.label }} ·
          <bdi>{{ model }}</bdi>
        </p>
        <div v-else class="input-pair">
          <label class="stack">
            {{ t('提供方', 'Provider') }}
            <select v-model="providerId">
              <option v-for="v in identity.providers" :key="v.id" :value="v.id">{{ v.label }}</option>
            </select>
          </label>
          <label class="stack">
            {{ t('模型', 'Model') }}
            <select v-model="model">
              <option v-for="m in provider.models" :key="m">{{ m }}</option>
            </select>
          </label>
        </div>
        <p class="hint">
          {{ provider.origin }} ·
          {{
            priced
              ? t('按配置单价和 Token 上限估算为 ', 'Estimate at token limits ') + estimate
              : t('未登记价格，费用未知。', 'Pricing unavailable. Cost unknown.')
          }}
        </p>
        <p v-if="priced" class="hint">
          {{ t('每百万 Token 估价', 'Rates per million tokens') }} · {{ t('输入', 'In') }}
          {{ dollars(provider.input_usd_per_million_tokens) }} · {{ t('输出', 'Out') }}
          {{ dollars(provider.output_usd_per_million_tokens) }}
        </p>
        <p class="hint">
          {{ t('任务保留', 'Job retention') }} {{ identity.retention_hours }} {{ t('小时', 'hours') }} ·
          {{ t('回执保留', 'Receipt retention') }} {{ identity.receipt_hours }} {{ t('小时', 'hours') }}
        </p>
        <label v-if="missingKey" class="stack">
          {{ t('此模型的密钥，仅用于本次提交', 'Provider key for this submission') }}
          <input type="password" autocomplete="off" spellcheck="false" required v-model="password" />
        </label>
        <details class="budget" :open="previousLimit">
          <summary>
            {{ t('调用上限', 'Limits') }} · {{ count(budget.requests || 0) }} {{ t('次', 'requests') }} ·
            {{ count(budget.seconds || 0) }}&nbsp;s
            <small>
              {{ t('输入', 'Input') }} {{ count(budget.input_tokens || 0) }} · {{ t('输出', 'Output') }}
              {{ count(budget.output_tokens || 0) }}
              {{ t('Token', 'tokens') }}
            </small>
          </summary>
          <p class="hint" v-if="previousLimit">
            {{
              t(
                '上次任务因额度不足而停止。重译将重新计费，请先核对上限。',
                'The previous job stopped at a limit. Check the limits before starting a new, potentially billable job.',
              )
            }}
          </p>
          <div class="input-pair">
            <label class="stack" v-for="f in fields" :key="f.key">
              {{ f.label }}
              <input
                type="number"
                required
                step="1"
                :min="f.min"
                :max="ceiling[f.key]"
                v-model.number="budget[f.key]"
              />
            </label>
          </div>
          <p class="hint">
            {{
              t(
                '每次调用前会预留输入和输出额度。剩余额度不足时任务会停止。',
                'The service reserves input and output capacity before each call. A job stops if the next call cannot fit.',
              )
            }}
          </p>
          <button v-if="changed" type="button" class="link" @click="budgets[kind] = limitsFor(kind)">
            {{
              t('恢复服务的请求、Token 和时间上限', 'Restore service limits for calls, tokens and time')
            }}
          </button>
        </details>
        <label v-if="priced" class="stack">
          {{ t('最高估算费用（美元，可选）', 'Maximum estimated cost (USD, optional)') }}
          <input
            type="number"
            min="0.000001"
            :max="caps.max_cost_usd ?? 10000"
            step="any"
            v-model.number="money"
          />
        </label>
      </section>
      <section v-if="canSubmit" class="setting-group job-confirm">
        <strong v-if="!pageError && !needsOutput">
          {{
            kind === 'summary'
              ? summaryText
              : preview
                ? pageLabel(first, last)
                : wholeDocument(fromCatalog ? undefined : uploadInfo?.pages)
          }}
          → {{ t('简体中文', 'Simplified Chinese') }}
          <template v-if="kind === 'pdf'">
            ·
            {{
              bilingual && mono
                ? t('双语与译文 PDF', 'Bilingual and translated PDFs')
                : bilingual
                  ? t('双语 PDF', 'Bilingual PDF')
                  : t('译文 PDF', 'Translated PDF')
            }}
          </template>
          ·
          <bdi>{{ model }}</bdi>
        </strong>
        <p class="hint">
          {{
            kind === 'pdf'
              ? t(
                  '服务会处理完整 PDF。模型仅接收所选范围的内容。',
                  'The service processes the complete PDF. Only the selected content goes to the model.',
                )
              : t(
                  '将发送' + summaryText + '及论文 ID。',
                  'Sends ' + summaryText.toLowerCase() + ' and paper ID.',
                )
          }}
          {{ t('不发送笔记或检索历史。', 'Notes and history stay on this device.') }}
        </p>
        <label class="choice">
          <input type="checkbox" v-model="consent" />
          {{
            t(
              '我有权处理所选内容，并同意发送至上述服务和模型，承担可能产生的费用。',
              'I have the right to process this material and authorize the service, model and any charges.',
            )
          }}
        </label>
        <button
          class="button primary"
          type="submit"
          :disabled="
            locked ||
            !consent ||
            !!pageError ||
            needsOutput ||
            !!pending.length ||
            (missingKey && !password.trim())
          "
        >
          {{ locked ? t('正在提交…', 'Submitting…') : t('确认并开始翻译', 'Confirm and translate') }}
        </button>
      </section>
    </fieldset>
    <p v-if="error && !pending.length" class="error" role="alert">{{ error }}</p>
  </form>
</template>
