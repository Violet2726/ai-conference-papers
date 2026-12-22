<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { Match } from '../data/types.ts'
import { findAuthor } from '../workspace.ts'
import { t } from '../ui/preferences.ts'
import PaperText from '../ui/PaperText.vue'

const props = defineProps<{ names: string[]; hits?: Match[]; limit: number }>()
const expanded = ref(false)
watch(
  () => props.names,
  () => {
    expanded.value = false
  },
)
// Keep the original byline order, bringing a matching name past the cutoff
// into view without expanding hundreds of coauthors.
const visible = computed(() => {
  const entries = props.names.slice(0, expanded.value ? undefined : props.limit).map((_, i) => i)
  if (!expanded.value) {
    const extra = props.hits?.find((m) => (m.author_index ?? -1) >= props.limit)?.author_index
    if (extra != null) entries.push(extra)
  }
  return entries
})
</script>
<template>
  <template v-for="(i, n) in visible" :key="i">
    <template v-if="n">{{ n === i ? ', ' : ' … ' }}</template>
    <template v-if="!hits">{{ names[i] }}</template>
    <button
      v-else
      lang="en"
      :title="t('在全库查找署名 ', 'Find this name across the catalog ') + names[i]"
      @click="findAuthor(names[i]!)"
    >
      <PaperText
        v-if="hits.some((m) => m.author_index === i)"
        :text="names[i]!"
        :hits="hits.filter((m) => m.author_index === i)"
      />
      <template v-else>{{ names[i] }}</template>
    </button>
  </template>
  <button
    v-if="expanded || visible.length < names.length"
    class="by-more link"
    :aria-expanded="expanded"
    @click="expanded = !expanded"
  >
    {{
      expanded
        ? t('收起', 'Show fewer')
        : t('等 ' + names.length + ' 人', '+' + (names.length - visible.length) + ' more')
    }}
  </button>
</template>
