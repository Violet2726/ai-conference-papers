<script setup lang="ts">
import { ref, watch } from 'vue'
import { CloudCheck, CloudOff, RefreshCw, LogOut, Languages, UserRound } from '@lucide/vue'
import { t, language } from '../ui/preferences.ts'
import {
  owner,
  account,
  expired,
  accountCall,
  switchOwner,
  invalidate,
  restoreAccount,
  type Account,
} from './session.ts'
import {
  syncNow,
  syncFailed,
  syncing,
  offline,
  conflicts,
  pendingCount,
  lastSync,
  importAnonymous,
  resolveConflict,
} from '../library/sync.ts'
import { pending } from '../library/notes.ts'
import { selected, sheet } from '../workspace.ts'
import Modal from '../ui/Modal.vue'
import Login from './Login.vue'
const busy = ref(false),
  note = ref(''),
  error = ref(''),
  name = ref(account.value?.name ?? ''),
  confirmImport = ref(false)
watch(account, (user, old) => {
  if (user && (!old || name.value === old.name)) name.value = user.name
})
async function run(action: () => Promise<void>) {
  if (busy.value) return
  note.value = error.value = ''
  busy.value = true
  try {
    await action()
  } catch (e) {
    if (e instanceof Error && e.message === 'IMPORT_PENDING') {
      error.value = t(
        '资料已写入本机，账号同步尚未完成。联网后会继续，请检查同步状态。',
        'Saved on this device. Account import is pending. Check sync and any conflicts.',
      )
      return
    }
    if (e instanceof Error && e.message === 'PREFERENCES_CHANGED') {
      await restoreAccount().catch(() => {})
      error.value = t(
        '其他设备刚刚更改了偏好，请核对后再保存。',
        'Another device updated the preferences. Review the latest settings.',
      )
      return
    }
    error.value = t('未完成，请检查网络后再试。', 'Unable to complete. Check your connection and retry.')
  } finally {
    busy.value = false
  }
}
function saveRetention(event: Event) {
  const input = event.target as HTMLInputElement
  const retain = input.checked
  input.checked = !retain
  void run(async () => {
    account.value = await accountCall<Account>('preferences', {
      retain,
      revision: account.value?.preference_revision ?? 0,
    })
    invalidate()
    note.value = t('译稿保存偏好已更新', 'PDF retention preference updated')
  })
}
function save() {
  void run(async () => {
    account.value = await accountCall<Account>('profile', { name: name.value })
    invalidate()
    note.value = t('个人资料已保存', 'Profile saved')
  })
}
function bring() {
  void run(async () => {
    const { added, skipped } = await importAnonymous()
    confirmImport.value = false
    note.value = t(
      '已导入 ' + added + ' 条，跳过已有的 ' + skipped + ' 条。',
      'Imported ' + added + ' records. Kept ' + skipped + ' existing records.',
    )
  })
}
function logout() {
  void run(async () => {
    if (!expired.value) {
      await syncNow()
      if (offline.value || pendingCount.value || conflicts.value.length) {
        error.value = t(
          '请先同步待提交的更改并处理冲突。',
          'Sync pending changes and resolve conflicts first.',
        )
        return
      }
      await accountCall('session', undefined, 'DELETE')
    }
    switchOwner()
  })
}
function openTranslation() {
  selected.value = undefined
  sheet.value = 'translate'
}
</script>
<template>
  <Modal :title="t('我的账号', 'My account')" :locked="busy" @close="sheet = ''">
    <Login v-if="!owner || expired" />
    <div v-else class="form-flow">
      <section class="account-head">
        <UserRound />
        <div>
          <h3>{{ account?.name || t('个人书库', 'Personal library') }}</h3>
          <p>{{ account?.email || t('正在载入账号…', 'Loading account…') }}</p>
        </div>
      </section>
      <form class="setting-group" @submit.prevent="save">
        <label class="stack">
          {{ t('昵称', 'Display name') }}
          <input maxlength="80" autocomplete="nickname" v-model="name" :disabled="busy || !account" />
        </label>
        <button
          type="submit"
          v-if="account && name !== account.name"
          class="button align-left"
          :disabled="busy"
        >
          {{ t('保存昵称', 'Save name') }}
        </button>
      </form>
      <section class="setting-group">
        <div class="row">
          <CloudOff v-if="offline" />
          <CloudCheck v-else />
          <strong role="status">
            {{
              syncFailed
                ? t('同步失败，已保留本机变更', 'Sync failed. Changes kept on this device.')
                : offline
                  ? t('等待联网同步', 'Waiting for connection')
                  : syncing
                    ? t('同步中…', 'Syncing…')
                    : conflicts.length
                      ? t('有冲突待处理', 'Changes need review')
                      : pendingCount
                        ? t('等待上传', 'Pending changes')
                        : lastSync
                          ? t('已同步', 'Synced')
                          : t('正在连接', 'Connecting')
            }}
          </strong>
          <button class="text grow" :disabled="syncing || busy" @click="syncNow">
            <RefreshCw />
            {{ t('立即同步', 'Sync now') }}
          </button>
        </div>
        <p v-if="lastSync" class="hint">
          {{ t('上次同步 ', 'Last synced ') }}{{ new Date(lastSync).toLocaleString(language) }}
        </p>
        <p class="hint">
          {{
            t(
              '收藏、标签、笔记、阅读位置、检索记录和保存的摘要译文会自动同步。离线修改留在本设备，联网后提交。',
              'Bookmarks, tags, notes, reading positions, searches and saved abstracts sync automatically. Offline edits are queued on this device.',
            )
          }}
        </p>
        <div class="notice" v-for="item in conflicts" :key="item.mutation">
          <strong>{{ t('同时编辑了同一条记录', 'Conflicting edits') }} · {{ item.key }}</strong>
          <p>{{ t('本机', 'This device') }}</p>
          <pre>{{ item.value?.note ?? item.value ?? t('已删除', 'Deleted') }}</pre>
          <p>{{ t('云端', 'Cloud') }}</p>
          <pre>{{ item.remote?.note ?? item.remote ?? t('已删除', 'Deleted') }}</pre>
          <div class="row">
            <button class="button" @click="run(() => resolveConflict(item, false))">
              {{ t('保留云端版本', 'Keep cloud') }}
            </button>
            <button class="button" @click="run(() => resolveConflict(item, true))">
              {{ t('使用本机版本', 'Use local') }}
            </button>
          </div>
        </div>
        <label class="choice">
          <input
            type="checkbox"
            :checked="account?.preferences?.retain === true"
            :disabled="busy || !account"
            @change="saveRetention"
          />
          {{ t('默认长期保存新 PDF 译稿', 'Keep new PDF translations by default') }}
        </label>
        <p class="hint">
          {{
            t(
              '可在提交时单独更改。不长期保存的文件可用 7 天，任务记录始终保留。',
              'Override this per job. Temporary files last seven days. History stays available.',
            )
          }}
        </p>
        <button class="button" :disabled="busy" @click="openTranslation">
          <Languages />
          {{ t('模型、翻译与任务', 'Models and translations') }}
        </button>
        <button class="text align-left" @click="confirmImport = !confirmImport">
          {{ t('导入此设备的匿名资料', 'Import guest records') }}
        </button>
        <template v-if="confirmImport">
          <p class="hint">
            {{
              t(
                '将本机未登录时的清单、笔记、历史与已存译文复制到此账号。已有记录不会被替换。',
                'Copy guest bookmarks, notes, history and translations to this account. Existing records will be kept.',
              )
            }}
          </p>
          <button class="button" :disabled="busy" @click="bring">{{ t('确认导入', 'Import') }}</button>
        </template>
      </section>
      <p v-if="note" role="status">{{ note }}</p>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
    </div>
    <template v-if="owner" #actions>
      <button class="text" :disabled="busy || pending" @click="logout">
        <LogOut />
        {{ t('退出账号', 'Sign out') }}
      </button>
    </template>
  </Modal>
</template>
<style scoped>
.account-head {
  display: flex;
  align-items: center;
  gap: 14px;
  overflow-wrap: anywhere;
}
.account-head svg {
  width: 44px;
  height: 44px;
  padding: 10px;
  color: var(--key);
  background: var(--tint);
  border-radius: 50%;
  flex-shrink: 0;
}
.account-head p {
  font-size: var(--label);
  color: var(--dim);
}
pre {
  white-space: pre-wrap;
  max-height: 10rem;
  overflow: auto;
  background: var(--paper);
  padding: 8px;
  font: inherit;
}
</style>
