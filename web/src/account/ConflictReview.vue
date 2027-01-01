<script setup lang="ts">
import { computed } from 'vue'
import type { RecordValue } from '../../../contracts/library.ts'
import { isObject } from '../../../contracts/catalog.ts'
import { queryFrom } from '../../../contracts/query.ts'
import type { Dispute } from '../library/sync.ts'
import type { Resolution } from '../library/exchange.ts'
import { describeQuery } from '../ui/criteria.ts'
import { t } from '../ui/preferences.ts'

const props = defineProps<{ item: Dispute; latest: RecordValue | undefined; busy: boolean }>()
defineEmits<{ choose: [action: Resolution] }>()
const title = computed(() => {
  const row = props.item.value ?? props.item.remote
  if (isObject(row?.card)) return row.card.title
  return row?.title ?? t('保存的检索', 'Saved search')
})
const canCombine = computed(() => {
  const { table, value, remote } = props.item
  const a = value?.note,
    b = remote?.note
  return (
    table === 'papers' &&
    typeof a === 'string' &&
    typeof b === 'string' &&
    a &&
    b &&
    a !== b &&
    a.length + b.length + 2 <= 64000
  )
})
function describe(value: RecordValue) {
  if (!value) return t('已删除', 'Deleted')
  if (typeof value.note === 'string') return value.note || t('空笔记', 'Empty note')
  if (value.query) {
    const q = describeQuery(queryFrom(value.query))
    return [q.main, q.detail, value.pinned && t('已置顶', 'Pinned')].filter(Boolean).join('\n')
  }
  return [value.title, value.abstract].filter(Boolean).join('\n\n')
}
</script>

<template>
  <section class="review">
    <p class="hint">{{ t('同时编辑了同一条记录', 'Conflicting edits') }}</p>
    <h3 dir="auto">{{ title }}</h3>
    <p>{{ t('本机修改', 'This device') }}</p>
    <pre dir="auto">{{ describe(item.value) }}</pre>
    <p>{{ t('冲突时的云端版本', 'Cloud version at the time of the conflict') }}</p>
    <pre dir="auto">{{ describe(item.remote) }}</pre>
    <template v-if="latest !== undefined">
      <p role="alert">
        {{
          t(
            '书库随后又有修改。请先复制需要保留的内容。',
            'Your library changed again. Copy any text you need before continuing.',
          )
        }}
      </p>
      <pre dir="auto">{{ describe(latest) }}</pre>
    </template>
    <div class="row">
      <button
        v-if="canCombine"
        class="button"
        :disabled="busy || latest !== undefined"
        @click="$emit('choose', 'combine_notes')"
      >
        {{ t('把本机笔记接在云端笔记后', 'Append local note to cloud note') }}
      </button>
      <button
        class="button"
        :disabled="busy || latest !== undefined"
        @click="$emit('choose', 'use_local')"
      >
        {{ item.value ? t('使用本机版本', 'Use local') : t('确认删除记录', 'Delete record') }}
      </button>
      <button class="button" :disabled="busy" @click="$emit('choose', 'keep_current')">
        {{ t('保留当前书库内容', 'Keep current library version') }}
      </button>
    </div>
  </section>
</template>

<style scoped>
.review {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 6px;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: 12px;
  overflow-wrap: anywhere;
}
.review p {
  font-size: var(--label);
  color: var(--dim);
}
.review [role='alert'] {
  color: var(--attention);
}
pre {
  white-space: pre-wrap;
  max-height: 10rem;
  overflow: auto;
  margin: 0 0 6px;
  background: var(--paper);
  border-inline-start: 2px solid var(--line);
  padding-inline: 10px;
  font: inherit;
  user-select: text;
}
</style>
