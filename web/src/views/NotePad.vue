<script setup lang="ts">
import { computed, ref, nextTick, onBeforeUnmount, onMounted } from 'vue'
import { Download, Check } from '@lucide/vue'
import type { Card, Paper } from '../../../contracts/catalog.ts'
import { mathSpans } from '../data/math.ts'
import { acceptExisting, draftOf, editDraft, flush } from '../library/notes.ts'
import { notebook, notePreview } from '../library/notebook.ts'
import { storageMode } from '../library/database.ts'
import { owner } from '../account/session.ts'
import { offline, syncFailed, syncing, pendingCount, conflicts, lastSync } from '../library/sync.ts'
import { items, durable, tagPaper } from '../library/library.ts'
import { t, download, notify } from '../ui/preferences.ts'
import PaperText from '../ui/PaperText.vue'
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
const formatted = ref<HTMLElement>()
const editing = ref(false)
// Reuse the save debounce. Do not scan long notes or send them through
// WebAssembly on every keypress. Opening a preview always uses the draft.
const content = computed(() => (editing.value ? draft.value.original : draft.value.text))
const preview = computed(() => notePreview(content.value))
const notation = computed(() => !mathSpans(preview.value).next().done)
const canPreview = computed(
  () =>
    !['conflict', 'error'].includes(draft.value.state) &&
    (preview.value !== content.value || notation.value),
)
const reading = computed(() => !editing.value && canPreview.value)
const ask = ref(false)
const tag = ref('')
function addTag() {
  if (!tag.value.trim()) return
  const value = tag.value.trim()
  tag.value = ''
  if (!saved.value?.tags?.includes(value)) void tagPaper(props.card, props.snapshot, value)
}
const state = computed(
  () =>
    ({
      clean:
        storageMode.value === 'closed'
          ? t('存储已断开', 'Storage disconnected')
          : durable.value
            ? owner
              ? conflicts.value.some((entry) => entry.key === id)
                ? t('请在账号中处理冲突', 'Review conflict in account')
                : syncFailed.value
                  ? t('已存本机，同步失败', 'Saved locally, sync failed')
                  : offline.value
                    ? t('已存本机，等待同步', 'Saved locally, sync pending')
                    : syncing.value
                      ? t('同步中…', 'Syncing…')
                      : pendingCount.value
                        ? t('已存本机，等待同步', 'Saved locally, sync pending')
                        : lastSync.value
                          ? t('已同步', 'Synced')
                          : t('账号书库', 'Account library')
              : draft.value.text
                ? t('已保存在本机', 'Saved on device')
                : t('仅在本机保存', 'On this device')
            : t('仅保存在当前页', 'This tab only'),
      draft: t('尚未保存', 'Unsaved'),
      busy: t('正在保存…', 'Saving…'),
      conflict: t('笔记有新版本', 'Note updated elsewhere'),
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
function input(event: Event) {
  if (reading.value) return
  editing.value = true
  update((event.target as HTMLTextAreaElement).value)
}
function bring(text?: string, read = false) {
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
  editing.value = !read
  void nextTick(() => {
    if (!field.isConnected) return
    if (!reading.value) field.focus({ preventScroll: true })
    const surface = formatted.value ?? field
    surface.scrollIntoView({ block: reading.value ? 'nearest' : 'center' })
    if (text) {
      if (!reading.value) field.setSelectionRange(field.value.length, field.value.length)
      surface.scrollTop = surface.scrollHeight
    }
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
    <div class="section-heading" :class="{ 'note-controls': canPreview }">
      <h2 v-if="!inline">
        <label for="paper-notes" @click="reading && bring()">{{ t('我的笔记', 'My notes') }}</label>
      </h2>
      <small aria-live="polite">
        {{ inline && durable && draft.state === 'clean' && !draft.text ? '' : state }}
      </small>
      <button
        v-if="canPreview"
        class="text"
        :aria-controls="inline ? undefined : 'paper-notes'"
        @click="bring(undefined, !reading)"
      >
        {{ reading ? t('编辑笔记', 'Edit note') : t('预览', 'Preview') }}
      </button>
    </div>
    <div v-if="!inline" class="paper-tags">
      <button
        v-for="name in saved?.tags"
        :key="name"
        class="text on"
        :aria-label="t('移除标签 ', 'Remove tag ') + name"
        @click="tagPaper(card, snapshot, name)"
      >
        {{ name }} ×
      </button>
      <form @submit.prevent="addTag">
        <input
          type="text"
          v-model="tag"
          maxlength="64"
          :aria-label="t('个人标签', 'Personal tag')"
          :placeholder="t('添加标签…', 'Add a tag…')"
        />
        <button type="submit" class="text" v-if="tag.trim()">{{ t('添加', 'Add') }}</button>
      </form>
    </div>
    <div
      v-if="reading && notation"
      ref="formatted"
      class="note-reading"
      tabindex="0"
      role="region"
      :aria-label="t('笔记 · ', 'Notes · ') + card.title"
      dir="auto"
    >
      <PaperText :text="preview" math="formulas" />
    </div>
    <textarea
      v-show="!reading || !notation"
      ref="editor"
      :id="inline ? undefined : 'paper-notes'"
      :aria-label="inline ? t('笔记 · ', 'Notes · ') + card.title : undefined"
      dir="auto"
      :rows="inline ? 3 : 4"
      :readonly="reading"
      :value="reading ? preview : draft.text"
      :placeholder="
        inline
          ? t('添加笔记…', 'Add a note…')
          : t('记录判断、疑问或值得回看的原句…', 'Record a finding, question or passage…')
      "
      maxlength="64000"
      @input="input"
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

<style scoped>
.paper-tags,
.paper-tags form {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.paper-tags {
  margin: 0 0 12px;
}
.paper-tags input {
  max-width: 10rem;
  padding: 4px 8px;
  background: var(--bg);
  font-size: var(--label);
}
.paper-tags button {
  font-size: var(--small);
  min-height: 32px;
  word-break: break-word;
}
</style>
