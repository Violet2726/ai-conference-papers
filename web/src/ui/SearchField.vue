<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  Search,
  LoaderCircle,
  Compass,
  X,
  ArrowRight,
  ChevronDown,
  UserRound,
  Type,
  TextAlignStart,
} from '@lucide/vue'
import { t, small } from './preferences.ts'
import { searchText } from './search.ts'
import { queryDraft as draft, resetInput } from '../workspace.ts'

const props = defineProps<{ hero?: boolean; busy?: boolean }>()
const emit = defineEmits<{ submit: [value: string, pasted: boolean]; cancel: [] }>()
const input = ref<HTMLInputElement>()
const composing = ref(false)
const shortcut = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘ K' : 'Ctrl K'
const fieldIcons = { title: Type, author: UserRound, abstract: TextAlignStart, explore: Compass }
const labels = computed(() => ({
  '': t('综合检索', 'All fields'),
  explore: t('主题探索', 'Explore'),
  title: t('题名', 'Title'),
  author: t('作者', 'Author'),
  abstract: t('摘要', 'Abstract'),
}))
const placeholder = computed(() => {
  switch (draft.value.field) {
    case 'explore':
      return small.value
        ? t('英文问题或关键词', 'Research topic')
        : t(
            '输入英文研究问题或关键词，允许部分匹配',
            'Enter a research question or keywords for partial matches',
          )
    case 'title':
      return small.value
        ? t('题名片段', 'Title phrase')
        : t('粘贴完整题名或连续片段', 'Full title or a phrase from it')
    case 'author':
      return small.value
        ? t('作者姓名', 'Author name')
        : t('同一作者的姓名，顺序不限', 'Author name in either order')
    case 'abstract':
      return small.value
        ? t('摘要片段', 'Abstract text')
        : t('输入摘要中的连续片段', 'Phrase in the abstract')
    default:
      return small.value
        ? t('题名、作者或 DOI', 'Title or DOI')
        : t(
            '搜索英文题名、作者、摘要、DOI 或论文链接',
            'Search titles, authors, abstracts, DOI or paper URL',
          )
  }
})
function submit() {
  if (composing.value) return
  const q = searchText(draft.value.field, draft.value.text, draft.value.source)
  emit('submit', q, Boolean(draft.value.wholePaste && draft.value.wholePaste === q))
  draft.value.wholePaste = ''
}
function enter(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229 || composing.value) return
  event.preventDefault()
  submit()
}
function cancel() {
  emit('cancel')
  input.value?.focus()
}
function escape(event: KeyboardEvent) {
  if (event.isComposing || composing.value) return
  event.preventDefault()
  if (props.busy) cancel()
}
function chooseField() {
  draft.value.wholePaste = ''
  draft.value.picked = true
  if (!document.activeElement?.matches('select:focus-visible')) input.value?.focus()
}
// Replacing a whole previous search starts a new query. Editing a word or
// deliberately picking a field keeps that scope.
function replaceSelection() {
  const el = input.value
  if (
    draft.value.field !== 'explore' &&
    !draft.value.picked &&
    el?.value &&
    el.selectionStart === 0 &&
    el.selectionEnd === el.value.length
  )
    draft.value.field = ''
}
function clearInput() {
  if (draft.value.picked) {
    draft.value.text = ''
    draft.value.wholePaste = ''
  } else resetInput()
  input.value?.focus()
}
function paste(e: ClipboardEvent) {
  const value = e.clipboardData?.getData('text/plain')
  const el = input.value
  // Browsers strip line breaks in search inputs, joining words copied from PDFs.
  if (!value || !el || composing.value) return
  const text = value.replace(/[\r\n\t]+/g, ' ')
  draft.value.wholePaste =
    el.selectionStart === 0 && el.selectionEnd === el.value.length ? text.trim() : ''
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
      <LoaderCircle v-if="busy" class="activity-indicator" aria-hidden="true" />
      <Search v-else-if="!draft.field" />
      <component v-else :is="fieldIcons[draft.field]" class="field-icon" />
      <span v-if="draft.field || (hero && !small)">{{ labels[draft.field] }}</span>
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
      :title="draft.text || placeholder"
      @compositionstart="composing = true"
      @compositionend="composing = false"
      @beforeinput="replaceSelection"
      @paste="paste"
      @keydown.enter="enter"
      @keydown.esc="escape"
    />
    <button
      v-if="draft.text"
      type="button"
      class="icon mini"
      :aria-label="t('清空输入', 'Clear input')"
      @click="clearInput"
    >
      <X />
    </button>
    <kbd v-else>{{ shortcut }}</kbd>
    <span class="sr" role="status">{{ busy ? t('正在检索', 'Searching') : '' }}</span>
    <button v-if="busy" type="button" class="button cancel-search" @click="cancel">
      {{ t('取消', 'Cancel') }}
    </button>
    <button v-else type="submit" class="button primary" :aria-label="t('检索', 'Search')">
      <template v-if="hero && !small">{{ t('检索', 'Search') }}</template>
      <ArrowRight v-else />
    </button>
  </form>
</template>
