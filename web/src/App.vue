<script setup lang="ts">
import { loadModule } from './ui/assets.ts'
import { documentView, readerPanel } from './translation/reader.ts'
import {
  defineAsyncComponent,
  computed,
  watch,
  onMounted,
  onBeforeUnmount,
  nextTick,
  h,
  type AsyncComponentLoader,
  type Component,
} from 'vue'
import { accountsEnabled, owner } from './account/session.ts'
import { connection, loadPaperHistory, startCloudSync } from './translation/client.ts'
import { startSync } from './library/sync.ts'
import { Search, Languages, Library as VenueIcon, Bookmark, Scale, UserRound } from '@lucide/vue'
import {
  info,
  searchTab,
  translationJobs,
  showSearch,
  inSearch,
  reading,
  current,
  result,
  route,
  sheet,
  bootstrap,
  go,
  retry,
  busy,
  stopSearch,
  problem,
  split,
  closeReader,
} from './workspace.ts'
import {
  state as offlineState,
  failure as offlineFailure,
  reload as offlineReload,
  verified as offlineVerified,
} from './offline/catalog.ts'
import { notify, announcement, issue, small, t } from './ui/preferences.ts'
import { pending, unsaved, downloadDrafts } from './library/notes.ts'
import { storageMode } from './library/database.ts'
import { comparing, saved } from './library/library.ts'
import HeaderActions from './ui/HeaderActions.vue'
import Reader from './views/Reader.vue'
import Results from './views/Results.vue'
import Filters from './views/Filters.vue'
import Discover from './views/Discover.vue'
import Modal from './ui/Modal.vue'
import Library from './views/Library.vue'
import Information from './views/Information.vue'
import Translator from './translation/Translator.vue'
import Settings from './views/Settings.vue'
import Compare from './views/Compare.vue'
import Exchange from './views/Exchange.vue'
import mark from './mark.svg'

