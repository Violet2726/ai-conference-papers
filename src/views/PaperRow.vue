<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import {
  Bookmark,
  BookmarkCheck,
  ArrowUpRight,
  ChevronDown,
  Check,
  NotebookPen,
  Ellipsis,
} from '@lucide/vue'
import type { Hit, Detail, Query } from '../data/types.ts'
import { catalog } from '../data/client.ts'
import { searchPath } from '../data/exchange.ts'
import { emptyQuery } from '../data/query.ts'
import {
  openPaper,
  readerId,
  split,
  info,
  sheet,
  selected,
  route,
  localFilter,
  search,
} from '../workspace.ts'
import { toggleSave, items, comparing, toggleCompare } from '../library/library.ts'
import { density, issue, notify, t, small, shortcuts } from '../ui/preferences.ts'
import { excerpt } from '../ui/snippet.ts'
import AuthorNames from './AuthorNames.vue'
import PaperText from '../ui/PaperText.vue'
const props = defineProps<{
  hit: Hit
  q?: Query | undefined
  annotation?: string
  unavailable?: boolean
}>()
const card = computed(() => props.hit.card)
const active = computed(() => readerId.value === card.value.id)
const entry = computed(() => items.get(card.value.id))
const checked = computed(() => comparing.value.includes(card.value.id))
const expanded = ref(false)
const venue = computed(() => card.value.venue + ' ' + card.value.year)
const noteMatch = computed(
  () => route.value.view === 'library' && localFilter.value?.test(entry.value?.note || ''),
)
const el = ref<HTMLElement>()
const data = shallowRef<Detail>()
const error = ref(''),
  visible = ref(false)
