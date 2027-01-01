<script setup lang="ts">
import { owner } from '../account/session.ts'
import { cloudEnabled } from '../translation/profiles.ts'
import FilePicker from '../ui/FilePicker.vue'
import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import { Download, Languages, ArrowRight } from '@lucide/vue'
import Modal from '../ui/Modal.vue'
import {
  language,
  t,
  shortcuts,
  theme,
  textSize,
  readingType,
  readerSize,
  recordVisits,
  download,
  fileSize,
  issue,
} from '../ui/preferences.ts'
import {
  saved,
  annotated,
  recent,
  clearHistory,
  makeBackup,
  restoreBackup,
  durable,
  storageError,
} from '../library/library.ts'
import { byteLimit, validateBackup } from '../../../contracts/backup.ts'
import { pending, downloadDrafts } from '../library/notes.ts'
import { wipe, storageMode } from '../library/database.ts'
import type { Batch } from '../../../contracts/library.ts'

import { sheet, selected, repositoryUrl, sourceRef } from '../workspace.ts'
import Offline from './Offline.vue'
const tabs = computed(
  () =>
    [
      { id: 'settings', name: t('阅读与外观', 'Reading & display'), short: t('阅读', 'Reading') },
      { id: 'backup', name: t('资料与备份', 'Data & backup'), short: t('备份', 'Backup') },
      { id: 'offline', name: t('离线与服务', 'Offline & services'), short: t('离线', 'Offline') },
    ] as const,
)
function move(event: KeyboardEvent) {
  if (event.metaKey || event.ctrlKey || event.altKey || event.shiftKey || working.value) return
  const index = tabs.value.findIndex((t) => t.id === sheet.value)
  const length = tabs.value.length
  const at: Record<string, number> = {
    ArrowLeft: (index + length - 1) % length,
    ArrowRight: (index + 1) % length,
    Home: 0,
    End: length - 1,
  }
  const tab = tabs.value[at[event.key] ?? -1]
  if (!tab) return
  event.preventDefault()
  sheet.value = tab.id
  document.getElementById('pref-' + tab.id)?.focus()
}
const include = ref(false),
  working = ref(false)
const message = ref(''),
  error = ref(''),
  cleanup = ref<'history' | 'translations' | 'done' | ''>('')
const rows = shallowRef<Batch[]>()
const picked = ref<Pick<File, 'name' | 'size'>>()
async function cancelRestore() {
  resetFile()
  await nextTick()
  page.value?.querySelector<HTMLInputElement>('input[type="file"]')?.focus()
}
function resetFile() {
  rows.value = undefined
  picked.value = undefined
  error.value = ''
}