// All local tools are ready even if this tab immediately loses its network.
// Only account access and opening an authorized PDF need a network connection.
function panel<T extends Component>(
  loader: AsyncComponentLoader<T>,
  cancel = () => {
    sheet.value = ''
  },
) {
  return defineAsyncComponent({
    loader: () => loadModule(loader),
    delay: 240,
    loadingComponent: () => h(Modal, { title: t('正在载入…', 'Loading…'), onClose: cancel }),
    errorComponent: () =>
      h(Modal, { title: t('未能载入工具', 'Could not load this tool'), onClose: cancel }, () =>
        t(
          '请检查网络，或刷新页面以获取当前版本。',
          'Check your connection or reload the page for the current version.',
        ),
      ),
  })
}
const Account = panel(() => import('./account/Account.vue'))
const PdfReader = panel(readerPanel, () => {
  documentView.value = undefined
})
// A unique search hit and its detail share one request even when
// the reader opens mid-load. Never fetch task histories per list row.
const paper = computed(
  () =>
    current.value?.paper.id ??
    (inSearch.value && result.value?.total === 1 ? result.value.hits[0]?.card.id : undefined),
)
watch(
  [paper, connection],
  ([id, session], _, cleanup) => {
    if (!id || !session?.cloud) return
    const controller = new AbortController()
    cleanup(() => controller.abort())
    void loadPaperHistory(id, controller.signal).catch(() => {
      // A brief interruption must leave already known editions usable.
    })
  },
  { immediate: true },
)
watch(offlineState, (next, previous) => {
  if (sheet.value === 'offline' || (previous !== 'downloading' && previous !== 'checking')) return
  if (offlineFailure.value)
    notify(t('离线目录需要处理，请查看设置。', 'Check the offline catalog in Settings.'))
  else if (next === 'ready' && offlineVerified.value)
    notify(
      offlineReload.value
        ? t('离线目录已更新，重新载入后使用。', 'Offline copy updated. Reload to use it.')
        : t('离线目录已就绪', 'Offline copy ready'),
    )
})
// A full-page reader hides the search box and its cancel action.
const waiting = computed(
  () =>
    busy.value && route.value.view !== 'home' && (!inSearch.value || (reading.value && !split.value)),
)
function keyboard(e: KeyboardEvent) {
  const tools = document.querySelector<HTMLElement>('#work-tools:popover-open')
  if (tools) {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') tools.hidePopover()
    else return
  }
  if (e.isComposing || e.defaultPrevented || sheet.value) return
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault()
    if ((!inSearch.value && route.value.view !== 'home') || (reading.value && !split.value)) go('home')
    void nextTick(() => {
      const input = document.querySelector<HTMLInputElement>('#query')
      input?.focus()
      input?.select()
    })
  } else if (e.key === 'Escape') {
    if (busy.value) stopSearch()
    else if (
      reading.value &&
      !(e.target as HTMLElement)?.closest('input,textarea,select,[contenteditable]')
    )
      closeReader()
  }
}
function reload() {
  location.reload()
}
function skip() {
  document.querySelector<HTMLElement>(reading.value ? '#reader-title' : '#view-title')?.focus()
}
onMounted(() => {
  bootstrap()
  startSync()
  startCloudSync()
  window.addEventListener('keydown', keyboard)
})
onBeforeUnmount(() => window.removeEventListener('keydown', keyboard))
</script>
<template>
  <PdfReader
    v-if="documentView"
    :key="documentView.task.id"
    :view="documentView"
    @close="documentView = undefined"
  />
  <a class="skip" href="#content" @click.prevent="skip">{{ t('跳到主要内容', 'Skip to content') }}</a>
  <span id="scrollable-formula" hidden>{{ t('公式，可横向滚动', 'Formula, scroll horizontally') }}</span>
  <div class="app-shell" :class="{ 'single-reader': reading && !split, 'search-page': inSearch }">
    <header v-if="!small || !inSearch || !info" class="app-top">
      <div class="bar-width">
        <a
          class="brand"
          :aria-label="t('AI Conference Papers 首页', 'AI Conference Papers home')"
          href="#/"
          @click.exact.prevent="go('home')"
        >
          <img alt="" width="34" height="34" :src="mark" />
          <span>AI Conference Papers</span>
        </a>
        <nav class="topnav" :aria-label="t('主导航', 'Main navigation')">
          <a
            :href="searchTab"
            :aria-current="route.view === 'home' || inSearch ? 'page' : undefined"
            @click.exact.prevent="showSearch"
          >
            {{ t('论文检索', 'Search') }}
          </a>
          <a
            href="#/venues"
            :aria-current="route.view === 'venues' ? 'page' : undefined"
            @click.exact.prevent="go('venues')"
          >
            {{ t('会议浏览', 'Conferences') }}
          </a>
          <a
            href="#/library"
            :aria-current="route.view === 'library' || route.view === 'review' ? 'page' : undefined"
            @click.exact.prevent="go('library')"
          >
            {{ t('阅读清单', 'Reading list') }}
            <span v-if="saved.length" class="pill">{{ saved.length }}</span>
          </a>
        </nav>
        <HeaderActions />
      </div>
    </header>
    <div
      v-if="storageMode === 'temporary' || storageMode === 'closed' || unsaved"
      class="storage-notice"
      :class="{ notice: storageMode === 'closed' || unsaved }"
      role="status"
    >
      <template v-if="storageMode === 'temporary'">
        <span>
          {{ t('临时模式 · 资料仅保留在此标签页', 'Temporary session · Data stays in this tab only') }}
        </span>
        <button class="link" @click="sheet = 'backup'">{{ t('备份资料', 'Back up') }}</button>
      </template>
      <template v-else-if="pending">
        <span>
          {{
            storageMode === 'closed'
              ? t(
                  '本机存储已断开，请先下载草稿再刷新。',
                  'Storage disconnected. Download drafts before reloading.',
                )
              : t(
                  '有笔记未能保存，草稿仍在此标签页。',
                  'Some notes could not be saved. Drafts remain in this tab.',
                )
          }}
        </span>
        <button class="link" @click="downloadDrafts">{{ t('下载草稿', 'Download drafts') }}</button>
      </template>
      <template v-else>
        <span>
          {{ t('本机存储已断开，刷新页面可重新连接。', 'Storage disconnected. Reload to reconnect.') }}
        </span>
        <button class="link" @click="reload">{{ t('刷新页面', 'Reload') }}</button>
      </template>
    </div>
    <p v-if="info?.synthetic" class="sample-notice">
      {{ t('演示目录 · 合成样本', 'Demo catalog · Synthetic examples') }}
    </p>
    <main id="content" :class="{ split }">
      <div v-if="!info" class="blank">
        <h1 id="view-title" tabindex="-1">
          {{
            problem ? t('目录未就绪', 'Catalog unavailable') : t('正在打开论文目录…', 'Opening catalog…')
          }}
        </h1>
        <p v-if="problem">{{ issue(problem) }}</p>
        <button v-if="problem" class="button primary" @click="retry">{{ t('重试', 'Retry') }}</button>
      </div>
      <template v-else>
        <Discover
          v-if="route.view === 'home' || route.view === 'venues'"
          :key="route.view"
          :browse="route.view === 'venues'"
        />
        <Results v-else-if="inSearch" v-show="!reading || split" />
        <Library v-else-if="route.view !== 'compare'" v-show="!reading || split" :key="route.view" />
        <Reader v-if="reading" />
      </template>
    </main>
    <nav class="below" :aria-label="t('移动导航', 'Mobile navigation')">
      <button :aria-current="route.view === 'home' || inSearch ? 'page' : undefined" @click="showSearch">
        <Search />
        {{ t('检索', 'Search') }}
      </button>
      <button :aria-current="route.view === 'venues' ? 'page' : undefined" @click="go('venues')">
        <VenueIcon />
        {{ t('会议', 'Venues') }}
      </button>
      <button :aria-current="route.view === 'library' ? 'page' : undefined" @click="go('library')">
        <Bookmark />
        {{ t('清单', 'Library') }}
      </button>
      <button v-if="comparing.length" @click="sheet = 'compare'">
        <Scale />
        {{ t('比较', 'Compare') }} {{ comparing.length }}
      </button>
      <button
        v-else-if="accountsEnabled && info"
        @click="translationJobs"
        :aria-label="t('打开翻译与任务', 'Open translation and jobs')"
      >
        <Languages />
        {{ t('翻译', 'Translate') }}
      </button>
      <button v-if="accountsEnabled && info" @click="sheet = 'account'">
        <UserRound />
        {{ owner ? t('我的', 'Account') : t('登录', 'Sign in') }}
      </button>
    </nav>
  </div>
  <template v-if="info">
    <Modal v-if="sheet === 'filters'" :title="t('筛选', 'Filter results')" @close="sheet = ''">
      <Filters draft />
    </Modal>
    <Account v-else-if="sheet === 'account'" />
    <Translator v-else-if="sheet === 'translate' || sheet === 'translate-pdf'" />
    <Settings v-else-if="sheet === 'settings' || sheet === 'backup' || sheet === 'offline'" />
    <Compare v-else-if="sheet === 'compare'" />
    <Exchange
      v-else-if="['review', 'export', 'export-compare', 'cite', 'share'].includes(sheet)"
      :key="sheet"
    />
    <Information v-else-if="sheet" :key="sheet" />
  </template>
  <div class="toast" role="status" :class="{ waiting }">
    <template v-if="waiting">
      {{ t('正在检索…', 'Searching…') }}
      <button @click="stopSearch">
        {{ t('取消检索', 'Cancel search') }}
      </button>
    </template>
    <template v-else>{{ announcement }}</template>
  </div>
</template>
