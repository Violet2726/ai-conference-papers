<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { Match } from '../../../contracts/catalog.ts'
import { fragments, richText, texSelection } from './snippet.ts'
import { typeset } from './typeset.ts'
import { topicLabel, t } from './preferences.ts'
const props = defineProps<{
  text: string
  hits?: Match[]
  math?: boolean | 'formulas'
  topic?: boolean
  links?: boolean
}>()
const host = ref<HTMLElement>()
// KaTeX replaces text nodes. On any change to the marked text, give Vue a clean subtree.
const renderKey = computed(() => JSON.stringify([props.text, props.math, props.hits, props.links]))
const chunks = computed(() => {
  // Personal notes keep the author's prose literal, including markup,
  // punctuation and untrusted link commands.
  if (
    props.math === true &&
    (/[\\*]/.test(props.text) || (props.links && /https:\/\//i.test(props.text)))
  )
    return richText(props.text, props.hits, props.links)
  const parts = fragments(props.text, props.hits)
  // Resolve catalog offsets before displaying taxonomy separators.
  return props.topic ? parts.map((p) => ({ ...p, text: topicLabel(p.text) })) : parts
})
watch(
  host,
  (el, _, onCleanup) => {
    if (el && props.math) {
      const dispose = typeset(el)
      // Selecting a whole paragraph can put both the range and the copy
      // event on the paragraph, outside this component's inline root.
      const container = el.parentElement ?? el
      container.addEventListener('copy', copyMath)
      onCleanup(() => {
        container.removeEventListener('copy', copyMath)
        dispose?.()
      })
    }
  },
  { flush: 'post' },
)
function copyMath(event: ClipboardEvent) {
  const el = host.value
  if (event.defaultPrevented || !event.clipboardData || !el) return
  const scope = el.parentElement?.childNodes.length === 1 ? el.parentElement : el
  const s = window.getSelection()
  if (!s || !scope.contains(s.anchorNode) || !scope.contains(s.focusNode)) return
  const text = texSelection(s)
  if (text) {
    event.clipboardData.setData('text/plain', text)
    event.preventDefault()
  }
}
</script>
<template>
  <span
    ref="host"
    :key="renderKey"
    class="rich"
    :class="{ 'full-match': hits?.length && chunks.length === 1 }"
    dir="auto"
  >
    <template v-for="(chunk, i) in chunks" :key="i">
      <component
        v-if="'parts' in chunk"
        :is="chunk.href ? 'a' : 'span'"
        v-bind="chunk.href ? { href: chunk.href, target: '_blank', rel: 'noopener noreferrer' } : {}"
        :class="{ 'tex-prose': chunk.source }"
        :title="chunk.source"
        :data-length="chunk.length"
      >
        <template v-for="(part, k) in chunk.parts" :key="k">
          <mark
            v-if="part.mark"
            :data-style="'style' in part ? part.style : undefined"
            :class="{ expanded: part.expanded }"
            :title="part.expanded ? t('扩展匹配', 'Expanded match') : undefined"
          >
            {{ part.text }}
          </mark>
          <span v-else-if="'style' in part" :data-style="part.style">{{ part.text }}</span>
          <template v-else>{{ part.text }}</template>
        </template>
        <template v-if="chunk.caption">{{ chunk.caption }}</template>
      </component>
      <mark
        v-else-if="chunk.mark"
        :class="{ expanded: chunk.expanded }"
        :title="chunk.expanded ? t('扩展匹配', 'Expanded match') : undefined"
      >
        {{ chunk.text }}
      </mark>
      <template v-else>{{ chunk.text }}</template>
    </template>
  </span>
</template>
