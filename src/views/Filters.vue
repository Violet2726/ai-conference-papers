<script setup lang="ts">
import { computed, ref, watch, shallowRef, onUnmounted } from 'vue'
import { PanelLeftClose, ChevronDown, RotateCcw } from '@lucide/vue'
import type { Query, Facet, Page } from '../data/types.ts'
import { facets } from '../data/types.ts'
import { emptyQuery, queryFrom } from '../data/query.ts'
import { route, result, apply, sheet, info, onlyUnread } from '../workspace.ts'
import { items } from '../library/library.ts'
import { count, t, papers, issue } from '../ui/preferences.ts'
import { catalog } from '../data/client.ts'
const emit = defineEmits<{ collapse: [] }>()
const props = defineProps<{ draft?: boolean }>()
const state = ref<Query>(queryFrom(route.value.q))
const unread = ref(onlyUnread.value)
const changed = computed(() => state.value.author !== route.value.q.author)
const detail = shallowRef<Page>()
const waiting = ref(false),
  warning = ref('')
const more = ref<Facet[]>([])
let timer: ReturnType<typeof setTimeout>,
  serial = 0
const labels = computed(() => ({
  venues: t('会议', 'Venue'),
  years: t('年份', 'Year'),
  tracks: t('论文类别', 'Track'),
  topics: t('研究方向', 'Topic'),
  presentations: t('报告形式', 'Presentation'),
}))
const keyNames = computed(() =>
  Object.fromEntries(info.value!.editions.map((e) => [e.key.split('/')[0], e.venue])),
)
const list = computed(() => {
  const total = detail.value ?? result.value
  return facets
    .map((key) => {
      const picked = state.value[key].map(String)
      const data = total?.facets[key] || {}
      const options = [...new Set(Object.keys(data).concat(picked))].sort((a, b) =>
        key === 'years' ? Number(b) - Number(a) : (data[b] ?? 0) - (data[a] ?? 0) || a.localeCompare(b),
      )
      return {
        key,
        title: labels.value[key],
        picked,
        options: options
          .filter((x) => x !== '__unknown__' || options.length !== 1 || picked.includes(x))
          .map((raw) => ({
            raw,
            label:
              raw === '__unknown__'
                ? t('未标注', 'Not specified')
                : key === 'venues'
                  ? (keyNames.value[raw] ?? raw)
                  : raw,
            n: data[raw] ?? 0,
            active: picked.includes(raw),
          })),
      }
    })
    .filter((g) => g.options.length && (g.options.length > 1 || g.picked.length))
})
watch(route, () => {
  if (!props.draft) {
    state.value = queryFrom(route.value.q)
    unread.value = onlyUnread.value
  }
})
function schedule() {
  clearTimeout(timer)
  const id = ++serial
  waiting.value = true
  warning.value = ''
  timer = setTimeout(async () => {
    try {
      const omit = unread.value ? [...items.values()].filter((r) => r.read).map((r) => r.card.id) : []
      const p = await catalog.call(
        'page',
        { q: queryFrom(state.value), offset: 0, limit: 1, omit },
        { channel: 'preview-filters' },
      )
      if (id === serial) detail.value = p
    } catch (e) {
      if (id === serial) warning.value = issue(e)
    } finally {
      if (id === serial) waiting.value = false
    }
  }, 125)
}
function commit() {
  if (waiting.value || warning.value) return
  if (props.draft) sheet.value = ''
  apply({ ...state.value }, unread.value)
}
function update() {
  if (props.draft) schedule()
  else commit()
}
function pick(f: Facet, x: string) {
  const list = new Set(state.value[f].map(String))
  if (list.has(x)) list.delete(x)
  else list.add(x)
  if (f === 'years') state.value.years = [...list].map(Number)
  else state.value[f] = [...list]
  update()
}
function reset() {
  state.value = { ...emptyQuery(), q: route.value.q.q, sort: route.value.q.sort }
  unread.value = false
  more.value = []
  update()
}
const hasActive = computed(
  () =>
    facets.some((k) => state.value[k].length) ||
    state.value.editions.length ||
    state.value.author ||
    state.value.expand ||
    state.value.include_inactive ||
    unread.value,
)
onUnmounted(() => {
  clearTimeout(timer)
  if (props.draft) catalog.cancel('preview-filters')
})
function clearEdition() {
  state.value.editions = []
  update()
}
</script>
<template>
  <div class="filters" :class="{ draft }">
    <div v-if="!draft" class="filter-heading">
      <h2>{{ t('筛选', 'Filters') }}</h2>
      <div class="row">
        <button v-if="hasActive" class="link" @click="reset">
          <RotateCcw />
          {{ t('重置', 'Reset') }}
        </button>
        <button
          class="icon mini"
          :title="t('收起筛选', 'Hide filters')"
          :aria-label="t('收起筛选', 'Hide filters')"
          @click="emit('collapse')"
        >
          <PanelLeftClose />
        </button>
      </div>
    </div>
    <section v-if="state.editions.length" class="facet">
      <h3>{{ t('已限定届次', 'Editions') }}</h3>
      <div class="row">
        {{ state.editions.map((s) => s.replace('/', ' ').toUpperCase()).join(', ') }}
      </div>
      <button class="link" @click="clearEdition">
        {{ t('移除届次限制', 'Remove edition scope') }}
      </button>
    </section>
    <details
      v-for="group in list"
      :key="group.key"
      :open="group.picked.length > 0 || ['venues', 'years'].includes(group.key)"
      class="facet"
    >
      <summary>
        {{ group.title }}
        <span v-if="group.picked.length" class="pill">{{ group.picked.length }}</span>
        <ChevronDown />
      </summary>
      <template v-for="(o, k) in group.options" :key="o.raw">
        <label v-if="k < 6 || o.active || more.includes(group.key)" class="choice">
          <input :checked="o.active" type="checkbox" @change="pick(group.key, o.raw)" />
          <span>{{ o.label }}</span>
          <small>{{ count(o.n) }}</small>
        </label>
      </template>
      <button
        v-if="group.options.length > 6"
        class="link more"
        @click="
          more = more.includes(group.key) ? more.filter((k) => k !== group.key) : [...more, group.key]
        "
      >
        {{
          more.includes(group.key)
            ? t('收起', 'Show less')
            : t('全部 ' + group.options.length + ' 项', 'Show all ' + group.options.length)
        }}
      </button>
    </details>
    <div class="facet">
      <label class="stack">
        {{ t('作者', 'Author') }}
        <input
          type="search"
          maxlength="160"
          v-model="state.author"
          :placeholder="t('输入同一位作者的姓名', 'Author name')"
          @input="draft && schedule()"
          @keydown.enter="!$event.isComposing && commit()"
        />
      </label>
      <button v-if="!draft && changed" class="link" @click="commit">
        {{ t('按作者筛选', 'Filter by author') }}
      </button>
      <label class="choice">
        <input type="checkbox" v-model="unread" @change="update" />
        {{ t('只看未读', 'Unread only') }}
      </label>
      <label class="choice">
        <input type="checkbox" v-model="state.expand" @change="update" />
        {{ t('扩展英文缩写', 'Expand acronyms') }}
      </label>
      <label class="choice">
        <input type="checkbox" v-model="state.include_inactive" @change="update" />
        {{ t('包括撤回和撤稿记录', 'Include withdrawn and retracted') }}
      </label>
    </div>
    <p class="hint">
      {{
        t(
          '同组内匹配任一项。数量按其余条件统计。未读筛选只在本机生效。',
          'Within a group, match any value. Counts reflect the other public conditions. Read state stays local.',
        )
      }}
    </p>
    <div v-if="draft" class="apply-filter">
      <p v-if="warning" class="error">{{ warning }}</p>
      <button class="text" @click="reset">{{ t('重置', 'Reset') }}</button>
      <button class="button primary" :disabled="!!warning || waiting" @click="commit">
        {{
          waiting
            ? t('计算中…', 'Updating…')
            : t('查看 ', 'Show ') + papers(detail?.total ?? result?.total ?? 0)
        }}
      </button>
    </div>
  </div>
</template>
