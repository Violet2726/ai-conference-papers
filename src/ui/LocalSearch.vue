<script setup lang="ts">
import { ref } from 'vue'
import { Search, X } from '@lucide/vue'
import { t } from './preferences.ts'

defineProps<{ label: string; placeholder?: string }>()
const term = defineModel<string | undefined>()
const input = ref<HTMLInputElement>()

function clear(event: MouseEvent | KeyboardEvent) {
  if (!term.value || ('isComposing' in event && event.isComposing)) return
  event.preventDefault()
  term.value = ''
  input.value?.focus()
}
</script>
<template>
  <div class="local-search">
    <label>
      <Search />
      <input
        ref="input"
        v-model="term"
        type="search"
        :aria-label="label"
        :placeholder="placeholder || label"
        maxlength="512"
        autocomplete="off"
        :spellcheck="false"
        @keydown.esc="clear"
      />
    </label>
    <button v-if="term" class="icon mini" :aria-label="t('清空', 'Clear')" @click="clear">
      <X />
    </button>
  </div>
</template>
