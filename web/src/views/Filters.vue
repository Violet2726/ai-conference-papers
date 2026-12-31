<script setup lang="ts">
import { computed, ref, watch, shallowRef, onUnmounted, nextTick } from 'vue'
import { PanelLeftClose, ChevronDown, RotateCcw, Table2, X } from '@lucide/vue'
import type { Query, Facet, Page } from '../../../contracts/catalog.ts'
import { facets } from '../../../contracts/catalog.ts'
import { emptyQuery, queryFrom } from '../../../contracts/query.ts'
import { route, result, apply, sheet, onlyUnread, info } from '../workspace.ts'
import { items } from '../library/library.ts'
import { count, t, papers, issue } from '../ui/preferences.ts'
import { facetLabels, filterLabel, editionCount } from '../ui/criteria.ts'
import { catalog } from '../data/client.ts'
import EditionMatrix from '../ui/EditionMatrix.vue'
import Modal from '../ui/Modal.vue'
import LocalSearch from '../ui/LocalSearch.vue'
const emit = defineEmits<{ collapse: [] }>()
const props = defineProps<{ draft?: boolean }>()
const filters = ref<HTMLElement>()
const state = ref<Query>(queryFrom(route.value.q))
const unread = ref(onlyUnread.value)
const changed = computed(() => state.value.author !== route.value.q.author)
const detail = shallowRef<Page>()
const waiting = ref(false),
  warning = ref('')
const more = ref<Facet[]>([])
const within = ref<Partial<Record<Facet, string>>>({})
const previewSize = 6
let timer: ReturnType<typeof setTimeout>,
  serial = 0
