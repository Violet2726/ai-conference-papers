<script setup lang="ts">
import { computed } from 'vue'
import type { Paper } from '../../../contracts/catalog.ts'
import { t } from '../ui/preferences.ts'

const props = defineProps<{ paper: Paper }>()
const credit = computed(() => props.paper.evidence.abstract)
const label = computed(() => {
  switch (credit.value?.provider) {
    case 'arxiv':
      return t('arXiv 预印本', 'arXiv preprint')
    case 'openreview':
      return 'OpenReview'
    case 'openalex':
      return 'OpenAlex'
    case 'semanticscholar':
      return 'Semantic Scholar'
    case 'publisher_pdf':
      return t('出版稿首页', 'Published PDF, page 1')
    case 'program':
      return t('会议日程', 'Conference program')
    default:
      return props.paper.venue + ' ' + props.paper.year
  }
})
</script>

<template>
  <small v-if="credit" class="attribution">
    {{ t('摘要来源', 'Source') }} ·
    <a :href="credit.locator" target="_blank" rel="noreferrer">{{ label }}</a>
    <span v-if="credit.provider === 'arxiv'">
      · {{ t('摘要可能与出版稿不同', 'Abstract may differ from the published version') }}
    </span>
  </small>
</template>
