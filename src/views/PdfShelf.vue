<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ChevronRight, FileText, Bookmark, CircleCheck } from '@lucide/vue'
import {
  connection,
  cloudJobs,
  paperOf,
  keepJob,
  listJobs,
  viewing,
  serviceIssue,
  restoreCloud,
} from '../translation/client.ts'
import { ongoing, recentJobCount, type Task } from '../translation/contract.ts'
import { briefStatus, documentName, editionRange, modelLabel } from '../translation/status.ts'
import { readablePdf } from '../translation/matching.ts'
import { jobPapers } from '../translation/activity.ts'
import PdfLinks from '../translation/PdfLinks.vue'
import { t, language, notify } from '../ui/preferences.ts'
import PaperText from '../ui/PaperText.vue'
import LocalSearch from '../ui/LocalSearch.vue'
import { items } from '../library/library.ts'
import { pdfStart } from '../library/pdf-position.ts'
import { recordVisits } from '../ui/preferences.ts'
import { inList, localMarks } from '../ui/search.ts'
import { selected, sheet, localFilter, libraryTerm as term } from '../workspace.ts'
import { expired } from '../account/session.ts'

const life = new AbortController()
const { paperFor, titles, pending } = jobPapers(life.signal)
const cursor = ref<string | null>()
const loading = ref(false),
  issue = ref(''),
  saving = ref('')
const kept = ref(false),
  limit = ref(20)
