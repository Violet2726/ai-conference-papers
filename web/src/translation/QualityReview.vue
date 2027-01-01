<script setup lang="ts">
import { computed } from 'vue'
import { Info, TriangleAlert } from '@lucide/vue'
import type { Task, Output } from '../../../contracts/translation.ts'
import { locatedReasons } from '../../../contracts/editions.ts'
import { t } from '../ui/preferences.ts'
import {
  processingNote,
  processingOnly,
  evidenceLabel,
  alignmentText,
  reasonText,
  reviewPages,
  pdfName,
  pageLabel,
} from './status.ts'
const props = defineProps<{
  task: Task
  canOpen: boolean
  reviewKind: Exclude<Output, 'text'>
  current?: number
}>()
const reasons = computed(() => {
  const all = locatedReasons(props.task.quality)
  const n = props.current
  const priority = (reason: (typeof all)[number]) =>
    (n && !reason.output_pages?.includes(n) ? 2 : 0) + Number(processingNote(reason))
  return all.sort((a, b) => priority(a) - priority(b))
})
const notesOnly = computed(() => processingOnly(reasons.value))
const coverage = computed(() => {
  if (props.task.kind !== 'pdf') return []
  const counts = props.task.quality?.coverage
  if (!counts) return []
  const items: [string, string | number][] = []
  if (counts.checked_pages != null && counts.source_pages)
    items.push([t('已检查页数', 'Pages checked'), counts.checked_pages + ' / ' + counts.source_pages])
  if (counts.verified != null && counts.required)
    items.push([t('自动核验通过', 'Units verified'), counts.verified + ' / ' + counts.required])
  if (counts.retained) items.push([t('保留原文', 'Units retained'), counts.retained])
  return items
})
function sourceNumber(page: number) {
  return props.task.quality?.page_mapping[page - 1]?.source_page ?? page
}
function reviewTitle(page: number) {
  const source = sourceNumber(page)
  const target = pdfName(props.reviewKind) + ' · ' + pageLabel(page, page)
  return source && source !== page
    ? t('原文第 ' + source + ' 页', 'Source page ' + source) + ' → ' + target
    : target
}
</script>
<template>
  <div v-if="task.status === 'succeeded' && task.artifact_state === 'available'" class="quality-report">
    <p v-if="task.quality?.level === 'retained_only'" class="error">
      {{
        t(
          '文件仅包含原始内容，未生成译文。',
          'The file contains only original content. No translation was produced.',
        )
      }}
    </p>
    <p v-else-if="task.quality?.level === 'review'" class="review-flag">
      <Info v-if="notesOnly" class="note-icon" aria-hidden="true" />
      <TriangleAlert v-else aria-hidden="true" />
      {{ notesOnly ? t('阅读提示', 'Reading notes') : t('对照原文核对', 'Check against the original') }}
      <template v-if="task.kind === 'pdf' && canOpen && reasons.some((r) => r.output_pages?.length)">
        · {{ pdfName(reviewKind) }}
      </template>
    </p>
    <p v-else class="hint">
      {{
        t(
          '机器译文未经人工核对，请参照原文。',
          'Machine translation, not reviewed by a person. Check the original.',
        )
      }}
    </p>
    <dl v-if="coverage.length" class="review-counts">
      <div v-for="[label, value] in coverage" :key="label">
        <dt>{{ label }}</dt>
        <dd>{{ value }}</dd>
      </div>
    </dl>
    <p v-if="coverage.length" class="hint">
      {{
        t(
          '内容单元按版面划分，自动检查未评估语义准确性。',
          'Units follow the page layout. Automatic checks do not assess meaning.',
        )
      }}
    </p>
    <section v-if="task.quality?.reasons.length" class="job-review">
      <div v-for="(item, i) in reasons" :key="i" class="quality-signal">
        <div class="quality-text">
          <p>
            <template v-if="!notesOnly">
              <strong>{{ evidenceLabel(item) }}</strong>
              ·
            </template>
            {{ reasonText(item) }}
          </p>
          <p v-if="item.unverified_block_count != null || item.unverified_source_char_share">
            {{ alignmentText(item) }}
          </p>
          <p v-for="(term, index) in item.terminology_terms" :key="index">
            <bdi>{{ term.src }}</bdi>
            →
            <bdi>{{ term.tgt }}</bdi>
            · {{ t('字面匹配', 'Literal matches') }} {{ term.rendered_rows }} / {{ term.source_rows }}
          </p>
        </div>
        <component
          v-if="
            canOpen && task.kind === 'pdf' && task.available_outputs.length && item.output_pages?.length
          "
          :is="item.output_pages.length > 6 ? 'details' : 'div'"
          class="review-pages"
          :open="
            (item.output_pages.length > 6 && current && item.output_pages.includes(current)) || undefined
          "
        >
          <summary v-if="item.output_pages.length > 6">
            {{
              t('涉及 ' + item.output_pages.length + ' 页', item.output_pages.length + ' pages to check')
            }}
          </summary>
          <div class="review-targets">
            <span>
              {{
                item.output_pages.some((n) => sourceNumber(n) !== n)
                  ? t('原文页码', item.output_pages.length === 1 ? 'Source page' : 'Source pages')
                  : t('页码', item.output_pages.length === 1 ? 'Page' : 'Pages')
              }}
            </span>
            <slot
              v-for="page in item.output_pages"
              :key="page"
              :page="page"
              :label="reviewTitle(page)"
              :source="sourceNumber(page)"
            />
          </div>
        </component>
        <span v-else-if="item.source_pages?.length || item.output_pages?.length" class="review-location">
          {{ reviewPages(item) }}
        </span>
      </div>
    </section>
  </div>
