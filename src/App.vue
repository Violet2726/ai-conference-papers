<script setup lang="ts">
import { onMounted, onBeforeUnmount, defineAsyncComponent, nextTick } from 'vue'
import {
  Search,
  Library as VenueIcon,
  Bookmark,
  Settings2,
  History,
  Scale,
  Ellipsis,
  Sun,
  Moon,
  Menu,
} from '@lucide/vue'
import {
  info,
  repositoryUrl,
  inSearch,
  reading,
  route,
  sheet,
  bootstrap,
  go,
  retry,
  busy,
  stopSearch,
  submit,
  problem,
  split,
  closeReader,
} from './workspace.ts'
import { announcement, issue, night, theme, t } from './ui/preferences.ts'
import { comparing, durable, saved } from './library/library.ts'
import Reader from './views/Reader.vue'
import Results from './views/Results.vue'
import Filters from './views/Filters.vue'
import Discover from './views/Discover.vue'
import SearchField from './ui/SearchField.vue'
import Modal from './ui/Modal.vue'
import Information from './views/Information.vue'
import Library from './views/Library.vue'
import mark from './mark.svg'
const Translator = defineAsyncComponent(() => import('./translation/Translator.vue'))
const Settings = defineAsyncComponent(() => import('./views/Settings.vue'))
const Compare = defineAsyncComponent(() => import('./views/Compare.vue'))
const Exchange = defineAsyncComponent(() => import('./views/Exchange.vue'))
function keyboard(e: KeyboardEvent) {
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
function skip() {
  document.querySelector<HTMLElement>(reading.value ? '#reader-title' : '#view-title')?.focus()
}
onMounted(() => {
  bootstrap()
  window.addEventListener('keydown', keyboard)
})
onBeforeUnmount(() => window.removeEventListener('keydown', keyboard))
</script>
<template>
  <a class="skip" href="#content" @click.prevent="skip">{{ t('跳到主要内容', 'Skip to content') }}</a>
  <div class="app-shell" :class="{ 'single-reader': reading && !split, 'search-page': inSearch }">
    <header class="app-top">
      <div class="bar-width">
        <a class="brand" href="#/" @click.exact.prevent="go('home')">
          <img alt="" width="34" height="34" :src="mark" />
          <span>AI Conference Papers</span>
        </a>
        <nav v-if="!inSearch" class="topnav" :aria-label="t('主导航', 'Main navigation')">
          <a
            href="#/"
            :aria-current="route.view === 'home' ? 'page' : undefined"
            @click.exact.prevent="go('home')"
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
            :aria-current="route.view === 'library' ? 'page' : undefined"
            @click.exact.prevent="go('library')"
          >
            {{ t('阅读清单', 'Reading list') }}
            <span v-if="saved.length" class="pill">{{ saved.length }}</span>
          </a>
        </nav>
        <SearchField v-else :busy="busy" @submit="submit" @cancel="stopSearch" />
        <div class="header-actions">
          <div class="utilities" v-if="info">
            <button v-if="comparing.length" class="text comparison-link on" @click="sheet = 'compare'">
              <Scale />
              {{ t('比较', 'Compare') }} {{ comparing.length }}
            </button>
            <button v-if="inSearch" class="text" @click="go('library')">
              <Bookmark />
              {{ t('阅读清单', 'Reading list') }}
              <span v-if="saved.length" class="pill">{{ saved.length }}</span>
            </button>
            <span v-if="inSearch || comparing.length" class="vline"></span>
            <button
              class="icon extra"
              :title="t('检索记录', 'Search history')"
              :aria-label="t('检索记录', 'Search history')"
              @click="sheet = 'saved'"
            >
              <History />
            </button>
            <button
              class="icon extra"
              :title="t('切换主题', 'Switch theme')"
              :aria-label="t('切换主题', 'Switch theme')"
              @click="theme = night ? 'light' : 'dark'"
            >
              <Sun v-if="night" />
              <Moon v-else />
            </button>
            <button
              class="icon"
              :title="t('设置', 'Settings')"
              :aria-label="t('设置', 'Settings')"
              @click="sheet = 'settings'"
            >
              <Settings2 />
            </button>
          </div>
          <a
            class="icon repo-link"
            :href="repositoryUrl"
            target="_blank"
            rel="noopener noreferrer"
            :title="t('GitHub 仓库', 'GitHub repository')"
            :aria-label="t('GitHub 仓库', 'GitHub repository')"
          >
            <svg fill="currentColor" viewBox="0 0 24 24" aria-hidden="true" width="20" height="20">
              <path
                d="M10.226 17.284c-2.965-.36-5.054-2.493-5.054-5.256 0-1.123.404-2.336 1.078-3.144-.292-.741-.247-2.314.09-2.965.898-.112 2.111.36 2.83 1.01.853-.269 1.752-.404 2.853-.404 1.1 0 1.999.135 2.807.382.696-.629 1.932-1.1 2.83-.988.315.606.36 2.179.067 2.942.72.854 1.101 2 1.101 3.167 0 2.763-2.089 4.852-5.098 5.234.763.494 1.28 1.572 1.28 2.807v2.336c0 .674.561 1.056 1.235.786 4.066-1.55 7.255-5.615 7.255-10.646C23.5 6.188 18.334 1 11.978 1 5.62 1 .5 6.188.5 12.545c0 4.986 3.167 9.12 7.435 10.669.606.225 1.19-.18 1.19-.786V20.63a2.9 2.9 0 0 1-1.078.224c-1.483 0-2.359-.808-2.987-2.313-.247-.607-.517-.966-1.034-1.033-.27-.023-.359-.135-.359-.27 0-.27.45-.471.898-.471.652 0 1.213.404 1.797 1.235.45.651.921.943 1.483.943.561 0 .92-.202 1.437-.719.382-.381.674-.718.944-.943"
              />
            </svg>
          </a>
          <button
            v-if="info"
            class="icon main-more"
            :aria-label="t('更多', 'More')"
            :title="t('更多', 'More')"
            @click="sheet = 'tools'"
          >
            <Menu class="phone-icon" />
            <Ellipsis class="desktop-icon" />
          </button>
        </div>
      </div>
    </header>
    <p v-if="!durable" class="notice">
      {{ t('临时模式。请在关闭前导出资料。', 'Temporary session. Back up before closing.') }}
    </p>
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
      <button :aria-current="route.view === 'home' || inSearch ? 'page' : undefined" @click="go('home')">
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
    </nav>
  </div>
  <template v-if="info">
    <Modal v-if="sheet === 'filters'" :title="t('筛选', 'Filter results')" @close="sheet = ''">
      <Filters draft />
    </Modal>
    <Translator v-else-if="sheet === 'translate'" />
    <Settings v-else-if="sheet === 'settings'" />
    <Compare v-else-if="sheet === 'compare'" />
    <Exchange
      v-else-if="['review', 'export', 'export-compare', 'cite', 'share'].includes(sheet)"
      :key="sheet"
    />
    <Information v-else-if="sheet" :key="sheet" />
  </template>
  <div class="toast" role="status">{{ announcement }}</div>
</template>