const running = computed(() => cloudJobs.value.filter((job) => job.kind === 'pdf' && ongoing(job)))
watch(running, (active) => void titles(active), { immediate: true })
const source = computed(() => cloudJobs.value.filter((job) => readablePdf(job)))
const files = computed(() => {
  const filter = localFilter.value
  return source.value.flatMap((job) => {
    if (kept.value && job.expires_at) return []
    const card = paperFor(job)
    const title = card?.title || documentName(job, undefined)
    const detail = editionRange(job, title !== job.file_label)
    const model = modelLabel(job)
    if (filter && ![title, detail, model].some((x) => filter.test(x)) && !(card && inList(card, filter)))
      return []
    const page =
      card && recordVisits.value === 'enabled' ? pdfStart(job, items.get(card.id)?.pdfPosition) : 1
    const sourcePage = page + (job.pages && job.pages !== 'all' ? job.pages.first - 1 : 0)
    return [{ job, card, title, detail, model, page, sourcePage }]
  })
})
// A catalog title can replace a one-line ID with four lines on phones.
// Only expose actions above the first title still being resolved, so a tap
// cannot land on a different row. Failed lookups fall back to file labels.
const rows = computed(() => {
  const batch = files.value.slice(0, limit.value)
  if (!pending.size) return batch
  const first = batch.findIndex(({ job, card }) => !card && pending.has(paperOf(job) ?? ''))
  return first < 0 ? batch : batch.slice(0, first)
})
const more = computed(() => !!cursor.value || limit.value < files.value.length)
watch(
  [source, limit, term, kept],
  ([tasks, n, filter, permanent]) => void titles(filter || permanent ? tasks : tasks.slice(0, n)),
  { immediate: true },
)
async function load() {
  if (loading.value || !connection.value?.cloud || cursor.value === null) return
  loading.value = true
  issue.value = ''
  try {
    do {
      const from: string | undefined = cursor.value ?? undefined
      const batch = await listJobs(life.signal, undefined, from, 'pdf')
      if (life.signal.aborted) return
      cursor.value = batch.next_cursor === from ? null : batch.next_cursor
    } while (cursor.value && (term.value || kept.value || files.value.length < limit.value))
  } catch (e) {
    if (!life.signal.aborted) issue.value = serviceIssue(e)
  } finally {
    loading.value = false
  }
}
function resetFilters() {
  term.value = ''
  kept.value = false
}
function showMore() {
  limit.value += 20
  if (files.value.length < limit.value) void load()
}
watch([term, kept], () => {
  limit.value = 20
  if (term.value || kept.value) void load()
})
watch(
  connection,
  (c) => {
    cursor.value = undefined
    if (!c?.cloud) return
    if (cloudJobs.value.length >= recentJobCount) void load()
    else cursor.value = null
  },
  { immediate: true },
)
onBeforeUnmount(() => life.abort())
function inspect(job?: Task) {
  if (job && !connection.value?.cloud) return
  selected.value = undefined
  viewing.value = job?.id ?? ''
  sheet.value = 'translate'
}
async function keep(job: Task) {
  if (saving.value || !connection.value?.cloud) return
  saving.value = job.id
  try {
    await keepJob(job.id)
  } catch (e) {
    notify(serviceIssue(e))
  } finally {
    saving.value = ''
  }
}
function date(value: string) {
  return new Date(value).toLocaleDateString(language.value, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  })
}
</script>
<template>
  <div class="within-list pdf-filters" v-if="connection?.cloud && (source.length || term || kept)">
    <LocalSearch
      v-model="term"
      :label="t('查找 PDF 译稿', 'Find a PDF translation')"
      :placeholder="t('查找题名、作者、会议或模型', 'Title, author, venue or model')"
    />
    <button class="text" :class="{ on: kept }" :aria-pressed="kept" @click="kept = !kept">
      <Bookmark />
      {{ t('已长期保存', 'Kept') }}
    </button>
  </div>
  <p v-if="issue" class="notice" role="alert">
    {{ issue }}
    <button class="link" @click="load">{{ t('重试', 'Retry') }}</button>
  </p>
  <div v-if="connection?.cloud && running.length && !term && !kept" class="pdf-running">
    <button v-for="job in running" :key="job.id" @click="inspect(job)">
      <span>{{ briefStatus(job) }}</span>
      <span><PaperText :text="paperFor(job)?.title || documentName(job, undefined)" math /></span>
      <ChevronRight />
    </button>
  </div>
  <div v-if="!connection?.cloud" class="blank">
    <h2>{{ t('云端译稿', 'Cloud PDFs') }}</h2>
    <button v-if="expired" class="button" @click="sheet = 'account'">
      {{ t('重新登录', 'Sign in again') }}
    </button>
    <button v-else-if="connection" class="button" @click="inspect()">
      {{ t('切换翻译服务', 'Switch service') }}
    </button>
    <button v-else class="button" @click="restoreCloud()">
      {{ t('连接云端', 'Connect to cloud') }}
    </button>
  </div>
  <div
    v-else-if="!rows.length && !loading && !pending.size && !issue && (!running.length || kept || term)"
    class="blank"
  >
    <FileText />
    <h2>
      {{
        term || kept
          ? t('没有匹配的译稿', 'No matching PDFs')
          : t('还没有 PDF 译稿', 'No translated PDFs yet')
      }}
    </h2>
    <button v-if="term || kept" class="button" @click="resetFilters">
      {{ t('清除筛选', 'Clear filters') }}
    </button>
    <button v-else class="button" @click="inspect()">
      {{ t('翻译与任务', 'Translation and jobs') }}
    </button>
  </div>
  <article
    v-for="{ job, title, detail, model, card, page, sourcePage } in rows"
    :key="job.id"
    class="pdf-entry"
  >
    <h2>
      <button @click="inspect(job)" :title="t('查看任务详情', 'View job details')">
        <PaperText :text="title" :hits="localMarks(title, localFilter)" math />
        <ChevronRight />
      </button>
    </h2>
    <p class="pdf-details">
      <span>
        <b v-if="card">{{ card.venue }} {{ card.year }} ·</b>
        {{ detail }}
      </span>
      <span>{{ model }}</span>
    </p>
    <div class="pdf-entry-actions">
      <PdfLinks :task="job" :card="card" />
      <button v-if="job.expires_at" class="text keep-file" :disabled="!!saving" @click="keep(job)">
        <Bookmark />
        {{ saving === job.id ? t('保存中…', 'Saving…') : t('长期保存', 'Keep') }}
      </button>
      <span v-else class="kept">
        <CircleCheck />
        {{ t('已长期保存', 'Kept') }}
      </span>
    </div>
    <p class="pdf-stamp">
      <span v-if="page > 1">
        {{
          sourcePage === page
            ? t('上次读到第 ' + page + ' 页', 'Last read p. ' + page)
            : t('上次读到原文第 ' + sourcePage + ' 页', 'Last read source p. ' + sourcePage)
        }}
      </span>
      <time :datetime="job.created_at">{{ date(job.created_at) }}</time>
      <span v-if="job.expires_at">
        {{ t('有效期至 ', 'Available until ') }}
        <time :datetime="job.expires_at">{{ date(job.expires_at) }}</time>
      </span>
    </p>
  </article>
  <p v-if="loading || pending.size" class="hint" role="status">
    {{ t('正在整理译稿…', 'Loading translations…') }}
  </p>
  <button v-else-if="more && !issue" class="button show-more" @click="showMore">
    {{ t('显示更多', 'Show more') }}
  </button>