</template>
<style>
.quality-text p:first-child {
  color: var(--body);
  font-weight: 460;
}
.quality-signal {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: baseline;
  gap: 0.15rem 1rem;
}
.quality-signal + .quality-signal {
  border-top: 1px solid var(--line);
  padding-top: 0.52rem;
}
.quality-text {
  min-width: 0;
}
.quality-text p + p {
  margin-top: 0.15rem;
}
.review-location,
.review-pages {
  max-width: 16.7rem;
  font-variant-numeric: tabular-nums;
}
.review-location {
  text-align: right;
}
.review-pages[open] {
  grid-column: 1/-1;
  max-width: none;
}
.review-pages summary {
  color: var(--key);
  cursor: pointer;
  min-height: 1.75rem;
}
.review-targets {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.15rem;
}
.review-targets span {
  margin-right: 0.3rem;
}
.review-jump {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 2rem;
  min-width: 2rem;
  padding-inline: 0.25rem;
  border-radius: 6px;
  color: var(--key);
  font-weight: 550;
  border: 1px solid var(--line);
  background: var(--paper);
}
.review-jump:hover {
  background: var(--tint);
  border-color: var(--key);
}
@container panel (max-width:32rem) {
  .quality-signal {
    grid-template-columns: minmax(0, 1fr);
  }
  .review-location,
  .review-pages {
    max-width: none;
    text-align: left;
  }
  .review-targets {
    gap: 0.24rem;
  }
  .review-jump {
    min-height: 2.18rem;
    min-width: 2.18rem;
  }
}
.quality-report .review-flag {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  color: var(--ink);
  font-size: var(--label);
  font-weight: 550;
}
.quality-report .review-flag svg {
  margin-top: 0.18em;
  color: var(--attention);
}
.quality-report .review-flag .note-icon {
  color: var(--dim);
}
.job-review {
  display: grid;
  gap: 0.43rem;
  color: var(--dim);
  font-size: var(--small);
}
.review-counts {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem 1.4rem;
  margin: 0.7rem 0 0.3rem;
  font-size: var(--small);
  color: var(--dim);
}
.review-counts dd {
  margin: 0.1rem 0 0;
  font-size: var(--label);
  color: var(--ink);
  font-weight: 550;
  font-variant-numeric: tabular-nums;
}
.quality-report .hint + .job-review,
.review-flag + .job-review {
  margin-top: 0.6rem;
}
.review-flag + .job-review {
  padding-inline-start: 1.65rem;
}
@container panel (max-width:30rem) {
  .review-flag + .job-review {
    padding-inline-start: 0;
  }
}

.quality-report {
  overflow-wrap: anywhere;
}
.review-jump[aria-current='page'] {
  color: var(--paper);
  background: var(--key);
  border-color: var(--key);
}
</style>
