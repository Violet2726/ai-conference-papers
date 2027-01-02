<script setup lang="ts">
import { ref, watch } from 'vue'
import type { RecordValue } from '../../../contracts/library.ts'
import type { Resolution } from '../library/exchange.ts'
import { CloudCheck, CloudOff, RefreshCw, LogOut, Languages, UserRound } from '@lucide/vue'
import { discardAccountCache, libraryAccess } from '../library/database.ts'
import { t, language, download } from '../ui/preferences.ts'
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
  confirmedRevision,
  syncReset,
  syncFailed,
  syncing,
  offline,
  conflicts,
  pendingCount,
  lastSync,
  importAnonymous,
  resolveConflict,
  type Dispute,
} from '../library/sync.ts'
import { pending } from '../library/notes.ts'
import { selected, sheet } from '../workspace.ts'
import Modal from '../ui/Modal.vue'
import Login from './Login.vue'
import ConflictReview from './ConflictReview.vue'
const newer = ref(new Map<string, RecordValue>())
function choose(item: Dispute, action: Resolution) {
  return run(async () => {
    const value = await resolveConflict(item, action)
    if (value === undefined) newer.value.delete(item.mutation)
    else newer.value.set(item.mutation, value)
  })
}
const confirming = ref<'everywhere' | 'erase' | ''>('')
const erasureCode = ref('')
let requestedAtRevision: number | undefined
const importing = ref(false)
const retentionChoice = ref(account.value?.preferences?.retain === true)
const updatingRetention = ref(false)
watch(
  () => account.value?.preferences?.retain,
  (v) => {
    if (!updatingRetention.value) retentionChoice.value = v === true
  },
)
const busy = ref(false),
  note = ref(''),
  error = ref(''),
  name = ref(account.value?.name ?? ''),
  confirmImport = ref(false)
