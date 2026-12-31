<script setup lang="ts">
import { owner } from '../account/session.ts'
import { computed, ref, shallowRef, shallowReactive, watch } from 'vue'
import { ChevronDown, Columns2 } from '@lucide/vue'
import { getAll } from '../library/database.ts'
import { items } from '../library/library.ts'
import { type Translation } from '../../../contracts/library.ts'
import { translationRevision, showTranslation } from '../library/translations.ts'
import { reasonText } from '../translation/status.ts'
import { t, papers, count, fmtDate } from '../ui/preferences.ts'
import { excerpt } from '../ui/snippet.ts'
import { inList, localMarks } from '../ui/search.ts'
import LocalSearch from '../ui/LocalSearch.vue'
import PaperText from '../ui/PaperText.vue'
import {
  libraryOrder,
  libraryTerm as term,
  localFilter,
  openPaper,
  readerId,
  split,
} from '../workspace.ts'

const archive = shallowRef<Translation[]>()
const error = ref(false)
const retry = ref(0)
const choices = shallowReactive(new Map<string, string>())
watch(showTranslation, (id) => {
  if (id) choices.delete(id)
})
const expanded = ref('')
const limit = ref(30)
watch(
  [translationRevision, retry],
  async (_, __, cleanup) => {
    let stale = false
    cleanup(() => {
      stale = true
    })
    error.value = false
    try {
      const data = await getAll<Translation>('translations')
      if (!stale) archive.value = data.sort((a, b) => b.created - a.created)
    } catch {
      if (!stale) error.value = true
    }
  },
  { immediate: true },
)

// Stored text stays readable with no service or catalog. Only the selected
// paper and version keys leave the list when the reader verifies the original.
const matches = computed(() => {
  const filter = localFilter.value
  const byPaper = new Map<string, Translation[]>()
  for (const entry of archive.value ?? []) {
    const id = entry.paperId
    const paper = filter && items.get(id)?.card
    if (
      filter &&
      !filter.title(entry.title) &&
      ![id, entry.model, entry.abstract].some((s) => filter.plain.test(s)) &&
      !(paper && inList(paper, filter))
    )
      continue
    const versions = byPaper.get(id)
    if (versions) versions.push(entry)
    else byPaper.set(id, [entry])
  }
  return Array.from(byPaper, ([id, versions]) => {
    const value =
      versions.find((v) => v.key === choices.get(id)) ??
      versions.find((v) => !v.retainedOnly) ??
      versions[0]!
    return { id, versions, value }
  })
})
const visible = computed(() =>
  matches.value.slice(0, limit.value).map((row) => {
    const src = row.value.abstract
    return {
      ...row,
      summary: excerpt(
        src,
        localMarks(src, localFilter.value, 'abstract'),
        true,
        expanded.value === row.id,
      ),
    }
  }),
)
watch(term, () => {
  limit.value = 30
  expanded.value = ''
})
watch(
  [matches, readerId],
  ([rows, active]) => {
    libraryOrder.value = rows.map(({ id, value }) => ({ id, translationKey: value.key }))
    const index = rows.findIndex((row) => row.id === active)
    if (index >= limit.value) limit.value = index + 30
  },
  { immediate: true },
)
</script>

<template>
  <p role="alert" v-if="error" class="notice">
    {{ t('无法读取已存译文。', 'Unable to read saved translations.') }}
    <button class="link" @click="retry++">{{ t('重试', 'Retry') }}</button>
  </p>
  <p v-else-if="!archive" role="status">{{ t('正在读取已存译文…', 'Loading saved translations…') }}</p>
  <template v-else>
    <div class="within-list" v-if="archive.length || term">
      <div class="library-summary" v-if="!split">
        <h2 v-if="!owner">{{ t('本机译文', 'Translations') }}</h2>
        <span>{{ papers(matches.length) }}</span>
      </div>
      <LocalSearch
        v-model="term"
        :label="
          owner
            ? t('在已存译文中查找', 'Search saved translations')
            : t('在本机译文中查找', 'Search saved translations')
        "
        :placeholder="t('查找题名、译文或模型', 'Search translations')"
      />
    </div>
    <div class="blank" v-if="!matches.length">
      <h2>
        {{
          term
            ? t('没有匹配的记录', 'No matches')
            : owner
              ? t('暂无已存译文', 'No saved translations')
              : t('暂无本机译文', 'No saved translations')
        }}
      </h2>
      <button class="button" v-if="term" @click="term = ''">{{ t('清除查询', 'Clear search') }}</button>
    </div>
    <div class="translation-records" v-else>
      <article
        v-for="{ id, value, versions, summary } in visible"
        :key="id"
        class="saved-translation"
        :class="{ active: id === readerId }"
      >
        <h2>
          <button
            class="stored-title"
            :data-open="id"
            :aria-expanded="expanded === id"
            @click="expanded = expanded === id ? '' : id"
          >
            <span :lang="value.retainedOnly ? 'en' : 'zh-CN'">
              <PaperText :text="value.title" :hits="localMarks(value.title, localFilter)" math />
            </span>
            <ChevronDown />
          </button>
        </h2>
        <p v-if="value.retainedOnly" class="notice">{{ t('仅保留原文', 'Original text only') }}</p>
        <p
          v-if="value.abstract"
          :lang="value.retainedOnly ? 'en' : 'zh-CN'"
          class="stored-text"
          :class="{ collapsed: expanded !== id }"
        >
          <PaperText :text="summary.text" :hits="summary.marks" math />
        </p>
        <template v-if="expanded === id">
          <p class="hint" v-for="(hint, i) in value.signals" :key="i">{{ reasonText(hint) }}</p>
        </template>
        <div class="translation-foot">
          <div class="translation-meta">
            <span v-if="versions.length === 1">{{ fmtDate(value.created) }}</span>
            <select
              v-if="versions.length > 1"
              :aria-label="t('选择译文版本', 'Choose translation version')"
              :value="value.key"
              @change="choices.set(id, ($event.target as HTMLSelectElement).value)"
            >
              <option v-for="v in versions" :key="v.key" :value="v.key">
                {{ v.model }} · {{ fmtDate(v.created) }}
              </option>
            </select>
            <span v-else>{{ value.model }}</span>
          </div>

          <span v-if="expanded === id">{{ id }}</span>
          <button class="text" @click="openPaper(id)">
            <Columns2 />
            {{
              value.retainedOnly ? t('查看论文', 'View paper') : t('原译对照', 'Compare with original')
            }}
          </button>
        </div>
      </article>
    </div>
    <button v-if="limit < matches.length" class="button show-more" @click="limit += 30">
      {{ t('显示更多', 'Show more') }} · {{ count(matches.length - limit) }}
    </button>
  </template>
</template>
