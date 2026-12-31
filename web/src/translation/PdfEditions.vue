<script setup lang="ts">
import { computed, ref } from 'vue'
import { ChevronDown } from '@lucide/vue'
import type { Card } from '../../../contracts/catalog.ts'
import type { Task } from '../../../contracts/translation.ts'
import { t, language } from '../ui/preferences.ts'
import { availablePdfs } from '../../../contracts/editions.ts'
import { cloudJobs, openedPdfs } from './client.ts'
import { copyTime, editionRange, modelLabel, pdfName } from './status.ts'
import PdfLinks from './PdfLinks.vue'

const props = defineProps<{ card: Card; recentPdf: Task; disabled?: boolean }>()
const emit = defineEmits<{ pending: [boolean] }>()
const opening = ref(false)
const pdfChoices = computed(() => availablePdfs(cloudJobs.value, props.card.id))
const selectedTime = computed(() => copyTime(props.recentPdf, pdfChoices.value))
function choosePdf(event: Event) {
  const id = (event.target as HTMLSelectElement).value
  if (pdfChoices.value.some((j) => j.id === id)) openedPdfs.set(props.card.id, id)
}
function busy(value: boolean) {
  opening.value = value
  emit('pending', value)
}
</script>
<template>
  <label v-if="pdfChoices.length > 1" class="edition-choice">
    <span class="edition-meta">
      <bdi>{{ editionRange(recentPdf) }}</bdi>
      <bdi>{{ modelLabel(recentPdf) }}</bdi>
      <time v-if="selectedTime" :datetime="recentPdf.created_at">{{ selectedTime }}</time>
    </span>
    <ChevronDown />
    <select
      :aria-label="t('选择译稿版本', 'Choose PDF version')"
      :value="recentPdf.id"
      :disabled="disabled || opening"
      @change="choosePdf"
    >
      <option v-for="choice in pdfChoices" :key="choice.id" :value="choice.id">
        {{ editionRange(choice) }} · {{ modelLabel(choice) }} ·
        {{ new Date(choice.created_at).toLocaleString(language) }} ·
        {{
          choice.available_outputs
            .filter((k) => k !== 'text')
            .map((k) => pdfName(k))
            .join(' / ')
        }}
      </option>
    </select>
  </label>
  <span v-else class="hint">{{ editionRange(recentPdf) }}</span>
  <PdfLinks :task="recentPdf" :card="card" :disabled="disabled" @pending="busy" />
</template>
