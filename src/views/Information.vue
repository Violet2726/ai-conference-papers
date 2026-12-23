<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  BookmarkPlus,
  BookOpenCheck,
  Link2,
  List,
  ArrowUpRight,
  Copy,
  Check,
  Download,
  Languages,
  FolderOpen,
  History,
  CircleHelp,
  Sun,
  Moon,
  Settings2,
  FileText,
  Quote,
  Library,
  Info,
} from '@lucide/vue'
import {
  sheet,
  repositoryUrl,
  info,
  problem,
  busy,
  selected,
  go,
  openPaper,
  route,
  search,
  apply,
  onlyUnread,
  reading,
} from '../workspace.ts'
import { rememberQuery, searches, items, markRead } from '../library/library.ts'
import { count, copy, t, theme, night, language, density } from '../ui/preferences.ts'
import { searchPath } from '../data/exchange.ts'
import { emptyQuery } from '../data/query.ts'
import Modal from '../ui/Modal.vue'
import SavedSearches from './SavedSearches.vue'
const saved = computed(() =>
  searches.value.find(
    (s) =>
      s.pinned &&
      s.snapshot === info.value?.snapshot &&
      JSON.stringify(s.query) === JSON.stringify(route.value.q),
  ),
)
function save() {
  void rememberQuery(route.value.q, info.value!.snapshot, !saved.value)
  sheet.value = ''
}
const title = computed(() =>
  sheet.value === 'result'
    ? t('检索结果', 'Search results')
    : sheet.value === 'sources'
      ? t('目录与来源', 'Catalog and sources')
      : sheet.value === 'tools'
        ? t('更多', 'More')
        : sheet.value === 'actions'
          ? t('论文操作', 'Paper actions')
          : sheet.value === 'saved'
            ? t('检索记录', 'Search history')
            : t('检索帮助', 'Search tips'),
)
const examples = computed(() => [
  ['"retrieval augmented generation"', t('连续短语', 'Exact token phrase')],
  [
    'title:RAG OR title:retrieval -survey',
    t('题名二选一，排除 survey', 'Either title term, excluding survey'),
  ],
  ['author:"Wei Li"', t('同一作者的姓名，保留顺序', 'An author name in this order')],
  ['abstract:reasoning', t('只查本目录可用的摘要', 'Available abstracts only')],
  ['C#', t('保留 # 和 ++ 等专有写法', 'Punctuation in C# and C++ is significant')],
  [
    'retriev*',
    t('前缀至少三个字符，最多匹配 32 个词', 'Prefix of at least three letters, up to 32 terms'),
  ],
])
const link = computed(() =>
  selected.value
    ? new URL(
        searchPath(info.value!.snapshot, emptyQuery(), selected.value.id).slice(1),
        document.baseURI,
      ).href
    : '',
)
const success = ref(false),
  manual = ref('')
