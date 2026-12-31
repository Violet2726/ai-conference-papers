<script setup lang="ts">
import { computed } from 'vue'
import { Bookmark, BookmarkCheck, Search, Trash2 } from '@lucide/vue'
import { describeQuery } from '../ui/criteria.ts'
import { searches, rememberQuery, removeQuery } from '../library/library.ts'
import type { SavedQuery } from '../../../contracts/library.ts'
import { info, search, sheet, showSearch } from '../workspace.ts'
import { t, fmtDate, recordVisits } from '../ui/preferences.ts'
const props = defineProps<{ pinned?: boolean }>()
const list = computed(() =>
  searches.value
    .filter((s) => s.pinned || (!props.pinned && recordVisits.value === 'enabled'))
    .map((s) => ({ ...s, ...describeQuery(s.query) })),
)
function run(s: SavedQuery) {
  sheet.value = ''
  void search(s.query, { remember: true })
}
</script>
<template>
  <div v-if="!list.length" class="blank">
    <Search />
    <h2>
      {{ pinned ? t('还没有保存检索', 'No saved searches') : t('暂无检索记录', 'No search history') }}
    </h2>
    <p>
      {{
        t(
          '在结果页保存检索，下次可以按相同条件再查。',
          'Save a search on its results page to reuse the same criteria.',
        )
      }}
    </p>
    <template v-if="pinned">
      <button
        v-if="recordVisits === 'enabled' && searches.length"
        class="button"
        @click="sheet = 'saved'"
      >
        {{ t('查看检索记录', 'View search history') }}
      </button>
      <button v-else class="button" @click="showSearch">{{ t('查找论文', 'Find papers') }}</button>
    </template>
  </div>
  <div v-for="s in list" :key="s.id" class="query-line">
    <button class="open-query" @click="run(s)">
      <span>{{ s.main }}</span>
      <small v-if="s.snapshot !== info?.snapshot" class="error">
        {{ t('来自其他目录 · 在本版重查', 'Another snapshot · Run in current catalog') }}
      </small>
      <small v-if="s.detail">{{ s.detail }}</small>
      <small>{{ fmtDate(s.at) }}</small>
    </button>
    <button
      class="icon"
      :class="{ on: s.pinned }"
      :aria-label="s.pinned ? t('取消保存检索', 'Unpin') : t('保存检索', 'Save search')"
      :aria-pressed="s.pinned"
      @click="rememberQuery(s.query, s.snapshot, !s.pinned)"
    >
      <BookmarkCheck v-if="s.pinned" />
      <Bookmark v-else />
    </button>
    <button class="icon" :aria-label="t('删除检索记录', 'Remove search')" @click="removeQuery(s.id)">
      <Trash2 />
    </button>
  </div>
</template>
