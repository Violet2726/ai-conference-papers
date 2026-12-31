<script setup lang="ts">
import { useId } from 'vue'
import { FolderOpen } from '@lucide/vue'
import { fileSize } from './preferences.ts'
defineProps<{ label: string; accept: string; disabled: boolean }>()
const emit = defineEmits<{ pick: [file: File] }>()
const hint = useId()
const picked = defineModel<Pick<File, 'name' | 'size'> | undefined>()
function choose(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  // Only the caller needs the file. Allow reselecting it after a correction.
  picked.value = { name: file.name, size: file.size }
  input.value = ''
  emit('pick', file)
}
</script>

<template>
  <div class="row">
    <label class="button file-picker">
      <FolderOpen />
      {{ label }}
      <input
        type="file"
        :aria-label="label"
        :aria-describedby="hint"
        :accept="accept"
        :disabled="disabled"
        @change="choose"
      />
    </label>
    <span :id="hint" class="file-picked" aria-live="polite">
      <template v-if="picked">
        <bdi>{{ picked.name }}</bdi>
        <small>· {{ fileSize(picked.size) }}</small>
      </template>
    </span>
  </div>
</template>