const rich = computed(
  () =>
    !split.value &&
    ((!props.annotation && !noteMatch.value && density.value !== 'compact') || expanded.value),
)
const passage = computed(() => {
  const text = props.annotation || ''
  const match = localFilter.value?.exec(text)
  const preview = (s: string) => {
    const units = Array.from(s.slice(0, 512))
    return units.length > 240 ? units.slice(0, 240).join('') + '…' : s
  }
  if (!match) return { before: preview(text), hit: '', after: '' }
  const at = match.index
  const lead = Array.from(text.slice(0, at))
  let before = lead.slice(-16).join('')
  if (lead.length > 16) {
    if (/\S/u.test(lead.at(-17)!)) before = before.replace(/^\S+\s+(?=\S)/u, '')
    before = '… ' + before.trimStart()
  }
  return {
    before,
    hit: match[0],
    after: preview(text.slice(at + match[0].length)),
  }
})
async function editNote() {
  const id = card.value.id
  await openPaper(id)
  if (readerId.value !== id) return
  const note = document.querySelector<HTMLTextAreaElement>('#paper-notes')
  if (!note) return
  note.focus({ preventScroll: true })
  const match = localFilter.value?.exec(note.value)
  if (match) {
    note.setSelectionRange(match.index, match.index + match[0].length)
    if (note.scrollHeight > note.clientHeight) {
      // Some engines select the right text but leave it out of view. Measure
      // the wrapped prefix without changing the value or undo history.
      const prefix = note.cloneNode(false) as HTMLTextAreaElement
      prefix.removeAttribute('id')
      prefix.style.cssText =
        'position:absolute;visibility:hidden;height:0;min-height:0;width:' + note.offsetWidth + 'px'
      prefix.value = note.value.slice(0, match.index)
      note.after(prefix)
      note.scrollTop = prefix.scrollHeight - note.clientHeight * 0.6
      prefix.remove()
    }
  }
  note.scrollIntoView({ block: 'center' })
}
const url = computed(() =>
  searchPath(
    info.value!.snapshot,
    props.q ?? { ...emptyQuery(), q: card.value.id },
    props.unavailable ? undefined : card.value.id,
  ).slice(1),
)
const showVenue = computed(
  () =>
    route.value.view !== 'search' ||
    !props.q ||
    !(props.q.editions.length === 1 || (props.q.venues.length === 1 && props.q.years.length === 1)),
)
const showTrack = computed(
  () => card.value.track && card.value.track !== 'Main' && !split.value && props.q?.tracks.length !== 1,
)
const context = computed(() => {
  const text = data.value?.paper.abstract
  if (!text) return
  return excerpt(text, localFilter.value ? [] : data.value!.abstractHits, small.value, expanded.value)
})
const topicMatch = computed(() =>
  props.hit.topicHits.some(
    (hit) =>
      !props.hit.titleHits.some((m) => m.term === hit.term) || /(?:^|\s)topic:/u.test(props.q?.q || ''),
  ),
)
let observer: IntersectionObserver | undefined, controller: AbortController | undefined
let task: Promise<void> | undefined
function load() {
  if (task || data.value || props.unavailable) return task
  const job = new AbortController(),
    id = card.value.id
  controller = job
  error.value = ''
  task = catalog
    .call('detail', { id, ...(props.q ? { q: props.q } : {}) }, { signal: job.signal })
    .then((reply) => {
      if (!job.signal.aborted && reply.paper.id === id) data.value = reply
    })
    .catch((e) => {
      if (!job.signal.aborted) error.value = issue(e)
    })
    .finally(() => {
      if (controller === job) task = undefined
    })
  return task
}
onMounted(() => {
  observer = new IntersectionObserver(
    (records) => {
      visible.value = Boolean(records[0]?.isIntersecting)
    },
    { rootMargin: '0px 0px 110px' },
  )
  if (el.value) observer.observe(el.value)
})
onBeforeUnmount(() => {
  controller?.abort()
  observer?.disconnect()
})
watch([visible, split], ([v, narrow]) => {
  if (v && !narrow) void load()
})
watch(
  () => [props.q, props.hit.card.id],
  ([q, id], [old, previous]) => {
    if (previous === id && JSON.stringify(q) === JSON.stringify(old)) return
    controller?.abort()
    task = undefined
    data.value = undefined
    error.value = ''
    expanded.value = false
    if (visible.value && !split.value) void load()
  },
)
async function action(which: 'cite' | 'actions') {
  await load()
  if (!el.value?.isConnected) return
  if (data.value) {
    selected.value = data.value.paper
    sheet.value = which
  } else if (error.value) notify(error.value)
}
function key(e: KeyboardEvent) {
  if (
    e.target !== el.value?.querySelector('[data-open]') ||
    e.ctrlKey ||
    e.altKey ||
    e.metaKey ||
    e.shiftKey ||
    e.isComposing
  )
    return
  const k = e.key
  if (['ArrowUp', 'ArrowDown', 'j', 'k'].includes(k)) {
    if (!k.startsWith('Arrow') && shortcuts.value === 'off') return
    const row = ['k', 'ArrowUp'].includes(k)
      ? el.value?.previousElementSibling
      : el.value?.nextElementSibling
    const target = row?.querySelector<HTMLElement>('[data-open]')
    if (target) {
      e.preventDefault()
      target.focus({ preventScroll: true })
      target.scrollIntoView({ block: 'nearest' })
    }
  } else if (k === ' ') {
    e.preventDefault()
    if (!props.unavailable) openPaper(card.value.id, true)
  } else if (k === 'x' && !props.unavailable && shortcuts.value === 'on') {
    e.preventDefault()
    toggleCompare(card.value.id)
  }
}
function follow(e: MouseEvent) {
  if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return
  e.preventDefault()
  if (e.detail && window.getSelection()?.toString()) return
  if (props.unavailable) {
    void search({ q: card.value.id })
    return
  }
  openPaper(card.value.id)
}
function save() {
  void toggleSave(
    card.value,
    props.unavailable && entry.value ? entry.value.snapshot : info.value!.snapshot,
  )
}
function toggleAbstract() {
  expanded.value = !expanded.value
  void load()
}
</script>
<template>
  <article ref="el" class="paper-row" :class="{ active, checked, read: entry?.read }" @keydown="key">
    <div class="row-text">
      <h2>
        <a
          :href="url"
          :data-open="card.id"
          :aria-current="active ? 'true' : undefined"
          lang="en"
          @click="follow"
        >
          <PaperText :text="card.title" :hits="hit.titleHits" math />
        </a>
      </h2>
      <div class="byline">
        <span v-if="entry?.read && !split" class="read-tag">{{ t('已读', 'Read') }}</span>
        <span
          v-if="entry?.note && !annotation && !unavailable && route.view !== 'review'"
          class="has-note"
        >
          <button
            :aria-label="
              (noteMatch
                ? t('定位笔记中的匹配 ', 'Find match in note for ')
                : t('编辑笔记 ', 'Edit note for ')) + card.title
            "
            @click="editNote"
          >
            <NotebookPen />
            {{ noteMatch ? t('查看笔记中的匹配', 'See match in note') : t('笔记', 'Note') }}
          </button>
        </span>
        <span v-if="showVenue" class="venue" lang="en">
          <mark v-if="localFilter?.test(venue)">{{ venue }}</mark>
          <template v-else>{{ venue }}</template>
        </span>
        <span v-if="showTrack" lang="en">{{ card.track }}</span>
        <span
          v-if="
            card.presentation &&
            !split &&
            card.presentation !== 'Poster' &&
            props.q?.presentations.length !== 1
          "
          lang="en"
        >
          {{ card.presentation }}
        </span>
        <span v-if="card.status === 'withdrawn' || card.status === 'retracted'" class="error">
          {{ card.status }}
        </span>
        <span v-if="card.authors.length" class="author-names">
          <AuthorNames :names="card.authors" :hits="hit.authorHits" :limit="small || split ? 2 : 4" />
        </span>
      </div>
    </div>
    <p v-if="topicMatch && card.topic" class="matched-topic">
      {{ t('研究方向', 'Topic') }} ·
      <PaperText :text="card.topic" :hits="hit.topicHits" topic />
    </p>
    <button
      class="icon bookmark"
      :aria-label="
        (entry?.saved ? t('取消收藏', 'Remove bookmark') : t('收藏', 'Bookmark')) + ' ' + card.title
      "
      :title="entry?.saved ? t('取消收藏', 'Remove bookmark') : t('收藏', 'Bookmark')"
      :class="{ on: entry?.saved }"
      :aria-pressed="!!entry?.saved"
      @click="save"
    >
      <BookmarkCheck v-if="entry?.saved" />
      <Bookmark v-else />
    </button>
    <template v-if="!split">
      <p v-if="annotation && unavailable" class="row-note">{{ annotation }}</p>
      <button
        v-else-if="annotation"
        class="row-note"
        dir="auto"
        :title="t('编辑笔记 ', 'Edit note for ') + card.title"
        @click="editNote"
      >
        <span>{{ passage.before }}</span>
        <mark v-if="passage.hit">{{ passage.hit }}</mark>
        <span>{{ passage.after }}</span>
      </button>
      <div v-if="rich && context" class="snippet" :class="{ long: expanded }">
        <p lang="en">
          <PaperText :text="context.text" :hits="context.marks" :math="expanded" :links="expanded" />
        </p>
        <small v-if="expanded && data?.paper.evidence.abstract.license">
          <a :href="data.paper.url" target="_blank" rel="noreferrer">{{ card.venue }} {{ card.year }}</a>
          ·
          <a
            v-if="data.paper.evidence.abstract.license.includes('creativecommons.org/licenses/by/4.0')"
            href="https://creativecommons.org/licenses/by/4.0/"
            rel="noreferrer"
            target="_blank"
          >
            CC BY 4.0
          </a>
          <template v-else>{{ data.paper.evidence.abstract.license }}</template>
          · {{ t('原文排版已规范化', 'Text layout normalized') }}
        </small>
      </div>
      <div v-else-if="hit.hasAbstract && rich && !error" class="skeleton" aria-hidden="true"></div>
      <div v-if="!unavailable" class="row-actions">
        <button v-if="error" class="link error" @click="load">
          {{ t('出处读取失败，重试', 'Could not load source. Retry') }}
        </button>
        <template v-else>
          <a
            v-if="data"
            class="source-action"
            :href="data.paper.pdf_url ?? data.paper.url"
            target="_blank"
            rel="noreferrer noopener"
          >
            {{ data.paper.pdf_url ? 'PDF' : t('论文主页', small ? 'Source' : 'Paper page') }}
            <ArrowUpRight />
          </a>
          <span v-else class="source-wait"></span>
          <button
            v-if="hit.hasAbstract || data?.paper.abstract"
            :aria-expanded="expanded"
            @click="toggleAbstract"
          >
            {{
              expanded
                ? t('收起摘要', 'Collapse')
                : !rich && !localFilter && data?.abstractHits.length
                  ? t('摘要命中', 'In abstract')
                  : t('摘要', 'Abstract')
            }}
            <ChevronDown :class="{ up: expanded }" />
          </button>
          <button @click="action('cite')">{{ t('引用', 'Cite') }}</button>
          <button :aria-pressed="checked" :class="{ on: checked }" @click="toggleCompare(card.id)">
            <Check v-if="checked" />
            {{ checked ? t('已选比较', 'Selected') : t('比较', 'Compare') }}
          </button>
          <button
            :aria-label="t('更多操作 ', 'More actions for ') + card.title"
            @click="action('actions')"
          >
            <Ellipsis />
          </button>
        </template>
      </div>
      <p v-else class="hint">
        {{
          t(
            '来自其他目录版本。点题名可在当前目录核对。',
            'From another catalog version. Select the title to check the current catalog.',
          )
        }}
      </p>
    </template>
  </article>
</template>
