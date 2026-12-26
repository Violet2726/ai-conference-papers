<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { X } from '@lucide/vue'
import { t } from './preferences.ts'
const props = defineProps<{ title: string; wide?: boolean; locked?: boolean }>()
const emit = defineEmits<{ close: [] }>()
const box = ref<HTMLDialogElement>()
const origin = document.activeElement
function outside(e: MouseEvent) {
  const el = box.value
  if (!el || e.target !== el) return
  const r = el.getBoundingClientRect()
  if (e.clientX < r.left || e.clientY < r.top || e.clientX > r.right || e.clientY > r.bottom) close()
}
function close() {
  if (!props.locked) emit('close')
}
onMounted(() => {
  box.value?.showModal()
  box.value?.querySelector<HTMLElement>('[data-first]')?.focus()
})
onBeforeUnmount(() => {
  box.value?.close()
  if (origin instanceof HTMLElement && origin.isConnected) origin.focus({ preventScroll: true })
})
</script>
<template>
  <Teleport to="body">
    <dialog
      ref="box"
      class="dialog"
      :class="{ broad: wide }"
      :aria-label="title"
      @keydown.stop
      @cancel.prevent="close"
      @click="outside"
    >
      <header class="dialog-top">
        <h2>{{ title }}</h2>
        <slot name="tools" />
        <button class="icon" :disabled="locked" :aria-label="t('关闭', 'Close')" @click="close">
          <X />
        </button>
      </header>
      <slot name="navigation" />
      <div class="dialog-inner"><slot /></div>
      <footer v-if="$slots.actions" class="dialog-foot"><slot name="actions" /></footer>
    </dialog>
  </Teleport>
</template>
