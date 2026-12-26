<script setup lang="ts">
import { computed } from 'vue'
import type { Paper } from '../data/types.ts'
import { t } from '../ui/preferences.ts'

const props = defineProps<{ paper: Paper }>()
const credit = computed(() => props.paper.evidence.abstract)
const label = computed(() => {
  switch (credit.value.provider) {
    case 'arxiv':
      return t('arXiv 预印本', 'arXiv preprint')
    case 'openreview':
      return 'OpenReview'
    default:
      return props.paper.venue + ' ' + props.paper.year
  }
})
</script>

<template>
  <small v-if="paper.abstract" class="attribution">
    <a :href="credit.locator ?? paper.url" target="_blank" rel="noreferrer">{{ label }}</a>
    <span v-if="credit.provider === 'arxiv'">
      · {{ t('摘要可能与出版稿不同', 'Abstract may differ from the published version') }}
    </span>
    <template v-if="credit.license">
      ·
      <a
        v-if="credit.license === 'https://creativecommons.org/licenses/by/4.0/'"
        href="https://creativecommons.org/licenses/by/4.0/"
        target="_blank"
        rel="noreferrer"
      >
        CC BY 4.0
      </a>
      <a
        v-else
        href="https://creativecommons.org/publicdomain/zero/1.0/"
        target="_blank"
        rel="noreferrer"
      >
        {{ t('摘要元数据 CC0', 'Abstract metadata CC0') }}
      </a>
    </template>
    · {{ t('已整理排版', 'Formatting normalized') }}
  </small>
</template>
