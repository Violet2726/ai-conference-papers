<script setup lang="ts">
import PaperText from '../ui/PaperText.vue'
import { computed, ref, shallowRef, watch, onBeforeUnmount, nextTick } from 'vue'
import FilePicker from '../ui/FilePicker.vue'
import { FileText, Trash2, Upload as UploadIcon } from '@lucide/vue'
import { digest } from '../../../contracts/bytes.ts'
import type { Paper } from '../../../contracts/catalog.ts'
import { t, count, language, fileSize } from '../ui/preferences.ts'
import {
  connection,
  cloudJobs,
  paperOf,
  pending,
  sending,
  uploadInfo,
  uploads,
  remove,
  serviceIssue,
  sendOrder,
  sendUpload,
  sendUrl,
} from './client.ts'
import { existingResult } from '../../../contracts/editions.ts'
import { sourceHash } from '../library/translations.ts'
import { defaults, prefer, hasKey, profiles } from './profiles.ts'
import type { Order, Task, Output, ModelLimits, Source } from '../../../contracts/translation.ts'
import { dollars, pageLabel, wholeDocument, rangeOf, acceptsUpload } from './status.ts'
const props = defineProps<{
  paper?: Paper | undefined
  snapshot: string
  preferPdf?: boolean
  repeat?: Task | undefined
  recovery?: 'upload' | 'resume' | 'repair' | undefined
}>()
const emit = defineEmits<{ created: [task: Task]; edit: [id: string] }>()
const conn = connection.value!
const { features, identity } = conn
const caps = identity.limits
const history = props.repeat
const choice = conn.cloud ? defaults() : {}
const repair = props.recovery === 'repair' && !!history
const retain = ref(history?.retain ?? choice.retain ?? false)
const summaryHash = ref<string>()
if (conn.cloud && props.paper)
  void sourceHash(props.paper)
    .then((value) => {
      summaryHash.value = value
    })
    .catch(() => {})
const preprint = conn.cloud
  ? props.paper?.evidence.preprint?.match(/^https:\/\/arxiv\.org\/abs\/(\d{4}\.\d{4,5}v\d+)$/)?.[1]
  : undefined
const publisher = props.paper?.pdf_url ? new URL(props.paper.pdf_url).hostname : ''
const continuing = props.recovery === 'resume' && !!history
const blockedSource =
  conn.cloud &&
  props.paper &&
  cloudJobs.value.find(
    (j) => paperOf(j) === props.paper?.id && j.kind === 'pdf' && j.source.type === 'paper',
  )
const uploadFirst =
  props.recovery === 'upload' || (!history && !!blockedSource && acceptsUpload(blockedSource))
if (conn.cloud) {
  // Never silently reuse a file selected on another paper.
  uploadInfo.value =
    history?.source.type === 'upload'
      ? uploads.value.find((u) => u.upload_id === history.source.upload_id)
      : undefined
}
const canFetch = Boolean(
  features.paper_source &&
  props.paper?.pdf_url &&
  (!conn.cloud || !props.paper.pdf_url.startsWith('https://arxiv.org/')) &&
  features.snapshot === props.snapshot,
)
const kind = ref<'summary' | 'pdf'>(
  !features.summary ||
    !props.paper ||
    (history ? history.kind === 'pdf' : props.preferPdf && features.pdf)
    ? 'pdf'
    : 'summary',
)
type SourceMode = 'catalog' | 'file' | 'link' | 'preprint'
const sourceMode = ref<SourceMode>(
  canFetch && !uploadFirst && (history ? history.source.type === 'paper' : !!conn.cloud)
    ? 'catalog'
    : 'file',
)
const fromCatalog = computed(() => sourceMode.value === 'catalog')
const remoteMode = computed(() => sourceMode.value === 'link' || sourceMode.value === 'preprint')
const privateLabel = ref(history?.file_label ?? '')
const file = shallowRef<File>()
const remoteUrl = ref('')
const sources = computed(() => {
  const choices: { id: SourceMode; label: string }[] = []
  if (canFetch)
    choices.push({
      id: 'catalog',
      label: publisher === 'openreview.net' ? t('公开稿', 'OpenReview') : t('出版方', 'Publisher'),
    })
  if (preprint) choices.push({ id: 'preprint', label: t('预印本', 'Preprint') })
  choices.push({ id: 'file', label: t('本地文件', 'Local file') })
  if (conn.cloud) choices.push({ id: 'link', label: t('在线链接', 'PDF link') })
  return choices
})
function selectSource(next: SourceMode) {
  if (sourceMode.value === next || repair || continuing || !sources.value.some((s) => s.id === next))
    return
  file.value = undefined
  remoteUrl.value = next === 'preprint' && preprint ? 'https://arxiv.org/pdf/' + preprint : ''
  enabled.value = false
  error.value = ''
  if (conn.cloud) forgetRecent()
  sourceMode.value = next
}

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
const acceptedUpload = ref(continuing || repair ? (uploadInfo.value?.upload_id ?? '') : '')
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
  privateLabel.value = ''
  if (conn.cloud) sourceMode.value = 'file'
  uploadInfo.value = undefined
  removeAsk.value = false
  replaceAsk.value = false
}
const repairStart =
  history?.quality?.reasons.flatMap((r) => r.source_pages ?? [])[0] ??
  (history?.pages && history.pages !== 'all' ? history.pages.first : 1)