</template>
<style>
.pdf-running button {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 0.75rem;
  min-height: 3rem;
  font-size: var(--label);
  color: var(--body);
  text-align: left;
  border-bottom: 1px solid var(--line);
}
.pdf-running button span:first-child {
  color: var(--key);
  font-weight: 570;
  flex: none;
}
.pdf-running button span:nth-child(2) {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pdf-running button:hover {
  color: var(--key);
}
.pdf-running svg {
  width: 1rem;
  flex: none;
  color: var(--dim);
}
.pdf-entry {
  padding: 1.3rem 0 1.15rem;
  border-bottom: 1px solid var(--line);
  position: relative;
}
.pdf-entry h2 {
  font-size: var(--card);
  font-weight: 595;
  line-height: 1.42;
}
.pdf-entry h2 button {
  font: inherit;
  letter-spacing: inherit;
  display: flex;
  text-align: left;
  gap: 1rem;
  align-items: flex-start;
  width: 100%;
  justify-content: space-between;
}
.pdf-entry h2 button:hover {
  color: var(--key);
}
.pdf-entry h2 svg {
  margin-top: 0.22rem;
  width: 1.12rem;
  height: 1.12rem;
  color: var(--dim);
  flex: none;
}
.pdf-details {
  font-size: var(--label);
  margin-top: 0.4rem;
  color: var(--dim);
}
.pdf-details > span {
  display: inline-block;
  max-width: 100%;
  overflow-wrap: anywhere;
  text-wrap: balance;
}
.pdf-details b {
  color: var(--body);
  font-weight: 530;
}
.pdf-entry-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.25rem 1rem;
  margin-top: 0.58rem;
}
.pdf-entry .keep-file,
.pdf-entry .kept {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  font-size: var(--small);
  margin-left: auto;
}
.pdf-entry .kept {
  color: var(--dim);
}
.pdf-entry .kept svg,
.pdf-entry .keep-file svg {
  width: 1rem;
  height: 1rem;
}
.pdf-details,
.pdf-stamp {
  display: flex;
  flex-wrap: wrap;
  column-gap: 1em;
  overflow: clip;
}
.pdf-stamp {
  color: var(--dim);
  font-size: var(--small);
  font-variant-numeric: tabular-nums;
}
.pdf-stamp > * {
  display: inline-block;
  text-wrap: balance;
  max-width: 100%;
}
.pdf-details > * + *::before,
.pdf-stamp > * + *::before {
  content: '·';
  position: relative;
  display: inline-block;
  inset-inline-start: -0.65em;
  width: 0;
}
@container library (min-width:65rem) {
  .pdf-entry {
    display: grid;
    grid-template-columns: minmax(0, 1fr) fit-content(42%);
    column-gap: 1.5rem;
  }
  .pdf-stamp {
    grid-column: 2;
    grid-row: 1;
    justify-content: flex-end;
    align-self: start;
    padding-top: 0.2rem;
    text-wrap: balance;
  }
  .pdf-entry h2 {
    grid-area: 1/1;
  }
  .pdf-entry-actions,
  .pdf-details {
    grid-column: 1/-1;
  }
  .pdf-entry h2 svg {
    display: none;
  }
}
@container library (max-width:35rem) {
  .pdf-entry h2 {
    font-size: 1.08rem;
  }
  .pdf-entry-actions {
    gap: 0.3rem 0.85rem;
  }
  .pdf-entry .keep-file {
    padding-inline: 0;
  }
  .pdf-stamp {
    font-size: 0.8rem;
  }
}
</style>
