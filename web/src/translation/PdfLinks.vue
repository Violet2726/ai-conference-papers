<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { BookOpen, Columns2, FileText, LoaderCircle } from '@lucide/vue'
import type { Card } from '../../../contracts/catalog.ts'
import type { Task } from '../../../contracts/translation.ts'
import { t, notify } from '../ui/preferences.ts'
import type { PdfKind as Kind } from '../../../contracts/position.ts'
import { pdfKinds } from '../../../contracts/editions.ts'
import { connection, getPDF, serviceIssue, uploads } from './client.ts'
import { openDocument, prepareReader } from './reader.ts'
import { pdfName, editionLabel, editionRange, modelLabel } from './status.ts'

const props = defineProps<{
  task: Task
  card?: Card | undefined
  disabled?: boolean
  resume?: { kind: Kind; page: number }
}>()
const emit = defineEmits<{ pending: [busy: boolean] }>()
const choices = computed(() =>
  pdfKinds(props.task, uploads.value).filter((k) => !props.resume || k === props.resume.kind),
)
const opening = ref<Kind>()
const progress = ref(0)
let request: AbortController | undefined
function reset() {
  request?.abort()
  request = undefined
  opening.value = undefined
  emit('pending', false)
}
onBeforeUnmount(reset)
watch(() => props.task.id, reset)
async function read(kind: Kind, trigger: EventTarget | null) {
  const session = connection.value
  if (opening.value || props.disabled || !session?.cloud) return
  const task = props.task
  opening.value = kind
  progress.value = 0
  const controller = (request = new AbortController())
  emit('pending', true)
  prepareReader()
  try {
    const pdf = await getPDF(task, kind, controller.signal, (n) => {
      progress.value = n
    })
    if (
      !controller.signal.aborted &&
      session === connection.value &&
      task.id === props.task.id &&
      choices.value.includes(kind)
    )
      openDocument(pdf, task, kind, undefined, props.card, trigger)
  } catch (e) {
    if (!controller.signal.aborted) notify(serviceIssue(e))
  } finally {
    if (controller === request) reset()
  }
}
</script>
<template>
  <button
    v-for="kind in choices"
    :key="kind"
    class="link pdf-link"
    :aria-label="resume ? undefined : pdfName(kind)"
    :title="
      resume && kind !== 'original' ? [editionRange(task), modelLabel(task)].join(' · ') : undefined
    "
    :disabled="!!opening || disabled"
    @click="read(kind, $event.currentTarget)"
  >
    <LoaderCircle v-if="opening === kind" class="activity-indicator" />
    <BookOpen v-else-if="kind === 'monolingual'" />
    <Columns2 v-else-if="kind === 'bilingual'" />
    <FileText v-else />
    <span v-if="resume">
      {{ pdfName(kind) }} · {{ editionLabel(task) }} ·
      {{ t('原文第 ' + resume.page + ' 页', 'Source p. ' + resume.page) }}
    </span>
    <template v-else>{{ pdfName(kind) }}</template>
  </button>
  <span v-if="opening" class="hint" role="status">
    {{
      progress === 100 ? t('校验中', 'Verifying') : progress ? progress + '%' : t('读取中', 'Loading')
    }}
  </span>
</template>
<style>
.pdf-link {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  font-size: var(--label);
  font-weight: 550;
  min-height: 2.3rem;
}
.pdf-link svg {
  width: 1.07em;
  height: 1.07em;
}
@media (pointer: coarse) {
  .pdf-link {
    min-height: 44px;
  }
}
</style>