const selection = repair ? { first: repairStart, last: repairStart } : (history?.pages ?? choice.pages)
const preview = ref(selection !== 'all')
const first = ref(selection && selection !== 'all' ? selection.first : 1)
const last = ref(selection && selection !== 'all' ? selection.last : Math.min(2, caps.preview_pages))
const bilingual = ref(
  history?.kind === 'pdf'
    ? history.outputs.includes('bilingual')
    : (choice.bilingual ?? !(conn.cloud && matchMedia('(max-width: 700px)').matches)),
)
const mono = ref(
  history?.kind === 'pdf'
    ? history.outputs.includes('monolingual')
    : (choice.mono ?? !!(conn.cloud && matchMedia('(max-width: 700px)').matches)),
)
const providerId = ref(
  identity.providers.find((p) => p.id === (history?.provider_id ?? choice.provider))?.id ??
    identity.providers[0]!.id,
)
const profile = computed(() => profiles.value.find((m) => m.id === providerId.value))
const changedProfile = computed(
  () =>
    conn.cloud &&
    history &&
    (history.provider_id !== profile.value?.id ||
      (history.profile_version && history.profile_version !== profile.value?.version)),
)
const provider = computed(() => {
  const id = profile.value?.id ?? providerId.value
  return identity.providers.find((p) => p.id === id) ?? identity.providers[0]!
})
const model = ref(
  history && provider.value.models.includes(history.model) ? history.model : provider.value.models[0]!,
)
const replaceOnce = ref(false)
const savedKey = computed(
  () => conn.cloud && profiles.value.some((p) => p.id === providerId.value && p.has_key),
)
watch(replaceOnce, () => {
  password.value = ''
  consent.value = false
})
const missingKey = computed(
  () =>
    provider.value.requires_key &&
    (!conn.cloud || replaceOnce.value || !hasKey.value.has(provider.value.id)),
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
  fromCatalog.value
    ? caps.max_pdf_pages
    : (uploadInfo.value?.pages ?? (conn.cloud ? caps.max_pdf_pages : 1)),
)
const withUpload = computed(
  () =>
    conn.cloud &&
    kind.value === 'pdf' &&
    !fromCatalog.value &&
    !uploadInfo.value &&
    (remoteMode.value ? !!remoteUrl.value.trim() : !!file.value),
)
const canSubmit = computed(() =>
  kind.value === 'summary'
    ? !!props.paper && features.summary
    : features.pdf && (fromCatalog.value ? canFetch : useUpload.value || withUpload.value),
)
const pageError = computed(() => {
  if (repair && history) {
    const r = history.pages
    if (
      !preview.value ||
      first.value < (r && r !== 'all' ? r.first : 1) ||
      last.value > (r && r !== 'all' ? r.last : (history.source_pages ?? 0))
    )
      return t('请选择原译稿范围内的连续页码。', 'Choose pages within the original selection.')
  }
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
    if (conn.cloud && maxPages.value === 2147483647)
      return t('请输入从 1 开始的有效页码。', 'Use whole page numbers starting at 1.')
    return t('页码须在 1–', 'Enter page numbers in the range 1–') + maxPages.value
  }
  if (z < a) return t('结束页不能早于起始页。', 'The last page must follow or match the first.')
  if (z - a + 1 > caps.preview_pages)
    return t(
      '此服务一次最多可选择 ' + caps.preview_pages + ' 页。',
      'Select up to ' + caps.preview_pages + ' pages at a time.',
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
if (history && !continuing) {
  const previous = budgets.value[history.kind]
  for (const { key } of fields.value) previous[key] = Math.min(previous[key], history.limits[key])
}
const ceiling = computed(() => limitsFor(kind.value))
const budget = computed(() => budgets.value[kind.value])
function budgetInput(key: keyof ReturnType<typeof limitsFor>, event: Event) {
  const raw = (event.target as HTMLInputElement).value
  budget.value[key] = raw === '' && conn.cloud ? ceiling.value[key] : Number(raw)
}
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
const waiting = computed(() => !conn.cloud && pending.value.length > 0)
const sameResult = computed(() => {
  const selected = profile.value
  if (!conn.cloud || history || !selected?.has_key || replaceOnce.value || password.value) return
  const pdf = kind.value === 'pdf'
  return existingResult(cloudJobs.value, {
    paper: props.paper?.id,
    kind: kind.value,
    model: model.value,
    provider: providerId.value,
    version: selected.version,
    engine: features.engine,
    snapshot: props.snapshot,
    outputs: pdf
      ? [
          ...(bilingual.value ? ['bilingual' as const] : []),
          ...(mono.value ? ['monolingual' as const] : []),
        ]
      : ['text'],
    pages: pdf ? (preview.value ? { first: first.value, last: last.value } : 'all') : null,
    source: pdf ? (fromCatalog.value ? 'paper' : 'upload') : 'text',
    upload: uploadInfo.value,
    summaryHash: summaryHash.value,
  })
})
const retranslate = ref(false)
watch(
  () => sameResult.value?.id,
  () => {
    retranslate.value = false
  },
)
const reuse = computed(() => sameResult.value && !retranslate.value)
const resumeProblem = computed(
  () =>
    continuing &&
    (!history?.saved_responses ||
      (conn.cloud && history.engine !== features.engine) ||
      history.provider_id !== providerId.value ||
      history.model !== model.value ||
      (history.source.type === 'upload' && history.source.upload_id !== uploadInfo.value?.upload_id) ||
      (history.source.type === 'paper') !== fromCatalog.value ||
      (history.pages === 'all'
        ? preview.value
        : !preview.value || history.pages?.first !== first.value || history.pages?.last !== last.value)),
)
watch([provider, () => profile.value?.version], ([now, version], [old, before]) => {
  if (!now) return
  if (old?.id === now.id && version === before) return
  if (now.id !== providerId.value) providerId.value = now.id
  if (before !== undefined && before !== version && old?.id === now.id)
    error.value = t(
      '模型配置已更新，请核对后再提交。',
      'The profile changed. Review it before submitting.',
    )
  consent.value = false
  replaceOnce.value = false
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
    remoteUrl,
    sourceMode,
    privateLabel,
    preview,
    first,
    last,
    model,
    providerId,
    mono,
    bilingual,
    budget,
    retain,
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
    if (x && !conn.cloud) {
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
async function uploadFile(combined = false) {
  const chosen = file.value
  if ((!chosen && !remoteMode.value) || locked.value || (!combined && !enabled.value)) return
  busy.value = true
  error.value = ''
  try {
    if (remoteMode.value) {
      const item = await sendUrl(remoteUrl.value.trim(), props.paper?.id)
      if (!active || connection.value !== conn) return
      uploadInfo.value = item
      acceptedUpload.value = item.upload_id
      remoteUrl.value = ''
      return item
    }
    if (!chosen) return
    const bytes = new Uint8Array(await chosen.arrayBuffer())
    if (new TextDecoder().decode(bytes.slice(0, 5)) !== '%PDF-') {
      error.value = t('请选择 PDF 文件。', 'Select a PDF file.')
      return
    }
    const hash = await digest(bytes)
    // Local reading and hashing can outlive this dialog or its connection.
    if (!active || connection.value !== conn) return
    const receipt = await sendUpload(chosen, hash, props.paper?.id)
    if (connection.value !== conn) return
    uploadInfo.value = { ...receipt, name: chosen.name }
    acceptedUpload.value = receipt.upload_id
    file.value = undefined
    await nextTick()
    if (!combined && document.activeElement === document.body) receiptLabel.value?.focus()
    return receipt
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
    reuse.value ||
    resumeProblem.value ||
    waiting.value
  )
    return
  const approvedVersion = profile.value?.version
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
  if (withUpload.value) {
    // A single authorization covers the selected file and exact translation.
    // If the file is shorter, keep it for correction without sending a model request.
    const checked = await uploadFile(true)
    if (!active || connection.value !== conn || !checked || pageError.value || reuse.value) return
    if (approvedVersion !== profile.value?.version) {
      error.value = t('模型已更新，请重新确认。', 'Model updated. Review before submitting.')
      return
    }
  }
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
    const item = await sendOrder(
      order,
      provider.value.requires_key ? password.value.trim() : '',
      continuing ? history?.id : undefined,
      source.type === 'upload' && conn.cloud ? privateLabel.value.trim() || undefined : undefined,
      conn.cloud && order.kind === 'pdf' ? retain.value : undefined,
      repair ? history?.id : undefined,
      approvedVersion,
    )
    if (conn.cloud && connection.value === conn && !repair && !continuing)
      prefer(order.provider_id, order)
    emit('created', item)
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
          v-if="features.pdf && paper && features.summary && !repair && !continuing"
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
        <p class="notice" v-if="changedProfile">
          {{
            t(
              '原任务的模型配置已更改。新任务会使用下方当前配置，请确认接口与模型。',
              'The original profile changed. Check the current endpoint and model before submitting.',
            )
          }}
        </p>
        <p v-if="repair" class="hint">
          {{
            t(
              '使用已核验的同一原件，只翻译下方页段。新文件单独保存，原译稿保持不变。',
              'Translate selected pages of the verified original. The new file is separate.',
            )
          }}
        </p>
        <p v-else-if="history" class="hint">
          {{
            continuing
              ? t(
                  '继续同一份原文和页段，匹配的翻译片段会复用，其余调用可能计费。',
                  'Resume the same file and pages. Matching responses are reused. Other calls may incur charges.',
                )
              : props.recovery === 'upload'
                ? t(
                    '已沿用原页码和输出设置。请选择这篇论文的原文。',
                    'Pages and outputs restored. Choose the PDF for this paper.',
                  )
                : t(
                    '将按以下设置新建任务，模型调用可能再次计费。',
                    'A new translation may incur additional charges.',
                  )
          }}
        </p>
        <div v-if="reuse && sameResult" class="reuse-panel">
          <strong>
            {{
              fromCatalog && kind === 'pdf'
                ? t('同一目录版本下的已有译稿', 'Previous copy from this catalog')
                : t('有匹配的译稿', 'Matching translation')
            }}
          </strong>
          <p v-if="kind === 'pdf'" class="hint">
            SHA-256 {{ sameResult.source_sha256.slice(0, 16) }}… ·
            {{ new Date(sameResult.created_at).toLocaleDateString(language) }}
          </p>
          <p class="hint">{{ rangeOf(sameResult) }} · {{ sameResult.model }}</p>
          <div class="row">
            <button type="button" class="button primary" @click="emit('created', sameResult)">
              {{
                kind === 'summary'
                  ? t('查看摘要对照', 'Review translation')
                  : t('查看已有 PDF', 'View PDF')
              }}
            </button>
            <button type="button" class="text" @click="retranslate = true">
              {{ t('重新翻译', 'Translate again') }}
            </button>
          </div>
        </div>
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
          <div
            v-if="sources.length > 1 && !repair && !continuing && (!uploadInfo || fromCatalog)"
            class="tabs control-pair source-modes"
            :class="{ 'source-four': sources.length === 4 }"
            role="group"
            :aria-label="t('原文来源', 'PDF source')"
          >
            <button
              type="button"
              v-for="choice of sources"
              :key="choice.id"
              :aria-pressed="sourceMode === choice.id"
              @click="selectSource(choice.id)"
            >
              {{ choice.label }}
            </button>
          </div>
          <p v-if="fromCatalog && paper?.pdf_url" class="hint source-address">
            <a class="link" :href="paper.pdf_url" target="_blank" rel="noreferrer noopener">
              {{
                publisher === 'openreview.net' ? t('OpenReview 公开稿', 'OpenReview copy') : publisher
              }}
              ↗
            </a>
          </p>
          <p v-else-if="sourceMode === 'preprint' && preprint && !uploadInfo" class="hint">
            <a class="link" :href="paper?.evidence.preprint" rel="noreferrer" target="_blank">
              arXiv {{ preprint }} ↗
            </a>
            {{
              t(
                '内容和页码可能与会议版不同。',
                'Text and page numbers may differ from the conference version.',
              )
            }}
          </p>
          <p v-else-if="paper && features.paper_source && features.snapshot !== snapshot" class="hint">
            {{
              t(
                '目录版本不一致，请选择有权处理的文件。',
                'Catalog versions differ. Select a PDF you may process.',
              )
            }}
          </p>
          <p
            v-else-if="sourceMode === 'file' && conn.cloud && paper?.pdf_url && !uploadInfo"
            class="hint"
          >
            <a class="link" :href="paper.pdf_url" target="_blank" rel="noreferrer noopener">
              {{ t('打开原文 PDF', 'Open original PDF') }} ↗
            </a>
            {{
              t(
                '在浏览器下载后，选择该文件即可继续。',
                'Download the paper in your browser, then choose the file here.',
              )
            }}
          </p>
          <template v-if="!fromCatalog && uploadInfo">
            <div class="row upload-info">
              <FileText />
              <span class="flex" role="status" ref="receiptLabel" tabindex="-1">
                <bdi>
                  {{
                    uploadInfo.label ||
                    uploadInfo.name ||
                    uploadInfo.origin ||
                    t('已找回的上传文件', 'Recovered upload')
                  }}
                </bdi>
                <small>
                  · {{ uploadInfo.pages }} {{ t('页', uploadInfo.pages === 1 ? 'page' : 'pages') }} ·
                  <span class="receipt-value">{{ fileSize(uploadInfo.bytes) }}</span>
                </small>
              </span>
              <button
                type="button"
                v-if="!repair && !continuing && !removeAsk && !replaceAsk"
                class="link change-upload"
                @click="conn.cloud ? forgetRecent() : (replaceAsk = true)"
              >
                {{ t('更换', 'Change') }}
              </button>
              <button
                type="button"
                class="icon mini danger"
                v-if="!repair && !continuing"
                :aria-label="t('移除上传文件', 'Remove upload')"
                @click="removeAsk = true"
              >
                <Trash2 />
              </button>
            </div>
            <p class="hint">
              <template v-if="uploadInfo.expires_at">
                {{ t('原件保留至', 'Upload expires') }}
                {{ new Date(uploadInfo.expires_at).toLocaleString(language) }}
              </template>
              <span v-else>{{ t('已长期保存', 'Kept until deleted') }}</span>
              ·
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
                    '更换不会删除原件，也可先点上方删除。',
                    'Changing the selection keeps the original unless you delete it.',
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
          <template v-else-if="!fromCatalog && sourceMode !== 'preprint'">
            <label v-if="conn.cloud && sourceMode === 'file' && uploads.length" class="stack">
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
                  {{ u.label ? u.label + ' · ' : '' }}{{ u.pages }} {{ t('页', 'pages') }} ·
                  {{ fileSize(u.bytes) }} ·
                  {{ u.sha256.slice(0, 12) }}
                </option>
              </select>
            </label>
            <template v-if="remoteMode">
              <label class="stack">
                {{ t('公开 PDF 链接', 'Public PDF URL') }}
                <input
                  required
                  type="url"
                  v-model="remoteUrl"
                  autocomplete="off"
                  maxlength="2048"
                  placeholder="https://arxiv.org/pdf/…"
                />
              </label>
              <p class="hint">
                {{
                  t(
                    '填写可直接下载的 HTTPS 地址。不会读取浏览器登录信息，请勿提交含访问令牌的链接。',
                    'Use a direct public HTTPS link without access tokens. Browser credentials are never sent.',
                  )
                }}
              </p>
            </template>
            <FilePicker
              v-else
              :label="t('选择 PDF', 'Choose PDF')"
              accept="application/pdf,.pdf"
              :disabled="locked"
              @pick="selectFile"
            />
            <p class="hint">
              {{ t('单个文件上限', 'File limit') }} {{ fileSize(caps.max_pdf_bytes) }}
              <template v-if="!conn.cloud">
                · {{ caps.max_pdf_pages }} {{ t('页', 'pages') }} · {{ t('服务保留', 'Retained for') }}
                {{ identity.retention_hours }} {{ t('小时', 'hours') }}
              </template>
              <template v-else>
                ·
                {{
                  t(
                    '原件和译稿默认保留 7 天，可长期保存。',
                    'Keep originals and translations for 7 days or choose to keep them indefinitely.',
                  )
                }}
              </template>
            </p>
            <label v-if="!conn.cloud" class="choice">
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
              :class="{ primary: enabled && file && !waiting }"
              :disabled="!enabled || !file || locked || waiting"
              v-if="!conn.cloud"
              @click="uploadFile()"
            >
              <UploadIcon />
              {{ locked ? t('上传中…', 'Uploading…') : t('确认上传', 'Upload PDF') }}
            </button>
          </template>
          <label
            v-if="
              conn.cloud &&
              !fromCatalog &&
              sourceMode !== 'preprint' &&
              canSubmit &&
              !continuing &&
              !repair
            "
            class="stack"
          >
            {{ t('文献名称（可选）', 'Document title (optional)') }}
            <input
              type="text"
              v-model="privateLabel"
              maxlength="200"
              autocomplete="off"
              :placeholder="
                uploadInfo?.label || t('方便在其他设备上识别', 'Recognize this paper on other devices')
              "
            />
            <small class="hint">
              {{
                t(
                  '只保存你填写的名称，不会上传本地文件名。',
                  'Only the title you enter is saved. Local filenames stay on this device.',
                )
              }}
            </small>
          </label>
        </section>
        <section class="setting-group scope-output" v-if="kind === 'pdf' && canSubmit">
          <div class="setting-group">
            <h3>{{ t('送译范围', 'Translation scope') }}</h3>
            <div class="row output-options">
              <label class="choice">
                <input v-model="preview" name="scope" type="radio" :value="true" />
                {{ t('指定页码', 'Page range') }}
              </label>
              <label v-if="!repair" class="choice">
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
              <template v-if="caps.preview_pages < caps.max_pdf_pages">
                {{ t('最多选择 ', 'Select up to ') + caps.preview_pages + t(' 页。', ' pages. ') }}
              </template>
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
            <label v-if="conn.cloud" class="choice">
              <input type="checkbox" v-model="retain" />
              {{ t('长期保存本次译稿', 'Keep this translation') }}
              <small v-if="!retain">{{ t('默认保留 7 天', '7 days by default') }}</small>
            </label>
            <p v-if="needsOutput" class="error" role="alert">
              {{ t('至少选择一种输出文件。', 'Choose at least one output file.') }}
            </p>
          </div>
        </section>
      </section>
      <section v-if="canSubmit" class="setting-group model-choice">
        <h3>
          {{ conn.cloud ? t('翻译模型', 'Translation model') : t('模型与费用', 'Model and cost') }}
        </h3>
        <div class="model-input" v-if="conn.cloud">
          <label class="stack">
            <select v-model="providerId" :aria-label="t('常用配置', 'Model profile')">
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
        <p v-if="conn.cloud" class="hint">
          {{ provider.origin }}
          <template v-if="savedKey && !replaceOnce">
            · {{ t('账号密钥 ••••', 'Account key ••••') }}
          </template>
        </p>
        <p v-else class="hint">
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
        <p v-if="!conn.cloud" class="hint">
          {{ t('任务保留', 'Job retention') }} {{ identity.retention_hours }} {{ t('小时', 'hours') }} ·
          {{ t('回执保留', 'Receipt retention') }} {{ identity.receipt_hours }} {{ t('小时', 'hours') }}
        </p>
        <label v-if="savedKey" class="choice">
          <input type="checkbox" v-model="replaceOnce" />
          {{ t('仅本次使用其他密钥', 'Use a different key for this job only') }}
        </label>
        <label v-if="missingKey" class="stack">
          {{ t('此模型的密钥，仅用于本次提交', 'Provider key for this submission') }}
          <input type="password" autocomplete="off" spellcheck="false" required v-model="password" />
        </label>
        <details class="budget" :open="previousLimit">
          <summary v-if="conn.cloud">
            {{ t('高级设置与用量上限', 'Advanced settings and usage limits') }}
            <small v-if="changed">{{ t('已设置自选上限', 'Custom limits applied') }}</small>
          </summary>
          <summary v-else>
            {{ t('调用上限', 'Limits') }} · {{ count(budget.requests || 0) }} {{ t('次', 'requests') }} ·
            {{ count(budget.seconds || 0) }}&nbsp;s
            <small>
              {{ t('输入', 'Input') }} {{ count(budget.input_tokens || 0) }} · {{ t('输出', 'Output') }}
              {{ count(budget.output_tokens || 0) }}
              {{ t('Token', 'tokens') }}
            </small>
          </summary>
          <p v-if="conn.cloud" class="hint">
            {{
              t(
                '可选填预算上限。留空时按平台资源和模型能力执行。实际费用以模型账单为准。',
                'Set optional limits or leave blank to use available capacity. Your provider determines charges.',
              )
            }}
          </p>
          <p class="hint" v-if="previousLimit && !continuing">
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
                :required="!conn.cloud"
                inputmode="numeric"
                step="1"
                :min="f.min"
                :max="ceiling[f.key]"
                :placeholder="conn.cloud ? t('可选', 'Optional') : ''"
                :value="conn.cloud && budget[f.key] === 2147483647 ? '' : budget[f.key]"
                @input="budgetInput(f.key, $event)"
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
      <section v-if="canSubmit && !reuse" class="setting-group job-confirm">
        <p v-if="resumeProblem" class="error" role="alert">
          {{
            t(
              '继续翻译须保持原模型、原文件和页码。若要更改，请另建任务。',
              'Continuation requires the same model, file and pages. Start a new job to change them.',
            )
          }}
        </p>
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
            <template v-if="sourceMode === 'preprint'">· arXiv {{ preprint }}</template>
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
          {{
            conn.cloud
              ? t(
                  missingKey || replaceOnce
                    ? '单次密钥会在任务结束时清除。'
                    : '不会发送笔记或检索记录。',
                  missingKey || replaceOnce
                    ? 'The one-time key is cleared when the job ends.'
                    : 'Notes and searches stay private.',
                )
              : t('不发送笔记或检索历史。', 'Notes and history stay on this device.')
          }}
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
            waiting ||
            resumeProblem ||
            (missingKey && !password.trim())
          "
        >
          {{
            locked
              ? withUpload
                ? remoteMode
                  ? t('获取并检查原文…', 'Checking linked PDF…')
                  : t('上传并检查原文…', 'Checking PDF…')
                : t('正在提交…', 'Submitting…')
              : withUpload
                ? remoteMode
                  ? t('获取并翻译', 'Fetch and translate')
                  : t('上传并翻译', 'Upload and translate')
                : continuing
                  ? t('确认继续翻译', 'Confirm and resume')
                  : t('确认并开始翻译', 'Confirm and translate')
          }}
        </button>
      </section>
    </fieldset>
    <p v-if="error && !waiting" class="error" role="alert">{{ error }}</p>
  </form>
</template>