const page = ref<HTMLElement>()
watch(sheet, () => {
  cleanup.value = ''
  message.value = error.value = ''
  if (!rows.value) picked.value = undefined
  void nextTick(() => page.value?.closest('.dialog-inner')?.scrollTo(0, 0))
})
const inventory = computed(() => {
  const totals = { papers: 0, queries: 0, translations: 0 }
  for (const r of rows.value ?? []) totals[r.table]++
  return [
    t('论文记录 ', 'Papers ') + totals.papers,
    t('检索 ', 'Searches ') + totals.queries,
    t('译文 ', 'Translations ') + totals.translations,
  ].join(' · ')
})
async function reveal() {
  await nextTick()
  const note = page.value?.querySelector<HTMLElement>('.pref-feedback')
  note?.focus({ preventScroll: true })
  note?.scrollIntoView({ block: 'nearest' })
}
async function execute(action: () => Promise<void>) {
  if (working.value) return
  working.value = true
  message.value = ''
  error.value = ''
  try {
    await action()
  } catch (e) {
    error.value = issue(e)
  } finally {
    working.value = false
    void reveal()
  }
}
const parts = shallowRef<Blob[]>([])
const unresolved = ref(0)
function savePart(file: Blob, i: number) {
  const suffix = parts.value.length > 1 ? '-' + (i + 1) + '-of-' + parts.value.length : ''
  download(file, 'papers-private-' + new Date().toISOString().slice(0, 10) + suffix + '.json')
}
function backup() {
  resetFile()
  cleanup.value = ''
  void execute(async () => {
    parts.value = []
    const result = await makeBackup(include.value)
    unresolved.value = result.unresolved
    if (result.unresolved || result.files.length > 1) {
      parts.value = result.files
      return
    }
    savePart(result.files[0]!, 0)
    message.value = t(
      '已开始下载，请妥善保管私人备份。',
      'Download started. Keep your private backup safe.',
    )
  })
}
function prepare(file: File) {
  cleanup.value = ''
  parts.value = []
  rows.value = undefined
  void execute(async () => {
    if (file.size > byteLimit) {
      error.value = t('备份不能超过 ', 'Maximum backup size is ') + fileSize(byteLimit)
      return
    }
    try {
      rows.value = await validateBackup(JSON.parse(await file.text()))
    } catch {
      error.value = t(
        '文件校验失败。请选择完整的私人备份，原有内容未改动。',
        'Invalid private backup. Existing data is unchanged.',
      )
    }
  })
}
function restore() {
  void execute(async () => {
    if (!rows.value) return
    const n = rows.value.length
    const c = await restoreBackup(rows.value)
    resetFile()
    message.value = t(
      '已恢复 ' + (n - c.length) + ' 项，已存在的 ' + c.length + ' 项保持不变。',
      'Restored ' + (n - c.length) + ' items. Kept ' + c.length + ' existing items.',
    )
  })
}
function ask(action: 'history' | 'translations') {
  resetFile()
  parts.value = []
  message.value = error.value = ''
  cleanup.value = action
  void reveal()
}
async function cancelRemoval() {
  const choice = cleanup.value
  cleanup.value = ''
  error.value = ''
  await nextTick()
  page.value?.querySelector<HTMLButtonElement>('[data-clear="' + choice + '"]')?.focus()
}
function remove() {
  void execute(async () => {
    if (cleanup.value === 'translations') await wipe('translations')
    if (cleanup.value === 'history') await clearHistory()
    cleanup.value = 'done'
  })
}
function manageTranslations() {
  selected.value = undefined
  sheet.value = 'translate'
}
</script>
<template>
  <Modal :title="t('设置', 'Settings')" :locked="working" @close="sheet = ''">
    <template #navigation>
      <div
        role="tablist"
        :aria-label="t('设置分类', 'Settings sections')"
        class="pref-nav"
        @keydown="move"
      >
        <button
          v-for="tab in tabs"
          :key="tab.id"
          :id="'pref-' + tab.id"
          role="tab"
          :aria-controls="'panel-' + tab.id"
          :aria-selected="sheet === tab.id"
          :aria-label="tab.name"
          :tabindex="sheet === tab.id ? 0 : -1"
          :data-first="sheet === tab.id ? '' : undefined"
          :disabled="working"
          @click="sheet = tab.id"
        >
          <span>{{ tab.name }}</span>
          <span>{{ tab.short }}</span>
        </button>
      </div>
    </template>
    <div class="pref-panels" ref="page">
      <div
        role="tabpanel"
        aria-labelledby="pref-settings"
        id="panel-settings"
        class="form-flow"
        v-show="sheet === 'settings'"
      >
        <section class="setting-group">
          <h3>{{ t('界面', 'Display') }}</h3>
          <label class="setting-line">
            {{ t('界面语言', 'Language') }}
            <select v-model="language">
              <option value="zh-CN">简体中文</option>
              <option value="en">English</option>
            </select>
          </label>
          <div class="setting-line">
            <span id="pref-theme">{{ t('外观', 'Appearance') }}</span>
            <div class="pref-options" role="radiogroup" aria-labelledby="pref-theme">
              <label
                v-for="(label, value) in {
                  system: t('跟随系统', 'System'),
                  light: t('浅色', 'Light'),
                  dark: t('深色', 'Dark'),
                }"
                :key="value"
              >
                <input type="radio" class="sr" name="pref-theme" v-model="theme" :value="value" />
                <span>{{ label }}</span>
              </label>
            </div>
          </div>
          <div class="setting-line">
            <span id="pref-scale">{{ t('界面字号', 'Text size') }}</span>
            <div class="pref-options" role="radiogroup" aria-labelledby="pref-scale">
              <label
                v-for="(label, value) in {
                  normal: t('标准', 'Default'),
                  large: t('大', 'Large'),
                  larger: t('更大', 'Larger'),
                }"
                :key="value"
              >
                <input type="radio" class="sr" name="pref-scale" v-model="textSize" :value="value" />
                <span>{{ label }}</span>
              </label>
            </div>
          </div>
        </section>
        <section class="setting-group">
          <h3>{{ t('论文阅读', 'Reading') }}</h3>
          <div class="setting-line">
            <span id="pref-type">{{ t('摘要字体', 'Abstract font') }}</span>
            <div class="pref-options" role="radiogroup" aria-labelledby="pref-type">
              <label
                v-for="(label, value) in { sans: t('无衬线', 'Sans serif'), serif: t('衬线', 'Serif') }"
                :key="value"
              >
                <input type="radio" class="sr" name="pref-type" v-model="readingType" :value="value" />
                <span>{{ label }}</span>
              </label>
            </div>
          </div>
          <label class="setting-line">
            {{ t('正文字号', 'Reading size') }}
            <select v-model.number="readerSize">
              <option v-for="n in 10" :key="n" :value="14 + n">
                {{ 14 + n }}{{ n === 3 ? t(' · 标准', ' · Default') : '' }}
              </option>
            </select>
          </label>
          <label class="choice">
            <input v-model="shortcuts" type="checkbox" true-value="on" false-value="off" />
            {{ t('题名聚焦时启用 J、K 和 X 快捷键', 'Enable J, K and X on paper titles') }}
          </label>
        </section>
      </div>
      <div
        role="tabpanel"
        aria-labelledby="pref-backup"
        id="panel-backup"
        class="form-flow"
        v-show="sheet === 'backup'"
      >
        <section class="setting-group">
          <h3>{{ t('备份与恢复', 'Backup and restore') }}</h3>
          <p class="hint">
            {{
              t(
                '收藏 ' +
                  saved.length +
                  ' 篇 · 笔记 ' +
                  annotated.length +
                  ' 篇 · 最近阅读 ' +
                  recent.length +
                  ' 篇',
                saved.length +
                  ' saved · ' +
                  annotated.length +
                  ' with notes · ' +
                  recent.length +
                  ' recent',
              )
            }}
          </p>
          <p v-if="storageMode === 'closed'" class="notice">
            {{
              t(
                '本机存储已断开，无法备份或恢复资料。',
                'Storage disconnected. Backup and restore are unavailable.',
              )
            }}
          </p>
          <p v-else-if="!durable" class="notice">
            {{
              t(
                '仅导出此标签页的临时资料。其他标签页中的记录不受影响。',
                'Only temporary data in this tab is included. Other tabs are unaffected.',
              )
            }}
          </p>
          <p v-else-if="storageError" class="notice">
            {{
              t(
                '本机存储不可用或写入失败。请保留草稿并备份资料。',
                'Storage unavailable or failed. Keep drafts and back up your work.',
              )
            }}
          </p>
          <label class="choice">
            <input
              type="checkbox"
              v-model="include"
              :disabled="working || storageMode === 'closed'"
              @change="parts = []"
            />
            {{
              owner
                ? t('私人备份中包含已存译文', 'Include saved translations in backup')
                : t('私人备份中包含本机译文', 'Include saved translations in backup')
            }}
          </label>
          <p class="hint">
            {{
              t(
                '备份未加密，包含收藏、笔记、检索和阅读记录。只在本机处理，不含密钥、PDF 或服务任务。',
                'Unencrypted local file with bookmarks, notes and history. Excludes credentials, PDFs and service jobs.',
              )
            }}
          </p>
          <p v-if="pending && storageMode !== 'closed'" class="notice">
            {{
              t(
                '存在未提交的草稿，私人备份只包含已保存版本。',
                'Backup includes saved versions only. Some drafts are pending.',
              )
            }}
          </p>

          <div class="backup-actions row">
            <button
              class="button primary"
              :disabled="working || storageMode === 'closed'"
              @click="backup"
            >
              <Download />
              {{ t('导出私人备份', 'Export private backup') }}
            </button>
            <FilePicker
              v-if="durable"
              v-model="picked"
              :label="t('从备份恢复', 'Restore backup')"
              accept="application/json,.json"
              :disabled="working"
              @pick="prepare"
            />
            <button v-if="pending" class="button" @click="downloadDrafts">
              {{ t('单独下载草稿', 'Download drafts') }}
            </button>
          </div>
        </section>
        <div
          v-if="!cleanup && (working || rows || error || message || parts.length)"
          class="pref-feedback"
          tabindex="-1"
        >
          <p v-if="working" role="status">{{ t('正在处理本机资料…', 'Working with local data…') }}</p>
          <div v-if="parts.length" class="form-flow">
            <template v-if="unresolved">
              <p class="notice" role="status">
                {{
                  t(
                    '有 ' +
                      unresolved +
                      ' 项同步冲突待处理。备份只包含当前书库版本，未合并的修改仍留在本机。',
                    'Unresolved changes (' +
                      unresolved +
                      ') will stay on this device. The backup contains only the current library versions.',
                  )
                }}
              </p>
              <button class="button align-left" @click="sheet = 'account'">
                {{ t('查看待处理的修改', 'Review changes') }}
              </button>
            </template>
            <p v-if="parts.length > 1">
              {{
                t(
                  '内容较多，已拆为 ' + parts.length + ' 份，请分别下载。恢复时可按任意顺序逐份导入。',
                  'There are ' +
                    parts.length +
                    ' parts. Download each one. Restore each file in any order.',
                )
              }}
            </p>
            <button
              class="button align-left"
              v-for="(part, i) in parts"
              :key="i"
              @click="savePart(part, i)"
            >
              <Download />
              <template v-if="parts.length > 1">
                {{ t('下载', 'Download') }} {{ i + 1 }} / {{ parts.length }} ·
                {{ fileSize(part.size) }}
              </template>
              <template v-else>
                {{ t('仅下载当前书库版本', 'Download current library only') }}
              </template>
            </button>
          </div>

          <div v-if="rows" class="form-flow">
            <strong>{{ inventory }}</strong>
            <p>
              {{
                t(
                  '只添加新记录，已有资料保持不变。',
                  'Only new records will be added. Existing data will stay as it is.',
                )
              }}
            </p>
            <div class="row">
              <button
                class="button primary"
                :disabled="working || !durable || !rows.length"
                @click="restore"
              >
                {{ t('确认恢复', 'Restore now') }}
              </button>
              <button class="text" :disabled="working" @click="cancelRestore">
                {{ t('取消', 'Cancel') }}
              </button>
            </div>
          </div>

          <p class="error" role="alert" v-if="error">{{ error }}</p>
          <p role="status" v-if="message">{{ message }}</p>
        </div>
        <section class="setting-group private-data">
          <h3>{{ owner ? t('账号记录', 'Account history') : t('本机记录', 'Local history') }}</h3>
          <label class="choice">
            <input v-model="recordVisits" type="checkbox" true-value="enabled" false-value="disabled" />
            {{ t('记录最近的检索和阅读', 'Remember recent searches and reading') }}
          </label>
          <p v-if="cleanup === 'done'" class="pref-feedback" tabindex="-1" role="status">
            {{ t('已清除所选记录。', 'Selected data cleared.') }}
          </p>
          <div class="data-cleanup row" v-if="!cleanup || cleanup === 'done'">
            <button
              class="text"
              :disabled="working || storageMode === 'closed'"
              data-clear="history"
              @click="ask('history')"
            >
              {{ t('清除历史记录', 'Clear history') }}
            </button>
            <button
              class="text"
              :disabled="working || storageMode === 'closed'"
              data-clear="translations"
              @click="ask('translations')"
            >
              {{
                owner
                  ? t('删除书库译文', 'Delete saved translations')
                  : t('删除本机译文', 'Delete local translations')
              }}
            </button>
          </div>
          <div v-else class="pref-feedback" tabindex="-1">
            <p>
              {{
                cleanup === 'history'
                  ? t(
                      '清除检索历史、最近阅读和阅读位置。保留已存检索、收藏、已读标记和笔记。',
                      'Clear recent searches, visits and reading positions. Keep saved searches, bookmarks, read marks and notes.',
                    )
                  : t(
                      '删除书库中所有已存译文。服务上的文件和个人笔记不受影响。',
                      'Delete all saved translations in this library. Files on the service and notes will remain.',
                    )
              }}
            </p>
            <div class="row">
              <p v-if="owner" class="hint">
                {{
                  t('此操作会同步到同一账号的其他设备。', 'This change will sync to your other devices.')
                }}
              </p>
              <button class="button" :disabled="working" @click="cancelRemoval">
                {{ t('取消', 'Cancel') }}
              </button>
              <button
                class="text danger"
                :disabled="working || storageMode === 'closed'"
                @click="remove"
              >
                {{ t('确认清除', 'Confirm removal') }}
              </button>
            </div>
            <p v-if="error" class="error" role="alert">{{ error }}</p>
          </div>
        </section>
      </div>
      <div
        role="tabpanel"
        aria-labelledby="pref-offline"
        id="panel-offline"
        class="form-flow"
        v-show="sheet === 'offline'"
      >
        <Offline v-if="sheet === 'offline'" />
        <section class="setting-group">
          <button class="text align-left" @click="manageTranslations">
            <Languages />
            {{ t('翻译服务与任务', 'Translation service and jobs') }}
            <ArrowRight />
          </button>
          <p class="hint">
            {{
              cloudEnabled
                ? t(
                    '邮箱登录后可跨设备使用自己的模型与译稿，也可连接自托管服务。',
                    'Translate in the cloud with your account and your own model, or connect a self-hosted service.',
                  )
                : t(
                    '独立服务为可选项。只有主动连接才会访问。',
                    'Optional. This app contacts a service only when you connect.',
                  )
            }}
          </p>
          <a
            v-if="cloudEnabled"
            :href="repositoryUrl + '/tree/' + sourceRef + '/translation'"
            class="link align-left"
            target="_blank"
            rel="noopener noreferrer"
          >
            {{ t('翻译引擎源代码', 'Translation engine source') }} ↗
          </a>
        </section>
      </div>
    </div>
  </Modal>
</template>
