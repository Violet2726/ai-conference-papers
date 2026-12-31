<script setup lang="ts">
import { computed } from 'vue'
import { Check } from '@lucide/vue'
import { conferences } from './criteria.ts'
import { catalogYears, info, search } from '../workspace.ts'
import { count, papers, t } from './preferences.ts'
import type { Edition, Query } from '../../../contracts/catalog.ts'
const selected = defineModel<string[] | undefined>({ required: true })
const props = defineProps<{ abstracts: boolean }>()
function amount(e: Edition) {
  return props.abstracts ? e.coverage.abstract : e.records
}
const columns = computed(() =>
  catalogYears.value.map((year) => ({
    year,
    editions: info.value!.editions.filter((e) => e.year === year && amount(e)),
  })),
)
const rows = computed(() =>
  conferences.value.map((row) => ({
    ...row,
    editions: row.editions.filter(amount),
    sum: props.abstracts ? row.editions.reduce((n, e) => n + amount(e), 0) : row.total,
  })),
)
const picked = computed(() => new Set(selected.value))
function pressed(group: Edition[]) {
  if (!selected.value) return
  const hits = group.filter((e) => picked.value.has(e.key)).length
  return hits === 0 ? false : hits === group.length ? true : 'mixed'
}
function choose(group: Edition[], query: Partial<Query>) {
  if (!group.length) return
  if (!selected.value) {
    void search({ ...query, with_abstract: props.abstracts })
    return
  }
  const next = new Set(selected.value)
  const remove = pressed(group) === true
  for (const e of group) {
    if (remove) next.delete(e.key)
    else next.add(e.key)
  }
  selected.value = [...next].sort()
}
function label(e: Edition) {
  return (
    e.venue +
    ' ' +
    e.year +
    ' · ' +
    papers(e.records) +
    ' · ' +
    count(e.coverage.abstract) +
    t(' 篇含摘要', ' with abstracts')
  )
}

// One Tab stop for the whole table. Unlisted years stay reachable in their
// column so that moving vertically never changes the selected year.
function rememberCell(event: FocusEvent) {
  const next = event.target as HTMLElement
  const grid = event.currentTarget as HTMLElement
  const old = grid.querySelector<HTMLElement>('[tabindex="0"]')
  if (old && old !== next) old.tabIndex = -1
  next.tabIndex = 0
}
function navigate(event: KeyboardEvent) {
  if (event.altKey || event.shiftKey || event.isComposing) return
  const cell = (event.target as HTMLElement).closest('td,th') as HTMLTableCellElement | null
  if (!cell) return
  const grid = event.currentTarget as HTMLTableElement
  const row = cell.parentElement as HTMLTableRowElement
  let x = cell.cellIndex,
    y = row.rowIndex
  switch (event.key) {
    case 'ArrowDown':
      y++
      break
    case 'ArrowUp':
      y--
      break
    case 'ArrowRight':
      x++
      break
    case 'ArrowLeft':
      x--
      break
    case 'Home':
    case 'End': {
      const start = event.key === 'Home'
      if (event.ctrlKey || event.metaKey) y = start ? 0 : grid.rows.length - 1
      const targets = [...grid.rows[y]!.cells].filter(
        (c) => c.offsetWidth && (c.hasAttribute('tabindex') || c.querySelector('button')),
      )
      x = (start ? targets[0] : targets.at(-1))?.cellIndex ?? x
      break
    }
    default:
      return
  }
  event.preventDefault()
  if (event.key === 'Home' && y === 0) grid.scrollIntoView({ block: 'start' })
  const dest = grid.rows[y]?.cells[x]
  if (dest?.offsetWidth) (dest.querySelector('button') ?? dest).focus()
}
</script>
<template>
  <div class="matrix-box">
    <table
      class="matrix"
      role="grid"
      :class="{ choosing: selected }"
      @focusin="rememberCell"
      @keydown="navigate"
      :style="{ '--years': columns.length }"
    >
      <caption class="sr">
        {{
          abstracts
            ? t('各届含摘要的论文数', 'Papers with abstracts by conference and year')
            : t('各届会议论文数', 'Papers by conference and year')
        }}
      </caption>
      <thead>
        <tr>
          <th scope="col">{{ t('会议', 'Venue') }}</th>
          <th v-for="(col, index) in columns" :key="col.year" scope="col">
            <button
              :tabindex="index === 0 ? 0 : -1"
              :aria-pressed="pressed(col.editions)"
              :aria-disabled="!col.editions.length"
              @click="choose(col.editions, { years: [col.year] })"
            >
              {{ col.year }}
            </button>
          </th>
          <th class="total-cell" scope="col">{{ t('合计', 'Total') }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="row.slug">
          <th scope="row">
            <button
              tabindex="-1"
              :title="row.name"
              :aria-pressed="pressed(row.editions)"
              :aria-disabled="!row.sum"
              @click="choose(row.editions, { venues: [row.slug] })"
            >
              {{ row.venue }}
            </button>
          </th>
          <td v-for="(e, i) in row.years" :key="i" :tabindex="!e || !amount(e) ? -1 : undefined">
            <button
              tabindex="-1"
              v-if="e && amount(e)"
              class="year-item"
              :title="label(e)"
              :aria-label="e.venue + ' ' + e.year + ' ' + papers(amount(e))"
              :data-edition="e.key"
              :aria-pressed="selected ? picked.has(e.key) : undefined"
              @click="choose([e], { editions: [e.key] })"
            >
              <Check v-if="selected && picked.has(e.key)" />
              {{ count(amount(e)) }}
            </button>
            <span v-else-if="e" class="not-held" :title="label(e)">0</span>
            <span
              v-else
              class="not-held"
              :title="t('该年未收录此会议', 'Edition not listed')"
              :aria-label="t('未收录', 'Not in catalog')"
            >
              —
            </span>
          </td>
          <td class="total-cell" :tabindex="!row.sum ? -1 : undefined">
            <button
              tabindex="-1"
              v-if="row.sum"
              :aria-label="row.venue + ' ' + t('合计 ', 'total ') + count(row.sum)"
              :aria-pressed="pressed(row.editions)"
              @click="choose(row.editions, { venues: [row.slug] })"
            >
              {{ count(row.sum) }}
            </button>
            <span v-else>0</span>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
