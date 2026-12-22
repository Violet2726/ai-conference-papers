<script setup lang="ts">
import { computed, onMounted, ref, watch, nextTick } from 'vue'
import type { Match } from '../data/types.ts'
import { fragments } from './snippet.ts'
const props = defineProps<{ text: string; hits?: Match[]; math?: boolean }>()
const host = ref<HTMLElement>()
// KaTeX replaces text nodes. On any change to the marked text, give Vue a clean subtree.
const renderKey = computed(() => JSON.stringify([props.text, props.math, props.hits]))
const chunks = computed(() => fragments(props.text, props.hits))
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
