<script setup lang="ts">
import { ref, watch } from 'vue'
import { Search, X, ArrowRight } from '@lucide/vue'
import { t, small } from './preferences.ts'
const props = defineProps<{ query: string; hero?: boolean; busy?: boolean }>()
const emit = defineEmits<{ submit: [value: string]; cancel: [] }>()
const text = ref(props.query)
const input = ref<HTMLInputElement>()
const composing = ref(false)
const shortcut = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘ K' : 'Ctrl K'
watch(
  () => props.query,
  (v) => {
    text.value = v
  },
)
function submit() {
  if (!composing.value) emit('submit', text.value.trim())
}
function enter(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229 || composing.value) return
  event.preventDefault()
  submit()
}
function clearInput() {
  text.value = ''
  input.value?.focus()
}
</script>
<template>
  <form class="searchbox" :class="{ hero }" role="search" @submit.prevent="submit">
    <Search v-if="hero || !small || !text" aria-hidden="true" />
    <input
      id="query"
      ref="input"
      v-model="text"
      type="search"
      enterkeyhint="search"
      spellcheck="false"
      autocomplete="off"
      autocapitalize="off"
      :aria-label="t('论文检索', 'Search papers')"
      :placeholder="
        small
          ? t('题名、作者或 DOI', 'Title or author')
          : t(
              '搜索英文题名、作者、摘要、DOI 或论文链接',
              'Search titles, authors, abstracts, DOI or paper URL',
            )
      "
      @compositionstart="composing = true"
      @compositionend="composing = false"
      @keydown.enter="enter"
      @keydown.esc="!$event.isComposing && $event.preventDefault()"
    />
    <button
      v-if="text"
      type="button"
      class="icon mini"
      :aria-label="t('清空输入', 'Clear input')"
      @click="clearInput"
    >
      <X />
    </button>
    <kbd v-else>{{ shortcut }}</kbd>
    <button v-if="busy" type="button" class="button" @click="emit('cancel')">
      {{ t('取消', 'Cancel') }}
    </button>
    <button v-else type="submit" class="button primary" :aria-label="t('检索', 'Search')">
      <template v-if="hero && !small">{{ t('检索', 'Search') }}</template>
      <ArrowRight v-else />
    </button>
  </form>
</template>
