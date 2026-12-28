<script setup lang="ts">
import { computed, ref, nextTick, onBeforeUnmount, onMounted } from 'vue'
import { Download, Check } from '@lucide/vue'
import type { Card, Paper } from '../data/types.ts'
import { acceptExisting, draftOf, editDraft, flush } from '../library/notes.ts'
import { notebook } from '../library/notebook.ts'
import { storageMode } from '../library/database.ts'
import { items, durable } from '../library/library.ts'
import { t, download, notify } from '../ui/preferences.ts'
const props = defineProps<{
  card: Card
  source: Paper | undefined
  snapshot: string
  inline?: boolean
}>()
const id = props.card.id
const draft = computed(() => draftOf(id))
const saved = computed(() => items.get(id))
const editor = ref<HTMLTextAreaElement>()
const ask = ref(false)
const state = computed(
  () =>
    ({
      clean:
        storageMode.value === 'closed'
          ? t('存储已断开', 'Storage disconnected')
          : durable.value
            ? draft.value.text
              ? t('已保存在本机', 'Saved on device')
              : t('仅在本机保存', 'On this device')
            : t('仅保存在当前页', 'This tab only'),
      draft: t('尚未保存', 'Unsaved'),
      busy: t('正在保存…', 'Saving…'),
      conflict: t('另一标签页已修改', 'Changed in another tab'),
      error: t('保存失败', 'Not saved'),
    })[draft.value.state],
)
function save() {
  void flush(props.card, props.snapshot)
}
function update(value: string) {
  editDraft(props.card, props.snapshot, value)
  ask.value = false
}
function bring(text?: string) {
  const field = editor.value
  if (!field) return false
  if (text) {
    const value = (draft.value.text ? draft.value.text + '\n\n' : '') + text + '\n'
    if (value.length > field.maxLength) {
      notify(
        t(
          '摘录会超过笔记长度上限。请缩短选段或先整理笔记。',
          'This excerpt exceeds the note limit. Shorten the selection or edit the note first.',
        ),
      )
      return false
    }
    update(value)
  }
  field.focus({ preventScroll: true })
  field.scrollIntoView({ block: 'center' })
  if (text)
    void nextTick(() => {
      if (document.activeElement !== field) return
      field.setSelectionRange(field.value.length, field.value.length)
      field.scrollTop = field.scrollHeight
    })
  return true
}
function downloadNote() {
  download(
    notebook(
      [{ card: props.card, source: props.source, snapshot: props.snapshot, note: draft.value.text }],
      t('我的论文笔记', 'My paper notes'),
    ),
    id + '.md',
  )
  if (!props.source)
    notify(
      t(
        '原文链接暂不可用，笔记中已保留题名、作者与论文 ID。',
        'Source unavailable. The note includes the title, authors and paper ID.',
      ),
    )
}
function useSaved() {
  acceptExisting(id)
  editor.value?.focus()
}
function retry() {
  // Only an explicit choice between the two visible versions authorizes
  // a replacement. A failed write must retry against its original revision.
  if (draft.value.state === 'conflict') {
    draft.value.version = saved.value?.version || 0
    draft.value.original = saved.value?.note || ''
  }
  draft.value.state = 'draft'
  save()
  editor.value?.focus()
}
defineExpose({ bring })
// When the notes move below the paper, keep an active edit in view.
const resize = new ResizeObserver(() => {
  const field = editor.value
  if (field && field === document.activeElement)
    field.scrollIntoView({ block: 'nearest', inline: 'nearest' })
})
onMounted(() => {
  window.addEventListener('pagehide', save)
  if (editor.value) resize.observe(editor.value)
})
onBeforeUnmount(() => {
  resize.disconnect()
  window.removeEventListener('pagehide', save)
  save()
})
function deleteNote() {
  update('')
  save()
}
</script>
<template>
  <section class="notes-area" :class="{ 'inline-note': inline }">
    <div class="section-heading">
      <h2 v-if="!inline">
        <label for="paper-notes">{{ t('我的笔记', 'My notes') }}</label>
      </h2>
      <small aria-live="polite">
        {{ inline && durable && draft.state === 'clean' && !draft.text ? '' : state }}
      </small>
    </div>
    <textarea
      ref="editor"
      :id="inline ? undefined : 'paper-notes'"
      :aria-label="inline ? t('笔记 · ', 'Notes · ') + card.title : undefined"
      dir="auto"
      :rows="inline ? 3 : 4"
      :value="draft.text"
      :placeholder="
        inline
          ? t('添加笔记…', 'Add a note…')
          : t('记录判断、疑问或值得回看的原句…', 'Record a finding, question or passage…')
      "
      maxlength="64000"
      @input="update(($event.target as HTMLTextAreaElement).value)"
      @blur="save"
    ></textarea>
    <div v-if="draft.state === 'conflict'" role="alert" class="conflict">
      <strong>
        {{ t('本机已有另一份笔记，请核对后选择。', 'Review the other version before choosing.') }}
      </strong>
      <blockquote dir="auto">{{ saved?.note || t('已清空', 'Cleared') }}</blockquote>
      <div class="row">
        <button class="button" @click="useSaved">
          {{ t('采用本机版本', 'Use saved version') }}
        </button>
        <button class="button" :disabled="storageMode === 'closed'" @click="retry">
          {{ t('用此草稿替换', 'Replace with draft') }}
        </button>
      </div>
    </div>
    <div class="row" v-if="!inline || draft.state === 'error' || draft.state === 'conflict'">
      <button v-if="draft.state === 'error' && storageMode !== 'closed'" class="button" @click="retry">
        {{ t('重新保存', 'Retry') }}
      </button>
      <button
        v-if="draft.text || draft.state === 'conflict'"
        class="text"
        :title="t('保存带出处的 Markdown 笔记', 'Save Markdown with source')"
        @click="downloadNote"
      >
        <Download />
        {{ t('下载笔记', 'Download note') }}
      </button>
      <button v-if="!inline && draft.text && !ask" class="text grow" @click="ask = true">
        {{ t('清空笔记', 'Clear note') }}
      </button>
      <template v-if="ask">
        <button class="text grow" @click="ask = false">{{ t('取消', 'Cancel') }}</button>
        <button class="text danger" @click="deleteNote">
          <Check />
          {{ t('确认清空', 'Confirm clearing') }}
        </button>
      </template>
    </div>
  </section>
</template>
