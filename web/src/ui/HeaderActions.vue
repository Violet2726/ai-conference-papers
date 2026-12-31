<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  Settings2,
  UserRound,
  CloudOff,
  Download,
  History,
  Scale,
  Ellipsis,
  Languages,
  Globe,
  FolderOpen,
  Info,
  CircleHelp,
  ArrowUpRight,
  Sun,
  Moon,
  Menu,
} from '@lucide/vue'
import { info, repositoryUrl, translationJobs, sheet } from '../workspace.ts'
import { night, theme, language, small, t } from './preferences.ts'
import { progress, state as offline } from '../offline/catalog.ts'
import { activity, activityLabel, activityNotice, interrupted } from '../translation/activity.ts'
import { comparing } from '../library/library.ts'
import { accountsEnabled, owner, expired } from '../account/session.ts'
import { offline as syncOffline, conflicts } from '../library/sync.ts'
const needsSync = computed(() => expired.value || syncOffline.value || conflicts.value.length > 0)
const accountLabel = computed(() => (owner ? t('我的账号', 'My account') : t('登录', 'Sign in')))
const jobLabel = computed(() => {
  if (!small.value) return activityLabel.value || t('翻译', 'Translation')
  if (!activityLabel.value) return t('翻译', 'Translate')
  const task = activity.value
  return task?.status === 'running' && task.progress.percent && !interrupted.value
    ? Math.floor(task.progress.percent) + '%'
    : t('任务', 'Jobs')
})
const tools = ref<HTMLElement>()
const transfer = computed(() =>
  offline.value === 'downloading'
    ? t('离线下载 ', 'Downloading ') + progress.value + '%'
    : offline.value === 'checking'
      ? t('核验离线目录', 'Verifying offline catalog')
      : '',
)
function openSettings() {
  sheet.value = transfer.value ? 'offline' : 'settings'
}
function leaveTools(event: FocusEvent) {
  if (
    event.relatedTarget instanceof Node &&
    !(event.currentTarget as HTMLElement).contains(event.relatedTarget)
  )
    tools.value?.hidePopover()
}
function dismissTools(event: MouseEvent) {
  if ((event.target as HTMLElement).closest('a,button')) tools.value?.hidePopover()
}
</script>
<template>
  <div class="header-actions" @focusout="leaveTools">
    <span class="sr" role="status">{{ activityNotice }}</span>
    <button
      v-if="info"
      class="text job-link"
      :class="{ on: activityLabel, alongside: comparing.length }"
      :aria-label="activityLabel && !small ? activityLabel : t('翻译与任务', 'Translation and jobs')"
      :aria-description="small && activityLabel ? activityLabel : undefined"
      :title="activityLabel ? t('翻译与任务', 'Translation and jobs') : undefined"
      @click="translationJobs"
    >
      <Languages />
      <span>{{ jobLabel }}</span>
    </button>
    <div class="utilities" v-if="info">
      <button v-if="comparing.length" class="text comparison-link on" @click="sheet = 'compare'">
        <Scale />
        {{ t('比较', 'Compare') }} {{ comparing.length }}
      </button>
      <span class="vline"></span>
      <button
        class="icon extra"
        :title="t('检索记录', 'Search history')"
        :aria-label="t('检索记录', 'Search history')"
        @click="sheet = 'saved'"
      >
        <History />
      </button>
      <button
        class="icon"
        :title="transfer || t('设置', 'Settings')"
        :aria-label="t('设置', 'Settings')"
        :aria-description="transfer || undefined"
        @click="openSettings"
      >
        <Download v-if="transfer" class="transfer-icon" />
        <Settings2 v-else />
      </button>
    </div>
    <button
      v-if="accountsEnabled && info"
      class="icon account-link"
      :class="{ on: owner }"
      :title="accountLabel"
      :aria-label="accountLabel"
      @click="sheet = 'account'"
    >
      <CloudOff v-if="needsSync" />
      <UserRound v-else />
      <span v-if="!owner">{{ accountLabel }}</span>
    </button>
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
      :class="{ 'has-job': !small && activityLabel }"
      :aria-description="activityLabel || undefined"
      :aria-label="t('更多', 'More')"
      :title="t('更多', 'More')"
      aria-haspopup="dialog"
      popovertarget="work-tools"
    >
      <Menu class="phone-icon" />
      <Ellipsis class="desktop-icon" />
    </button>
    <div
      v-if="info"
      id="work-tools"
      ref="tools"
      role="dialog"
      :aria-label="t('更多', 'More')"
      popover="auto"
      class="work-tools"
      @click.capture="dismissTools"
    >
      <div class="menu-list">
        <button v-if="accountsEnabled" class="tool-mobile" @click="sheet = 'account'">
          <UserRound />
          {{ accountLabel }}
        </button>
        <button class="tool-narrow" @click="sheet = 'saved'">
          <History />
          {{ t('检索记录', 'Search history') }}
        </button>
        <button v-if="!small || !activityLabel" class="tool-narrow" @click="translationJobs">
          <Languages />
          {{ t('翻译与任务', 'Translation and jobs') }}
          <small v-if="activityLabel">{{ activityLabel }}</small>
        </button>
        <button @click="sheet = 'review'">
          <FolderOpen />
          {{ t('打开复核文件', 'Open a review') }}
        </button>
      </div>
      <div class="menu-list">
        <button @click="sheet = 'help'">
          <CircleHelp />
          {{ t('检索帮助', 'Search tips') }}
        </button>
        <button @click="sheet = 'sources'">
          <Info />
          {{ t('目录与来源', 'Catalog and sources') }}
        </button>
        <a class="tool-repo" :href="repositoryUrl" target="_blank" rel="noopener noreferrer">
          <ArrowUpRight />
          {{ t('GitHub 仓库', 'GitHub repository') }}
        </a>
      </div>
      <div class="menu-list">
        <button @click="theme = night ? 'light' : 'dark'">
          <Sun v-if="night" />
          <Moon v-else />
          {{ night ? t('浅色外观', 'Light mode') : t('深色外观', 'Dark mode') }}
        </button>
        <button @click="language = language === 'zh-CN' ? 'en' : 'zh-CN'">
          <Globe />
          {{ t('English', '简体中文') }}
        </button>
        <button class="tool-mobile" @click="openSettings">
          <Download v-if="transfer" class="transfer-icon" />
          <Settings2 v-else />
          {{ transfer || t('设置与备份', 'Settings and backup') }}
        </button>
      </div>
    </div>
  </div>
</template>
