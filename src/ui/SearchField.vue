<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Search, X, ArrowRight, ChevronDown } from '@lucide/vue'
import { t, small } from './preferences.ts'
import { searchInput, searchText } from './search.ts'

const props = defineProps<{ query: string; hero?: boolean; busy?: boolean }>()
const emit = defineEmits<{ submit: [value: string, pasted: boolean]; cancel: [] }>()
const draft = ref(searchInput(props.query))
const input = ref<HTMLInputElement>()
const composing = ref(false)
let wholePaste = ''
let picked = false
const shortcut = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘ K' : 'Ctrl K'
const labels = computed(() => ({
  '': t('综合检索', 'All fields'),
  title: t('题名', 'Title'),
  author: t('作者', 'Author'),
  abstract: t('摘要', 'Abstract'),
}))
const placeholder = computed(() => {
  switch (draft.value.field) {
    case 'title':
      return t('粘贴完整题名或连续片段', 'Full title or a phrase from it')
    case 'author':
      return t('按署名顺序输入姓名', 'Name in publication order')
    case 'abstract':
      return t('输入摘要中的连续片段', 'Phrase in the abstract')
    default:
      return small.value
        ? t('题名、作者或 DOI', 'Title or DOI')
        : t(
            '搜索英文题名、作者、摘要、DOI 或论文链接',
            'Search titles, authors, abstracts, DOI or paper URL',
          )
  }
})
watch(
  () => props.query,
  (v) => {
    wholePaste = ''
    picked = false
    draft.value = searchInput(v)
  },
)
function submit() {
  if (composing.value) return
  const q = searchText(draft.value.field, draft.value.text)
  emit('submit', q, Boolean(wholePaste && wholePaste === q))
  wholePaste = ''
}
function enter(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229 || composing.value) return
  event.preventDefault()
  submit()
}
function chooseField() {
  picked = true
  if (!document.activeElement?.matches('select:focus-visible')) input.value?.focus()
}
// Replacing a whole previous search starts a new query. Editing a word or
// deliberately picking a field keeps that scope.
function replaceSelection() {
  const el = input.value
  if (!picked && el?.value && el.selectionStart === 0 && el.selectionEnd === el.value.length)
    draft.value.field = ''
}
function clearInput() {
  picked = false
  wholePaste = ''
  draft.value = searchInput('')
  input.value?.focus()
}
function paste(e: ClipboardEvent) {
  const value = e.clipboardData?.getData('text/plain')
  const el = input.value
  // Browsers strip line breaks in search inputs, joining words copied from PDFs.
  if (!value || !el || composing.value) return
  const text = value.replace(/[\r\n\t]+/g, ' ')
  wholePaste = el.selectionStart === 0 && el.selectionEnd === el.value.length ? text.trim() : ''
  replaceSelection()
  if (text === value) return
  e.preventDefault()
  el.setRangeText(text, el.selectionStart ?? 0, el.selectionEnd ?? 0, 'end')
  draft.value.text = el.value
}
</script>
<template>
  <form class="searchbox" :class="{ hero }" role="search" @submit.prevent="submit">
    <label class="search-field" :class="{ restricted: draft.field }">
      <Search v-if="!draft.field" aria-hidden="true" />
      <span v-else>{{ labels[draft.field] }}</span>
      <ChevronDown aria-hidden="true" />
      <select
        v-model="draft.field"
        :aria-label="t('检索字段', 'Search field')"
        :title="t('检索字段', 'Search field')"
        @change="chooseField"
      >
        <option v-for="(label, key) in labels" :key="key" :value="key">{{ label }}</option>
      </select>
    </label>
    <input
      id="query"
      ref="input"
      v-model="draft.text"
      type="search"
      enterkeyhint="search"
      spellcheck="false"
      autocomplete="off"
      autocapitalize="off"
      :aria-label="t('论文检索', 'Search papers')"
      :placeholder="placeholder"
      @compositionstart="composing = true"
      @compositionend="composing = false"
      @beforeinput="replaceSelection"
      @paste="paste"
      @keydown.enter="enter"
      @keydown.esc="!$event.isComposing && $event.preventDefault()"
    />
    <button
      v-if="draft.text || draft.field"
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