watch(lastSync, () => {
  if (!importing.value || pendingCount.value || conflicts.value.length) return
  importing.value = false
  error.value = ''
  note.value = t('导入资料已同步到账号。', 'The imported records are now synced.')
})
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
    if (e instanceof Error && e.message === 'DISPUTE_CHANGED') {
      error.value = t(
        '其他窗口已处理这条冲突，已刷新书库。',
        'Another window updated this conflict. The list has been refreshed.',
      )
      return
    }
    if (e instanceof Error && e.message === 'LIBRARY_BUSY') {
      error.value = t(
        '其他窗口可能还有未保存的编辑。请先保存并同步所有更改。',
        'Another tab may have unsaved edits. Save and sync all changes first.',
      )
      return
    }
    if (e instanceof Error && e.message === 'LIBRARY_CHANGED') {
      cancelConfirmation()
      error.value = t(
        '书库已更新，账号未删除。请核对新内容后重新获取验证码。',
        'The library changed. Your account is intact. Review the changes and request a new code.',
      )
      return
    }
    if (e instanceof Error && e.message === 'INVALID_CODE') {
      error.value = t('验证码错误或已过期，请重新获取。', 'Check the code or request another.')
      return
    }
    if (e instanceof Error && e.message === 'CLOUD_BUSY') {
      error.value = t('请先完成或取消正在处理的任务。', 'Finish or cancel active translations first.')
      return
    }
    if (e instanceof Error && e.message === 'IMPORT_PENDING') {
      confirmImport.value = false
      importing.value = true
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
function saveRetention() {
  const retain = retentionChoice.value
  const prior = account.value
  if (!prior) return
  updatingRetention.value = true
  void run(async () => {
    account.value = await accountCall<Account>('preferences', {
      retain,
      base: prior.preferences?.retain === true,
      revision: prior.preference_revision ?? 0,
    })
    invalidate()
    note.value = t('译稿保存偏好已更新', 'PDF retention preference updated')
  }).finally(() => {
    updatingRetention.value = false
    retentionChoice.value = account.value?.preferences?.retain === true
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
async function ensureSynced() {
  await syncNow()
  if (
    offline.value ||
    expired.value ||
    syncReset.value ||
    pending.value ||
    pendingCount.value ||
    conflicts.value.length
  ) {
    error.value = t(
      '请先同步待提交的更改并处理冲突。',
      'Sync pending changes and resolve conflicts first.',
    )
    return false
  }
  return true
}
function exportAccount() {
  void run(async () => {
    if (!(await ensureSynced())) return
    const file = await accountCall<Blob>('export', undefined, 'GET', AbortSignal.timeout(180000))
    download(file, 'papers-account-' + new Date().toISOString().slice(0, 10) + '.json')
    note.value = t(
      '账号资料已导出，PDF 可从任务记录下载。',
      'Export ready. Download PDFs from job history.',
    )
  })
}
function cancelConfirmation() {
  requestedAtRevision = undefined
  confirming.value = ''
  erasureCode.value = ''
}
function confirmDelete() {
  void run(async () => {
    if (!account.value || !(await ensureSynced())) return
    requestedAtRevision = await confirmedRevision()
    await accountCall('code', { email: account.value.email })
    erasureCode.value = ''
    confirming.value = 'erase'
  })
}
function erase() {
  void run(async () => {
    if (!account.value || !(await ensureSynced())) return
    await libraryAccess('exclusive', async () => {
      const revision = await confirmedRevision()
      if (revision !== requestedAtRevision) throw new Error('LIBRARY_CHANGED')
      await accountCall('erase', { code: erasureCode.value, revision })
      cancelConfirmation()
      const cleared = await discardAccountCache()
      switchOwner(undefined, cleared ? '' : 'cleanup')
    })
  })
}
function logout(all = false) {
  void run(async () => {
    if (!expired.value) {
      if (!(await ensureSynced())) return
      await accountCall(all ? 'sessions' : 'session', undefined, 'DELETE')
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
          <p v-if="account">{{ account.email }}</p>
          <p v-else-if="offline">{{ t('正在使用本机资料', 'Using data on this device') }}</p>
          <p v-else>{{ t('正在载入账号…', 'Loading account…') }}</p>
        </div>
      </section>
      <form v-if="account" class="setting-group" @submit.prevent="save">
        <label class="stack">
          {{ t('昵称', 'Display name') }}
          <input maxlength="80" autocomplete="nickname" v-model="name" :disabled="busy" />
        </label>
        <button type="submit" v-if="name !== account.name" class="button align-left" :disabled="busy">
          {{ t('保存昵称', 'Save name') }}
        </button>
      </form>
      <section class="setting-group">
        <div class="row">
          <CloudOff v-if="offline" />
          <CloudCheck v-else />
          <strong role="status">
            {{
              syncReset
                ? t('云端书库版本早于本机', 'Cloud library is behind this device')
                : syncFailed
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
          <button class="text grow" :disabled="syncing || busy" @click="syncNow(true)">
            <RefreshCw />
            {{ t('立即同步', 'Sync now') }}
          </button>
        </div>
        <p v-if="syncReset" class="hint">
          {{
            t(
              '已暂停自动同步。请备份本机资料，核对云端版本后再同步。',
              'Automatic sync paused. Back up this device and check the cloud version before syncing again.',
            )
          }}
        </p>
        <p v-if="lastSync" class="hint">
          {{ t('上次同步 ', 'Last synced ') }}{{ new Date(lastSync).toLocaleString(language) }}
        </p>
        <p v-if="!syncReset" class="hint">
          {{
            t(
              '收藏、标签、笔记、阅读位置、检索记录和保存的摘要译文会自动同步。离线修改留在本设备，联网后提交。',
              'Bookmarks, tags, notes, reading positions, searches and saved abstracts sync automatically. Offline edits are queued on this device.',
            )
          }}
        </p>
        <button
          v-if="syncReset || offline"
          class="text align-left"
          :disabled="busy"
          @click="sheet = 'backup'"
        >
          {{ t('备份本机资料', 'Back up this device') }}
        </button>
        <ConflictReview
          v-for="item in conflicts"
          :key="item.mutation"
          :item="item"
          :latest="newer.get(item.mutation)"
          :busy="busy"
          @choose="choose(item, $event)"
        />
        <label v-if="account" class="choice">
          <input type="checkbox" v-model="retentionChoice" :disabled="busy" @change="saveRetention" />
          {{ t('默认长期保存新 PDF 译稿', 'Keep new PDF translations by default') }}
        </label>
        <p v-if="account" class="hint">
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
        <button v-if="account" class="text align-left" @click="confirmImport = !confirmImport">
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
      <details v-if="account" class="account-actions">
        <summary>{{ t('导出资料与账号管理', 'Export and account controls') }}</summary>
        <div class="form-flow">
          <p class="hint">
            {{
              t(
                '导出账号资料、阅读记录、模型设置、任务与文件清单。API Key 不会导出，PDF 请从任务记录下载。',
                'Export your profile, library, model settings, jobs and file list. Keys are excluded. Download PDFs from history.',
              )
            }}
          </p>
          <button class="button" :disabled="busy || pending" @click="exportAccount">
            {{ t('导出账号资料', 'Export account data') }}
          </button>
          <template v-if="!confirming">
            <button
              class="text align-left"
              :disabled="busy || pending"
              @click="confirming = 'everywhere'"
            >
              {{ t('退出所有设备', 'Sign out everywhere') }}
            </button>
            <button class="text danger align-left" :disabled="busy || pending" @click="confirmDelete">
              {{ t('获取验证码并删除账号数据', 'Request code to erase account data') }}
            </button>
          </template>
          <template v-else-if="confirming === 'everywhere'">
            <p>
              {{
                t(
                  '包含当前设备。正在翻译的任务会继续执行。',
                  'This includes this device. Running jobs will continue.',
                )
              }}
            </p>
            <button class="button" :disabled="busy || pending" @click="logout(true)">
              {{ t('确认退出所有设备', 'Confirm sign-out everywhere') }}
            </button>
          </template>
          <template v-else>
            <p class="error">
              {{
                t(
                  '永久删除本站的个人资料、书库、模型与密钥和任务。私有文件将从存储中清除，其他设备可能仍有离线副本。登录服务保留邮箱身份。此操作无法撤销。',
                  'Permanently delete your profile, library, models, keys and jobs. Private files will be removed from storage. Other devices may keep offline copies. The sign-in provider retains your email identity. This cannot be undone.',
                )
              }}
            </p>
            <label class="stack">
              {{ t('输入邮箱收到的 6 位验证码', 'Enter the 6-digit code sent by email') }}
              <input
                type="text"
                inputmode="numeric"
                maxlength="6"
                autocomplete="one-time-code"
                v-model="erasureCode"
              />
            </label>
            <button
              class="button danger"
              :disabled="busy || pending || !/^\d{6}$/.test(erasureCode)"
              @click="erase"
            >
              {{ t('永久删除账号数据', 'Permanently delete account data') }}
            </button>
          </template>
          <button v-if="confirming" class="text" :disabled="busy" @click="cancelConfirmation">
            {{ t('取消', 'Cancel') }}
          </button>
        </div>
      </details>
      <p v-if="note" role="status">{{ note }}</p>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
    </div>
    <template v-if="owner" #actions>
      <button class="text" :disabled="busy || pending" @click="logout()">
        <LogOut />
        {{ t('退出账号', 'Sign out') }}
      </button>
    </template>
  </Modal>
</template>
<style scoped>
.account-actions summary {
  min-height: 40px;
  cursor: pointer;
  font-weight: 600;
}
.account-actions .form-flow {
  padding-top: 10px;
}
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
</style>
