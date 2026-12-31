<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { Match } from '../../../contracts/catalog.ts'
import { findAuthor, info } from '../workspace.ts'
import { emptyQuery } from '../../../contracts/query.ts'
import { searchPath } from '../data/exchange.ts'
import { t } from '../ui/preferences.ts'
import Modal from '../ui/Modal.vue'
import LocalSearch from '../ui/LocalSearch.vue'
import PaperText from '../ui/PaperText.vue'

const props = defineProps<{ names: string[]; hits?: Match[]; limit: number }>()
const expanded = ref(false)
const term = ref('')
const find = ref<HTMLElement>()
watch(term, () => find.value?.parentElement?.scrollTo(0, 0), { flush: 'post' })
// Very long bylines would push the article and the disclosure button several screens away.
const long = computed(() => props.names.length > 30)
const inline = computed(() => expanded.value && !long.value)
const fold = (s: string) => s.normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase()
const authors = computed(() => {
  const words = fold(term.value).trim().split(/\s+/)
  return props.names.flatMap((name, i) => {
    const label = fold(name)
    return words.every((word) => label.includes(word)) ? [{ i, name }] : []
  })
})
function toggle() {
  term.value = ''
  expanded.value = !expanded.value
}
function authorHref(author: string) {
  return searchPath(info.value!.snapshot, { ...emptyQuery(), author }).slice(1)
}
function lookup(name: string) {
  expanded.value = false
  findAuthor(name)
}
watch(
  () => props.names,
  () => {
    expanded.value = false
  },
)
// Keep the original byline order, bringing a matching name past the cutoff
// into view without expanding hundreds of coauthors.
const visible = computed(() => {
  const entries = props.names.slice(0, inline.value ? undefined : props.limit).map((_, i) => i)
  if (!inline.value) {
    const extra = props.hits?.find((m) => (m.author_index ?? -1) >= props.limit)?.author_index
    if (extra != null) entries.push(extra)
  }
  return entries
})
</script>
<template>
  <template v-for="(i, n) in visible" :key="i">
    <template v-if="n">{{ ' ' }}</template>
    <span class="by-name" lang="en">
      <template v-if="!hits">{{ names[i] }}</template>
      <a
        v-else
        :href="authorHref(names[i]!)"
        :title="t('在全库查找署名 ', 'Find this name across the catalog ') + names[i]"
        @click.exact.prevent="findAuthor(names[i]!)"
      >
        <PaperText
          v-if="hits.some((m) => m.author_index === i)"
          :text="names[i]!"
          :hits="hits.filter((m) => m.author_index === i)"
        />
        <template v-else>{{ names[i] }}</template>
      </a>
      <template v-if="n + 1 < visible.length">{{ visible[n + 1] === i + 1 ? ',' : ' …' }}</template>
    </span>
  </template>
  <button
    v-if="expanded || visible.length < names.length"
    class="by-more link"
    :aria-haspopup="long ? 'dialog' : undefined"
    :aria-expanded="expanded"
    @click="toggle"
  >
    {{
      inline
        ? t('收起', 'Show fewer')
        : t('等 ' + names.length + ' 人', '+' + (names.length - visible.length) + ' more')
    }}
  </button>
  <Modal
    v-if="expanded && long"
    :title="t('全部署名', 'Authors') + ' · ' + names.length"
    @close="expanded = false"
  >
    <div ref="find" class="byline-search">
      <LocalSearch v-model="term" :label="t('在署名中查找', 'Find an author')" />
    </div>
    <p v-if="term" role="status" :class="authors.length ? 'sr' : 'hint'">
      {{
        authors.length
          ? t('找到 ' + authors.length + ' 位作者', 'Authors found · ' + authors.length)
          : t('没有匹配的署名', 'No matching names')
      }}
    </p>
    <ol class="author-order">
      <li v-for="{ name, i } in authors" :key="i" :value="i + 1" lang="en">
        <a
          v-if="hits"
          :href="authorHref(name)"
          @click.exact.prevent="lookup(name)"
          :title="t('在全库查找署名 ', 'Find this name across the catalog ') + name"
        >
          {{ name }}
        </a>
        <span v-else>{{ name }}</span>
      </li>
    </ol>
  </Modal>
</template>
