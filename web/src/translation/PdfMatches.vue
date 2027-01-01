<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { ChevronLeft, ChevronRight, List } from '@lucide/vue'
import type { Hit } from './pdf-find.ts'
import { pdfPageLabel } from './status.ts'
import { t } from '../ui/preferences.ts'

const props = defineProps<{ hits: Hit[]; current: number; firstPage: number }>()
const emit = defineEmits<{ choose: [index: number] }>()
const anchor = ref<HTMLDivElement>()
const trigger = ref<HTMLButtonElement>()
const list = ref<HTMLOListElement>()
// The search starts on the visible page. Keep the focused passage even
// when earlier pages arrive and the final list switches to document order.
const focused = shallowRef<Hit>()
const size = 24
const index = computed(() => (focused.value ? props.hits.indexOf(focused.value) : -1))
const start = computed(() => Math.floor(index.value / size) * size)
const choices = computed(() => props.hits.slice(start.value, start.value + size))

function close() {
  focused.value = undefined
  trigger.value?.focus({ preventScroll: true })
}

function choose(i: number) {
  emit('choose', i)
  close()
}

function locate() {
  const row = list.value?.querySelector<HTMLButtonElement>('button[tabindex="0"]')
  row?.focus({ preventScroll: true })
  row?.scrollIntoView({ block: 'nearest' })
}

function move(i: number) {
  focused.value = props.hits[Math.max(0, Math.min(i, props.hits.length - 1))]
}
const open = () => move(props.current)
defineExpose({ open })

function key(e: KeyboardEvent) {
  if (e.altKey || e.ctrlKey || e.metaKey || e.isComposing) return
  if (e.key === 'Escape') {
    e.preventDefault()
    e.stopPropagation()
    close()
    return
  }
  const steps: Record<string, number> = {
    ArrowUp: index.value - 1,
    ArrowDown: index.value + 1,
    PageUp: index.value - size,
    PageDown: index.value + size,
    Home: 0,
    End: props.hits.length - 1,
  }
  const i = steps[e.key]
  if (i !== undefined) {
    e.stopPropagation()
    e.preventDefault()
    move(i)
  }
}

watch(
  index,
  (i) => {
    if (i >= 0) locate()
  },
  { flush: 'post' },
)
watch(
  () => !!focused.value,
  (active, _, cleanup) => {
    if (!active) return
    function outside(e: Event) {
      if (!anchor.value?.contains(e.target as Node)) focused.value = undefined
    }
    document.addEventListener('pointerdown', outside, true)
    document.addEventListener('focusin', outside)
    cleanup(() => {
      document.removeEventListener('pointerdown', outside, true)
      document.removeEventListener('focusin', outside)
    })
  },
)
</script>
<template>
  <div ref="anchor" class="pdf-matches">
    <button
      type="button"
      ref="trigger"
      class="match-picker"
      :aria-expanded="!!focused"
      :aria-label="t('匹配列表', 'List matches')"
      :title="t('匹配列表', 'List matches')"
      @click="focused ? close() : open()"
    >
      <List />
    </button>
    <section v-if="focused" :aria-label="t('匹配结果', 'Search results')" @keydown="key">
      <ol ref="list" :start="start + 1">
        <li v-for="(hit, i) of choices" :key="hit.page + ':' + hit.from">
          <button
            type="button"
            :tabindex="hit === focused ? 0 : -1"
            :aria-current="start + i === current || undefined"
            @click="choose(start + i)"
          >
            <small>{{ pdfPageLabel(hit.page, firstPage) }}</small>
            <bdi>
              <span>{{ hit.snippet.before }}</span>
              <mark>{{ hit.snippet.hit }}</mark>
              <span>{{ hit.snippet.after }}</span>
            </bdi>
          </button>
        </li>
      </ol>
      <div v-if="hits.length > size" class="match-pages">
        <button
          type="button"
          class="icon"
          :disabled="!start"
          :aria-label="t('上一组匹配', 'Previous group')"
          @click="move(start - size)"
        >
          <ChevronLeft />
        </button>
        <small>{{ start + 1 }}–{{ start + choices.length }} / {{ hits.length }}</small>
        <button
          type="button"
          class="icon"
          :disabled="start + size >= hits.length"
          :aria-label="t('下一组匹配', 'Next group')"
          @click="move(start + size)"
        >
          <ChevronRight />
        </button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.match-picker {
  background: none;
  color: var(--dim);
  border: 0;
  border-radius: 6px;
  width: 2.25rem;
  height: 2.25rem;
  padding: 0;
  display: grid;
  place-items: center;
}
.match-picker svg {
  width: 1.15rem;
  height: 1.15rem;
}
.match-picker:is(:hover, [aria-expanded='true']) {
  background: var(--tint);
  color: var(--key);
}
section {
  position: absolute;
  z-index: 3;
  top: 100%;
  inset-inline: 0.5rem;
  max-width: 41rem;
  margin-inline: auto;
  display: flex;
  flex-direction: column;
  /* 100% is the whole reader header, including wrapped status text. */
  max-height: min(32rem, 59dvh, calc(100dvh - 100% - 0.5rem));
  background: var(--paper);
  border: 1px solid var(--stroke);
  border-radius: var(--radius);
  overflow: hidden;
  box-shadow:
    var(--shadow),
    0 8px 24px #17294320;
}
ol {
  container-type: inline-size;
  margin: 0;
  padding: 0.28rem;
  list-style: none;
  overflow: auto;
  overscroll-behavior: contain;
}
li button {
  display: flex;
  text-align: start;
  width: 100%;
  gap: 0.8rem;
  border-radius: 9px;
  border: 0;
  color: var(--body);
  background: none;
  padding: 0.7rem;
  font-size: var(--label);
  font-weight: 400;
  line-height: 1.52;
  outline-offset: -2px;
  overflow-wrap: anywhere;
}
@container (width < 23rem) {
  li button {
    flex-direction: column;
    align-items: flex-start;
    gap: 0.12rem;
    padding: 0.5rem;
  }
}
li button:hover {
  background: var(--bg);
}
li button[aria-current] {
  background: var(--tint);
  color: var(--ink);
}
small {
  font-size: var(--small);
  font-variant-numeric: tabular-nums;
  color: var(--dim);
  white-space: nowrap;
}
li button[aria-current] small {
  color: var(--key);
  font-weight: 600;
}
mark {
  color: inherit;
  background-color: var(--hit);
  border-radius: 2px;
  font-weight: 600;
}
.match-pages {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: center;
  border-top: 1px solid var(--line);
  gap: 1rem;
}
</style>
