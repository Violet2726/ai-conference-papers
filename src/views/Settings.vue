<script setup lang="ts">
import { ref, shallowRef } from 'vue'
import { Download, Languages, ArrowRight } from '@lucide/vue'
import Modal from '../ui/Modal.vue'
import {
  language,
  t,
  shortcuts,
  theme,
  textSize,
  readingType,
  recordVisits,
  download,
  jsonFile,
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
import { byteLimit, validateBackup } from '../library/backup.ts'
import { pending, pendingDrafts } from '../library/notes.ts'
import { wipe } from '../library/database.ts'
import type { Batch } from '../library/database.ts'
import { sheet, selected } from '../workspace.ts'
import Offline from './Offline.vue'
const include = ref(false),
  working = ref(false)
const message = ref(''),
  error = ref(''),
  confirm = ref<'history' | 'translations' | ''>('')
const rows = shallowRef<Batch[]>()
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
  }
}
const parts = shallowRef<Blob[]>([])
function savePart(file: Blob, i: number) {
  const suffix = parts.value.length > 1 ? '-' + (i + 1) + '-of-' + parts.value.length : ''
  download(file, 'papers-private-' + new Date().toISOString().slice(0, 10) + suffix + '.json')
}
function backup() {
  void execute(async () => {
    parts.value = []
    const files = await makeBackup(include.value)
    if (files.length > 1) {
      parts.value = files
      return
    }
    savePart(files[0]!, 0)
    message.value = t(
      '已导出已保存的资料，请妥善保管私人文件。',
      'Backup exported. Keep the private file safe.',
    )
  })
}
function prepare(event: Event) {
  const el = event.target as HTMLInputElement
  const file = el.files?.[0]
  el.value = ''
  rows.value = undefined
  if (!file) return
  void execute(async () => {
    if (file.size > byteLimit) {
      error.value = t('备份超过 48 MB。', 'File exceeds 48 MB.')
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
    rows.value = undefined
    message.value = t(
      '已恢复 ' + (n - c.length) + ' 项，已存在的 ' + c.length + ' 项保持不变。',
      'Restored ' + (n - c.length) + ' items. Kept ' + c.length + ' existing items.',
    )
  })
}
function remove() {
  void execute(async () => {
    if (confirm.value === 'translations') await wipe('translations')
    if (confirm.value === 'history') await clearHistory()
    confirm.value = ''
    message.value = t('已清除所选记录。', 'Selected data cleared.')
  })
}
function manageTranslations() {
  selected.value = undefined
  sheet.value = 'translate'
}
</script>
<template>
  <Modal :title="t('设置', 'Settings')" :locked="working" @close="sheet = ''">
    <div class="form-flow">
      <section class="setting-group">
        <h3>{{ t('界面与阅读', 'Appearance and reading') }}</h3>
        <label class="setting-line">
          {{ t('界面语言', 'Language') }}
          <select v-model="language">
            <option value="zh-CN">简体中文</option>
            <option value="en">English</option>
          </select>
        </label>
        <label class="setting-line">
          {{ t('外观', 'Appearance') }}
          <select v-model="theme">
            <option value="system">{{ t('跟随系统', 'System') }}</option>
            <option value="light">{{ t('浅色', 'Light') }}</option>
            <option value="dark">{{ t('深色', 'Dark') }}</option>
          </select>
        </label>
        <label class="setting-line">
          {{ t('界面字号', 'Text size') }}
          <select v-model="textSize">
            <option value="normal">{{ t('标准', 'Default') }}</option>
            <option value="large">{{ t('大', 'Large') }}</option>
            <option value="larger">{{ t('更大', 'Larger') }}</option>
          </select>
        </label>
        <label class="setting-line">
          {{ t('摘要字体', 'Abstract type') }}
          <select v-model="readingType">
            <option value="sans">{{ t('无衬线', 'Sans serif') }}</option>
            <option value="serif">{{ t('衬线', 'Serif') }}</option>
          </select>
        </label>
        <label class="choice">
          <input v-model="shortcuts" type="checkbox" true-value="on" false-value="off" />
          {{ t('题名聚焦时启用 J、K 和 X 快捷键', 'Enable J, K and X on paper titles') }}
        </label>
      </section>
      <section class="setting-group">
        <h3>{{ t('本机资料', 'Your data') }}</h3>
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
        <p v-if="!durable || storageError" class="notice">
          {{
            t(
              '本机存储不可用或写入失败。请保留草稿并备份资料。',
              'Storage unavailable or failed. Keep drafts and back up your work.',
            )
          }}
        </p>
        <label class="choice">
          <input v-model="recordVisits" type="checkbox" true-value="enabled" false-value="disabled" />
          {{ t('记录最近的检索和阅读', 'Remember recent searches and reading') }}
        </label>
        <label class="choice">
          <input type="checkbox" v-model="include" :disabled="working" @change="parts = []" />
          {{ t('私人备份中包含本机译文', 'Include saved translations in backup') }}
        </label>
        <p class="hint">
          {{
            t(
              '私人文件包含笔记、收藏和历史记录，未加密。只在本机处理，不含令牌、模型密钥、文件或服务任务。',
              'Unencrypted private file containing notes, bookmarks and history. Processed locally. No tokens, credentials, PDF files or service jobs.',
            )
          }}
        </p>
        <p v-if="pending" class="notice">
          {{
            t(
              '存在未提交的草稿，私人备份只包含已保存版本。',
              'Backup includes saved versions only. Some drafts are pending.',
            )
          }}
        </p>
        <div class="row">
          <button class="button" :disabled="working" @click="backup">
            <Download />
            {{ t('导出私人备份', 'Export private backup') }}
          </button>
          <button
            v-if="pending"
            class="button"
            @click="download(jsonFile(pendingDrafts()), 'note-drafts.json')"
          >
            {{ t('单独下载草稿', 'Download drafts') }}
          </button>
        </div>
        <div v-if="parts.length" class="form-flow">
          <p>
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
            {{ t('下载', 'Download') }} {{ i + 1 }} / {{ parts.length }} ·
            {{ (part.size / 1048576).toFixed(2) }} MB
          </button>
        </div>
        <label class="stack" v-if="durable">
          {{ t('从备份恢复', 'Restore backup') }}
          <input type="file" accept="application/json,.json" :disabled="working" @change="prepare" />
        </label>
        <div v-if="rows" class="form-flow">
          <p>
            {{
              t(
                '找到 ' + rows.length + ' 项。恢复只添加新记录，不覆盖已有内容。',
                rows.length + ' items found. Only new items will be added.',
              )
            }}
          </p>
          <div class="row">
            <button class="button primary" :disabled="working || !rows.length" @click="restore">
              {{ t('确认恢复', 'Restore now') }}
            </button>
            <button class="text" @click="rows = undefined">{{ t('取消', 'Cancel') }}</button>
          </div>
        </div>
        <div v-if="!confirm" class="row">
          <button class="link danger" @click="confirm = 'history'">
            {{ t('清除历史记录', 'Clear history') }}
          </button>
          <button class="link danger" @click="confirm = 'translations'">
            {{ t('删除本机译文', 'Delete local translations') }}
          </button>
        </div>
        <div v-else class="form-flow">
          <p>
            {{
              confirm === 'history'
                ? t(
                    '清除检索历史、最近阅读和阅读位置。保留已存检索、收藏、已读标记和笔记。',
                    'Clear recent searches, visits and reading positions. Keep saved searches, bookmarks, read marks and notes.',
                  )
                : t(
                    '删除所有本机译文。服务上的文件和个人笔记不受影响。',
                    'Delete all local translations. Files on the service and notes will remain.',
                  )
            }}
          </p>
          <div class="row">
            <button class="button" @click="confirm = ''">{{ t('取消', 'Cancel') }}</button>
            <button class="text danger" :disabled="working" @click="remove">
              {{ t('确认清除', 'Confirm removal') }}
            </button>
          </div>
        </div>
        <p class="error" role="alert" v-if="error">{{ error }}</p>
        <p role="status" v-if="message">{{ message }}</p>
      </section>
      <Offline />
      <section class="setting-group">
        <button class="text align-left" @click="manageTranslations">
          <Languages />
          {{ t('翻译服务与任务', 'Translation service and jobs') }}
          <ArrowRight />
        </button>
        <p class="hint">
          {{
            t(
              '独立服务为可选项。只有主动连接才会访问。',
              'Optional. This app contacts a service only when you connect.',
            )
          }}
        </p>
      </section>
    </div>
  </Modal>
</template>
