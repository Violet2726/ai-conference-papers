<script setup lang="ts">
import { computed, onMounted, ref, watch, nextTick } from 'vue'
import type { Match } from '../data/types.ts'
const props = defineProps<{ text: string; hits?: Match[]; math?: boolean }>()
const host = ref<HTMLElement>()
// KaTeX replaces text nodes. On any change to the marked text, give Vue a clean subtree.
const renderKey = computed(() => JSON.stringify([props.text, props.math, props.hits]))
const chunks = computed(() => {
  const parts: { text: string; mark: boolean; expanded?: boolean }[] = []
  const spans = [...(props.hits ?? [])].sort((a, b) => a.start - b.start || b.end - a.end)
  if (!spans.length) return [{ text: props.text, mark: false, expanded: false }]
  const chars = Array.from(props.text)
  let head = 0
  for (const h of spans) {
    if (
      h.start < head ||
      h.start < 0 ||
      h.end > chars.length ||
      chars.slice(h.start, h.end).join('') !== h.text
    )
      continue
    if (head < h.start) parts.push({ text: chars.slice(head, h.start).join(''), mark: false })
    parts.push({ text: h.text, mark: true, expanded: h.expanded })
    head = h.end
  }
  if (head < chars.length) parts.push({ text: chars.slice(head).join(''), mark: false })
  return parts
})
async function formula() {
  if (!props.math || !/\$[^\n$]+\$|\\\(|\\\[/.test(props.text)) return
  await nextTick()
  const el = host.value
  if (!el) return
  try {
    const { typeset } = await import('./typeset.ts')
    if (el === host.value && el.isConnected) typeset(el)
  } catch {
    /* Retain the original TeX if optional fonts or math code are unavailable. */
  }
}
onMounted(formula)
watch(renderKey, formula, { flush: 'post' })
</script>
<template>
  <span ref="host" :key="renderKey" class="rich" dir="auto">
    <template v-for="(chunk, i) in chunks" :key="i">
      <mark v-if="chunk.mark" :class="{ expanded: chunk.expanded }">{{ chunk.text }}</mark>
      <template v-else>{{ chunk.text }}</template>
    </template>
  </span>
</template>
