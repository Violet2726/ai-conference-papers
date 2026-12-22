<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import {
  ArrowUpRight,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  ChevronDown,
  Download,
  X,
} from '@lucide/vue'
import Modal from '../ui/Modal.vue'
import PaperText from '../ui/PaperText.vue'
import { catalog } from '../data/client.ts'
import type { Paper } from '../data/types.ts'
import { comparing, setCompare, toggleCompare } from '../library/library.ts'
import { sheet, search } from '../workspace.ts'
import { t, issue, download, small } from '../ui/preferences.ts'
import { citations } from '../data/formats.ts'
const aspect = ref('overview')
const papers = shallowRef<Paper[]>([])
const pending = ref(false),
  error = ref(''),
  ask = ref(false)
const fields = computed(() =>
  [
    { name: t('会议', 'Conference'), value: (p: Paper) => p.venue + ' ' + p.year },
    { name: t('论文类别', 'Track'), value: (p: Paper) => p.track },
    { name: t('报告形式', 'Presentation'), value: (p: Paper) => p.presentation },
    { name: t('研究方向', 'Topic'), value: (p: Paper) => p.topic },
    { name: t('作者', 'Authors'), value: (p: Paper) => p.authors.join(', ') },
    { name: 'DOI', value: (p: Paper) => p.doi },
    ...(papers.value.some((p) => p.status !== 'published')
      ? [{ name: t('状态', 'Status'), value: (p: Paper) => p.status }]
      : []),
  ].filter((f) => papers.value.some((p) => f.value(p))),
)
const selection = computed(() => fields.value.find((f) => f.name === aspect.value))
watch(fields, () => {
  if (!selection.value && aspect.value !== 'abstract') aspect.value = 'overview'
})
watch(
  comparing,
  async (ids, _, cleanup) => {
    if (!ids.length) {
      sheet.value = ''
      return
    }
    const job = new AbortController()
    cleanup(() => job.abort())
    pending.value = true
    error.value = ''
    ask.value = false
    try {
      const list = await catalog.call('papers', { ids }, { signal: job.signal })
      if (!job.signal.aborted) papers.value = list
    } catch (e) {
      if (!job.signal.aborted) error.value = issue(e)
    } finally {
      if (!job.signal.aborted) pending.value = false
    }
  },
  { immediate: true },
)
function move(i: number, by: number) {
  const ids = [...comparing.value],
    id = ids.splice(i, 1)[0]!
  ids.splice(i + by, 0, id)
  setCompare(ids)
}
function read(id: string) {
  sheet.value = ''
  void search({ q: id }, { anchor: id })
}
function save() {
  download(
    new Blob([citations(papers.value, 'bibtex')], { type: 'text/plain;charset=utf-8' }),
    'comparison.bib',
  )
}
</script>
<template>
  <Modal wide :title="t('比较论文', 'Compare papers')" @close="sheet = ''">
    <p v-if="pending" role="status">{{ t('正在读取论文…', 'Loading papers…') }}</p>
    <div v-else-if="error" class="form-flow">
      <p class="error">{{ error }}</p>
      <button v-for="id in comparing" :key="id" class="link align-left" @click="toggleCompare(id)">
        {{ t('移除', 'Remove') }} {{ id }}
        <X />
      </button>
      <button class="button align-left" @click="setCompare([...comparing])">
        {{ t('重试', 'Retry') }}
      </button>
    </div>
    <template v-else>
      <p v-if="papers.length === 1" class="hint">
        {{
          t(
            '在结果中再选一篇，就能逐项对照。最多比较五篇。',
            'Select another result to compare. Choose up to five.',
          )
        }}
      </p>
      <div v-if="small" class="comparison-mobile">
        <label class="row compare-aspect">
          {{ t('比较内容', 'Compare by') }}
          <select v-model="aspect">
            <option value="overview">{{ t('概览', 'Overview') }}</option>
            <option v-for="f in fields" :key="f.name" :value="f.name">{{ f.name }}</option>
            <option value="abstract">{{ t('摘要', 'Abstract') }}</option>
          </select>
        </label>
        <article v-for="(p, i) in papers" :key="p.id">
          <header class="row">
            <span lang="en">{{ p.venue }} {{ p.year }}</span>
            <button
              class="icon grow"
              :disabled="i === 0"
              :aria-label="t('上移 ', 'Move up ') + p.title"
              @click="move(i, -1)"
            >
              <ChevronUp />
            </button>
            <button
              class="icon"
              :disabled="i === papers.length - 1"
              :aria-label="t('下移 ', 'Move down ') + p.title"
              @click="move(i, 1)"
            >
              <ChevronDown />
            </button>
            <button
              class="icon"
              :aria-label="t('移除 ', 'Remove ') + p.title"
              @click="toggleCompare(p.id)"
            >
              <X />
            </button>
          </header>
          <h3>
            <button class="compare-title" lang="en" @click="read(p.id)">
              <PaperText :text="p.title" math />
            </button>
          </h3>
          <p v-if="selection" class="comparison-value" dir="auto">{{ selection.value(p) || '—' }}</p>
          <template v-else-if="aspect === 'abstract'">
            <p v-if="p.abstract" class="comparison-value" lang="en">
              <PaperText :text="p.abstract" math />
            </p>
            <p v-else class="hint">
              {{ t('此目录未收录摘要，请核对原文。', 'Abstract unavailable. Check the source.') }}
            </p>
            <p v-if="p.abstract" class="attribution">
              <a :href="p.url" target="_blank" rel="noreferrer">{{ p.venue }} {{ p.year }}</a>
              ·
              <a
                v-if="p.evidence.abstract.license?.includes('creativecommons.org/licenses/by/4.0')"
                href="https://creativecommons.org/licenses/by/4.0/"
                target="_blank"
                rel="noreferrer"
              >
                CC BY 4.0
              </a>
              · {{ t('排版已规范化', 'Layout normalized') }}
            </p>
          </template>
          <dl v-else class="facts">
            <template v-for="f in fields.slice(1)" :key="f.name">
              <dt>{{ f.name }}</dt>
              <dd dir="auto">{{ f.value(p) || '—' }}</dd>
            </template>
          </dl>
          <div class="row">
            <a target="_blank" rel="noreferrer" :href="p.url">
              {{ t('论文主页', 'Paper page') }}
              <ArrowUpRight />
            </a>
            <a v-if="p.pdf_url" target="_blank" rel="noreferrer" :href="p.pdf_url">
              PDF
              <ArrowUpRight />
            </a>
          </div>
        </article>
      </div>
      <div
        v-else
        class="compare-scroll"
        tabindex="0"
        role="region"
        :aria-label="t('论文对照表', 'Paper comparison')"
      >
        <table class="comparison">
          <caption class="sr">{{ t('按字段比较所选论文', 'Compare selected papers by field') }}</caption>
          <thead>
            <tr>
              <th scope="col">{{ t('论文', 'Paper') }}</th>
              <th v-for="(p, i) in papers" :key="p.id" scope="col">
                <div class="row">
                  <button
                    class="icon mini"
                    :disabled="i === 0"
                    :aria-label="t('左移 ', 'Move left ') + p.title"
                    @click="move(i, -1)"
                  >
                    <ChevronLeft />
                  </button>
                  <button
                    class="icon mini"
                    :disabled="i === papers.length - 1"
                    :aria-label="t('右移 ', 'Move right ') + p.title"
                    @click="move(i, 1)"
                  >
                    <ChevronRight />
                  </button>
                  <button
                    class="icon mini grow"
                    :aria-label="t('移除 ', 'Remove ') + p.title"
                    @click="toggleCompare(p.id)"
                  >
                    <X />
                  </button>
                </div>
                <button class="compare-title" lang="en" @click="read(p.id)">
                  <PaperText :text="p.title" math />
                </button>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="f in fields" :key="f.name">
              <th scope="row">{{ f.name }}</th>
              <td v-for="p in papers" :key="p.id">{{ f.value(p) || '—' }}</td>
            </tr>
            <tr>
              <th scope="row">{{ t('原文', 'Source') }}</th>
              <td v-for="p in papers" :key="p.id">
                <div class="row">
                  <a target="_blank" rel="noreferrer" :href="p.url">
                    {{ t('论文主页', 'Paper page') }}
                    <ArrowUpRight />
                  </a>
                  <a v-if="p.pdf_url" target="_blank" rel="noreferrer" :href="p.pdf_url">
                    PDF
                    <ArrowUpRight />
                  </a>
                </div>
              </td>
            </tr>
            <tr>
              <th scope="row">{{ t('摘要', 'Abstract') }}</th>
              <td v-for="p in papers" :key="p.id">
                <template v-if="p.abstract">
                  <PaperText :text="p.abstract" math />
                  <p class="attribution">
                    <a :href="p.url" target="_blank" rel="noreferrer">{{ p.venue }} {{ p.year }}</a>
                    ·
                    <a
                      v-if="p.evidence.abstract.license?.includes('creativecommons.org/licenses/by/4.0')"
                      href="https://creativecommons.org/licenses/by/4.0/"
                      target="_blank"
                      rel="noreferrer"
                    >
                      CC BY 4.0
                    </a>
                    · {{ t('排版已规范化', 'Layout normalized') }}
                  </p>
                </template>
                <a v-else :href="p.url" target="_blank" rel="noreferrer">
                  {{ t('在来源页核对', 'Check source') }}
                </a>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
    <template #actions>
      <button v-if="ask" class="text" @click="ask = false">{{ t('取消', 'Cancel') }}</button>
      <button class="text danger" @click="ask ? setCompare([]) : (ask = true)">
        {{ ask ? t('确认清空', 'Confirm clear') : t('清空选择', 'Clear selection') }}
      </button>
      <button v-if="!pending && !error && !ask" class="button" @click="save">
        <Download />
        BibTeX
      </button>
      <button v-if="!ask" class="button primary" @click="sheet = ''">
        {{ t('继续选择', 'Back to papers') }}
      </button>
    </template>
  </Modal>
</template>