const groups = computed(() => {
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
        title: facetLabels.value[key],
        picked,
        options: options
          .filter((x) => x !== '__unknown__' || options.length !== 1 || picked.includes(x))
          .map((raw) => ({
            raw,
            label: filterLabel(key, raw, true),
            n: data[raw] ?? 0,
            active: picked.includes(raw),
          })),
      }
    })
    .filter((g) => g.options.length && (g.options.length > 1 || g.picked.length))
})
// Finding an option is local. It never edits the query or its facet counts.
const list = computed(() =>
  groups.value.map((group) => {
    const text = within.value[group.key]?.trim().toLowerCase()
    const terms = text?.split(/\s+/)
    const found = terms
      ? group.options.filter((o) => {
          const label = o.label.toLowerCase()
          return terms.every((word) => label.includes(word))
        })
      : group.options
    const showAll = more.value.includes(group.key)
    const searchable = group.options.length > 2 * previewSize || within.value[group.key]
    return {
      ...group,
      findLabel: searchable
        ? t('查找' + group.title, 'Find ' + group.title.toLowerCase() + ' options')
        : '',
      count: found.length,
      showAll,
      visible: showAll ? found : found.filter((o, i) => i < previewSize || o.active),
    }
  }),
)
function reveal(event: MouseEvent) {
  const section = (event.currentTarget as HTMLElement).closest('details')
  if (!section || section.open) return
  requestAnimationFrame(() => {
    if (section.open && section.isConnected) section.scrollIntoView({ block: 'nearest' })
  })
}
// Counts can shrink or remove groups above the checkbox being used. Keep
// the active control still while the new options replace the previous set.
watch(groups, async () => {
  const active = document.activeElement
  const pane = filters.value?.parentElement
  if (!pane || !(active instanceof HTMLInputElement) || !filters.value?.contains(active)) return
  const top = active.getBoundingClientRect().top
  await nextTick()
  if (document.activeElement === active) pane.scrollTop += active.getBoundingClientRect().top - top
})
async function toggleOptions(key: Facet, event: MouseEvent) {
  const group = (event.currentTarget as HTMLElement).closest('details')
  const open = more.value.includes(key)
  more.value = open ? more.value.filter((k) => k !== key) : [...more.value, key]
  // Keyboard activation would otherwise leave focus after hundreds of new choices.
  if (!open && !event.detail) {
    await nextTick()
    group?.querySelectorAll<HTMLInputElement>('input[type=checkbox]')[previewSize]?.focus()
  }
}
function resetOptions() {
  within.value = {}
  more.value = []
}
watch(route, (next, before) => {
  if (!props.draft) {
    if (next.q.q !== before.q.q || next.q.explore !== before.q.explore) resetOptions()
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
  // Enter submits the current values even if the optional count preview
  // is still pending. Closing the sheet cancels that preview.
  if (warning.value) return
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
  state.value = {
    ...emptyQuery(),
    q: route.value.q.q,
    explore: route.value.q.explore,
    sort: route.value.q.sort,
  }
  unread.value = false
  resetOptions()
  update()
}
const hasActive = computed(
  () =>
    facets.some((k) => state.value[k].length) ||
    state.value.editions.length ||
    state.value.author ||
    state.value.expand ||
    state.value.include_inactive ||
    state.value.with_abstract ||
    unread.value,
)
onUnmounted(() => {
  clearTimeout(timer)
  if (props.draft) catalog.cancel('preview-filters')
})
const picks = ref<string[]>()
const resolvedScope = computed(() => {
  const { venues, years, editions } = state.value
  return venues.length || years.length
    ? info
        .value!.editions.filter(
          (e) =>
            (!editions.length || editions.includes(e.key)) &&
            (!venues.length || venues.includes(e.key.split('/')[0]!)) &&
            (!years.length || years.includes(e.year)),
        )
        .map((e) => e.key)
        .sort()
    : editions.slice().sort()
})
function setScope() {
  const next = picks.value
  if (!next?.length) return
  picks.value = undefined
  if (
    next.length === resolvedScope.value.length &&
    next.every((key, i) => key === resolvedScope.value[i])
  )
    return
  state.value.editions = next
  state.value.years = []
  state.value.venues = []
  update()
}
function clearEdition() {
  state.value.editions = []
  update()
}
</script>
<template>
  <div ref="filters" class="filters" :class="{ draft }">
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
    <section class="scope-pick">
      <div class="row">
        <button class="link" @click="picks = resolvedScope">
          <Table2 />
          {{ state.editions.length ? t('调整届次', 'Edit editions') : t('选择届次', 'Select editions') }}
          <span v-if="state.editions.length">{{ count(state.editions.length) }}</span>
        </button>
        <button
          v-if="state.editions.length"
          class="icon mini scope-reset"
          :aria-label="t('移除届次限制', 'Remove edition scope')"
          @click="clearEdition"
        >
          <X />
        </button>
      </div>
      <p v-if="draft && state.editions.length">
        {{ state.editions.map((key) => filterLabel('editions', key)).join(' · ') }}
      </p>
    </section>
    <Modal v-if="picks" :title="t('选择届次', 'Select editions')" @close="picks = undefined">
      <p class="explain">
        {{
          t(
            '按收录总数选择。替换会议和年份，保留其他条件。',
            'Catalog totals. Replaces venue and year filters only.',
          )
        }}
      </p>
      <EditionMatrix v-model="picks" :abstracts="false" />
      <template #actions>
        <span class="edition-count" role="status">
          {{ t('已选 ', '') + editionCount(picks.length) }}
        </span>
        <button class="text" :disabled="!picks.length" @click="picks = []">
          {{ t('清空', 'Clear') }}
        </button>
        <button class="button primary" :disabled="!picks.length" @click="setScope">
          {{ t('确定', 'Apply') }}
        </button>
      </template>
    </Modal>
    <details
      v-for="group in list"
      :key="group.key"
      :open="group.picked.length > 0 || ['venues', 'years'].includes(group.key)"
      class="facet"
    >
      <summary @click="reveal">
        {{ group.title }}
        <span v-if="group.picked.length" class="pill">{{ group.picked.length }}</span>
        <ChevronDown />
      </summary>
      <LocalSearch v-if="group.findLabel" v-model="within[group.key]" :label="group.findLabel" />
      <p v-if="within[group.key]?.trim()" role="status" :class="group.count ? 'sr' : 'hint'">
        {{
          group.count
            ? t(
                group.count + ' 个匹配选项',
                group.count === 1 ? '1 matching option' : group.count + ' matching options',
              )
            : t('没有匹配的选项', 'No matching options')
        }}
      </p>
      <label v-for="o in group.visible" :key="o.raw" class="choice facet-option">
        <input :checked="o.active" type="checkbox" @change="pick(group.key, o.raw)" />
        <span>{{ o.label }}</span>
        <small>{{ count(o.n) }}</small>
      </label>
      <button
        v-if="group.count > previewSize"
        :aria-expanded="group.showAll"
        class="link more"
        @click="toggleOptions(group.key, $event)"
      >
        {{
          group.showAll
            ? t('收起', 'Show less')
            : t('全部 ' + group.count + ' 项', 'Show all ' + group.count)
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
        <input type="checkbox" v-model="state.with_abstract" @change="update" />
        {{ t('只看有摘要的论文', 'With abstracts only') }}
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