async function duplicate(value: string) {
  success.value = await copy(value)
  if (!success.value) manual.value = value
}
function example(q: string) {
  sheet.value = ''
  void search({ q }, { remember: true })
}
function translate() {
  selected.value = undefined
  sheet.value = 'translate'
}
const catalog = info.value!
function toggleDensity() {
  density.value = density.value === 'regular' ? 'compact' : 'regular'
  sheet.value = ''
}
async function changeRead() {
  if (!selected.value) return
  const before = route.value
  await markRead(selected.value, info.value!.snapshot)
  if (sheet.value !== 'actions' || route.value !== before) return
  sheet.value = ''
  if (onlyUnread.value && !reading.value)
    void search(before.q, { mode: 'replace', keepUnread: true, page: before.page })
}
function readSelection() {
  sheet.value = ''
  if (selected.value) openPaper(selected.value.id)
}
function toggleExpansion() {
  sheet.value = ''
  apply({ expand: !route.value.q.expand })
}
</script>
<template>
  <Modal :title="title" @close="sheet = ''">
    <div v-if="sheet === 'tools'" class="menu-list">
      <button @click="go('venues')">
        <Library />
        {{ t('会议浏览', 'Conferences') }}
      </button>
      <button @click="sheet = 'saved'">
        <History />
        {{ t('检索记录', 'Search history') }}
      </button>
      <button @click="sheet = 'review'">
        <FolderOpen />
        {{ t('打开复核文件', 'Open a review') }}
      </button>
      <button @click="translate">
        <Languages />
        {{ t('翻译与任务', 'Translation and jobs') }}
      </button>
      <button @click="sheet = 'help'">
        <CircleHelp />
        {{ t('检索帮助', 'Search tips') }}
      </button>
      <button @click="sheet = 'sources'">
        <Info />
        {{ t('目录与来源', 'Catalog and sources') }}
      </button>
      <button @click="theme = night ? 'light' : 'dark'">
        <Sun v-if="night" />
        <Moon v-else />
        {{ night ? t('浅色外观', 'Light mode') : t('深色外观', 'Dark mode') }}
      </button>
      <button @click="language = language === 'zh-CN' ? 'en' : 'zh-CN'">
        <Languages />
        {{ t('English', '简体中文') }}
      </button>
      <button @click="sheet = 'settings'">
        <Settings2 />
        {{ t('设置与备份', 'Settings and backup') }}
      </button>
    </div>
    <div v-else-if="sheet === 'result'" class="menu-list">
      <button @click="save">
        <BookmarkPlus />
        {{ saved ? t('取消保存检索', 'Unpin search') : t('保存检索', 'Save search') }}
      </button>
      <button :disabled="busy || !!problem" @click="sheet = 'share'">
        <Link2 />
        {{ t('分享检索', 'Share search') }}
      </button>
      <button :disabled="busy || !!problem" @click="sheet = 'export'">
        <Download />
        {{ t('导出结果', 'Export results') }}
      </button>
      <button @click="toggleDensity">
        <List />
        {{ density === 'regular' ? t('紧凑列表', 'Compact list') : t('显示摘要', 'Show snippets') }}
      </button>
    </div>
    <div v-else-if="sheet === 'actions' && selected" class="menu-list">
      <h3>{{ selected.title }}</h3>
      <button v-if="route.paper !== selected.id" @click="readSelection">
        <FileText />
        {{ t('打开论文', 'Read paper') }}
      </button>
      <button @click="changeRead">
        <BookOpenCheck />
        {{ items.get(selected.id)?.read ? t('标为未读', 'Mark unread') : t('标为已读', 'Mark read') }}
      </button>
      <a target="_blank" :href="selected.url" rel="noreferrer">
        <ArrowUpRight />
        {{ t('论文主页', 'Paper page') }}
      </a>
      <a v-if="selected.pdf_url" target="_blank" :href="selected.pdf_url" rel="noreferrer">
        <ArrowUpRight />
        PDF
      </a>
      <button @click="duplicate(link)">
        <Check v-if="success" />
        <Copy v-else />
        {{ success ? t('已复制', 'Copied') : t('复制论文链接', 'Copy paper link') }}
      </button>
      <button @click="sheet = 'cite'">
        <Quote />
        {{ t('引用论文', 'Cite') }}
      </button>
      <button @click="sheet = 'translate'">
        <Languages />
        {{ t('翻译', 'Translate') }}
      </button>
      <button v-if="route.view === 'search'" @click="sheet = 'export'">
        <Download />
        {{ t('导出检索结果', 'Export search results') }}
      </button>
      <textarea
        v-if="manual"
        readonly
        :value="manual"
        :aria-label="t('手动复制', 'Copy manually')"
      ></textarea>
    </div>
    <div v-else-if="sheet === 'saved'"><SavedSearches /></div>
    <div v-else-if="sheet === 'sources'" class="form-flow">
      <h3>AI Conference Papers</h3>
      <dl class="facts">
        <dt>{{ t('目录版本', 'Release') }}</dt>
        <dd>{{ catalog.release }}</dd>
        <dt>{{ t('核验日期', 'As of') }}</dt>
        <dd>{{ catalog.observed_on }}</dd>
        <dt>{{ t('会议届次', 'Editions') }}</dt>
        <dd>{{ catalog.editions.length }}</dd>
        <dt>{{ t('书目', 'Papers') }}</dt>
        <dd>{{ count(catalog.records) }}</dd>
        <dt>{{ t('可检索摘要', 'Abstracts') }}</dt>
        <dd>{{ count(catalog.editions.reduce((n, e) => n + e.coverage.abstract, 0)) }}</dd>
        <dt>{{ t('PDF 地址', 'PDF links') }}</dt>
        <dd>{{ count(catalog.editions.reduce((n, e) => n + e.coverage.pdf_url, 0)) }}</dd>
      </dl>
      <p v-if="catalog.synthetic" class="notice">
        {{ t('这是用于测试的合成样本。', 'This is a synthetic test catalog.') }}
      </p>
      <p v-else>
        {{
          t(
            '书目来自公开会议资料、论文集和出版页。当前快照恢复了既有来源中的摘要，分为开放出版摘要和仅供学习的来源摘要两类，统一整理了换行和空白。摘要不是项目作者撰写的总结，请以每篇论文的作者和原始出处为准。',
            'Bibliographic records come from conference and publication sources. This snapshot restores source-derived abstracts for study, with normalized spacing. Some are marked educational because the project does not grant a separate content license. Check the credited authors and original source on each paper.',
          )
        }}
      </p>
      <p class="notice">
        {{
          t(
            '本项目仅供学习、研究和教学使用。摘要和论文链接仍受原始来源条件约束，请核对原文，不要将目录当作专业建议。',
            'For study, research, and teaching only. Abstracts and paper links remain subject to their original source terms. Check the original paper and do not treat this catalog as professional advice.',
          )
        }}
      </p>
      <div v-if="!catalog.synthetic" class="row">
        <a href="https://aclanthology.org/faq/#copyright" rel="noreferrer" target="_blank">
          ACL Anthology
        </a>
        <a
          href="https://proceedings.mlr.press/pmlr-license-agreement.html"
          rel="noreferrer"
          target="_blank"
        >
          PMLR
        </a>
        <a href="https://creativecommons.org/licenses/by/4.0/" rel="noreferrer" target="_blank">
          CC BY 4.0
        </a>
      </div>
      <p class="hint">
        {{
          t(
            '搜索覆盖题名、作者、主题和可用摘要，不搜索 PDF 正文。链接可用性由出版方决定，缺少本地摘要不代表论文没有摘要。',
            'Search covers titles, authors, topics and available abstracts. PDF text is not indexed. External availability depends on the publisher.',
          )
        }}
      </p>
      <details>
        <summary>{{ t('目录指纹', 'Snapshot fingerprint') }}</summary>
        <pre class="code">{{ catalog.snapshot }}</pre>
        <button class="link" @click="duplicate(catalog.snapshot)">
          {{ success ? t('已复制', 'Copied') : t('复制 SHA-256', 'Copy SHA-256') }}
        </button>
      </details>
      <div class="row">
        <button class="button" @click="go('venues')">{{ t('查看会议覆盖', 'View coverage') }}</button>
        <a class="text" :href="repositoryUrl" target="_blank" rel="noreferrer">
          GitHub
          <ArrowUpRight />
        </a>
      </div>
    </div>
    <div v-else class="form-flow">
      <p>
        {{
          t(
            '可直接粘贴论文题名、DOI、论文 ID 或原文链接。点放大镜可限定题名、作者或摘要，按输入顺序查找连续的词。',
            'Paste a title, DOI, paper ID or source URL. Use the magnifying glass to search for a phrase in a title, author name or abstract.',
          )
        }}
      </p>
      <div class="example-list">
        <button v-for="e in examples" :key="e[0]" @click="example(e[0]!)">
          <code>{{ e[0] }}</code>
          <small>{{ e[1] }}</small>
        </button>
      </div>
      <p class="hint">
        {{
          t(
            '综合检索默认同时匹配所有词。支持 title、abstract、topic 和 author。以上示例在全库中运行。',
            'All terms must match by default. Use title, abstract, topic and author to combine fields. Examples search the whole catalog.',
          )
        }}
      </p>
      <button v-if="route.view === 'search'" class="link align-left" @click="toggleExpansion">
        {{
          route.q.expand
            ? t('关闭缩写扩展', 'Disable expansion')
            : t('同时检索缩写及其全称', 'Expand acronyms')
        }}
      </button>
      <h3>{{ t('键盘操作', 'Keyboard') }}</h3>
      <dl class="facts">
        <dt>Ctrl / ⌘ K</dt>
        <dd>{{ t('定位搜索框', 'Focus search') }}</dd>
        <dt>↑ ↓ / K J</dt>
        <dd>{{ t('在题名间移动', 'Move between titles') }}</dd>
        <dt>Space / X</dt>
        <dd>{{ t('预览 / 加入比较', 'Preview / compare') }}</dd>
        <dt>Esc</dt>
        <dd>{{ t('关闭当前层或返回列表', 'Dismiss or return to list') }}</dd>
      </dl>
    </div>
  </Modal>
</template>
