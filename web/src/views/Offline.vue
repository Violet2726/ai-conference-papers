<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { Download } from '@lucide/vue'
import { t, papers } from '../ui/preferences.ts'
import { sheet, info } from '../workspace.ts'
import {
  supported,
  inspectLocal,
  sameSiteVersion,
  state,
  install,
  verify,
  verified,
  reload,
  pending,
  clearOffline,
  stop,
  downloadSize,
  current,
  total,
  progress,
  failure,
  failureText,
} from '../offline/catalog.ts'
const ask = ref(false)
const mb = (v: number) => (v / 1048576).toFixed(1) + ' MiB'
const version = ref<'checking' | 'same' | 'different' | 'unavailable'>()
let check: AbortController | undefined
async function compareVersion() {
  const job = new AbortController()
  check = job
  version.value = 'checking'
  try {
    const same = await sameSiteVersion(job.signal)
    if (!job.signal.aborted) version.value = same ? 'same' : 'different'
  } catch {
    if (!job.signal.aborted) version.value = 'unavailable'
  }
}
onMounted(inspectLocal)
onBeforeUnmount(() => check?.abort())
function reloadApp() {
  location.reload()
}
function start(checkOnly = false) {
  ask.value = false
  check?.abort()
  version.value = undefined
  if (checkOnly) void verify()
  else void install()
}
function removeCopy() {
  ask.value = false
  check?.abort()
  version.value = undefined
  void clearOffline()
}
</script>
<template>
  <section class="setting-group">
    <h3>{{ t('离线目录', 'Offline catalog') }}</h3>
    <p v-if="!supported" class="hint">
      {{
        t(
          '请在支持离线存储的浏览器中，通过 HTTPS 或本机地址打开正式构建。',
          'Open a production build over HTTPS or localhost in a browser with offline storage.',
        )
      }}
    </p>
    <template v-else>
      <p class="offline-meta">
        {{ papers(info!.records) }}{{ t('论文', '') }} · {{ t('目录 ', 'Catalog ') }}{{ mb(downloadSize)
        }}{{ t('，另加界面文件', ' plus app files') }}
      </p>
      <p class="hint">
        {{
          t(
            '浏览器可能回收空间，个人资料请另行备份。',
            'Browsers may reclaim space. Back up your library separately.',
          )
        }}
      </p>
      <template v-if="state === 'downloading' || state === 'checking'">
        <progress
          :value="total ? progress : undefined"
          max="100"
          :aria-label="t('下载进度', 'Download progress')"
        ></progress>
        <div class="row">
          <small>
            {{
              state === 'checking'
                ? progress < 100
                  ? t('正在核验本机文件… ', 'Verifying local files… ') + progress + '%'
                  : t('正在核验离线检索…', 'Checking offline search…')
                : total
                  ? mb(current) + ' / ' + mb(total) + ' · ' + progress + '%'
                  : t('正在读取离线文件清单…', 'Loading the list of offline files…')
            }}
          </small>
          <button v-if="state === 'downloading'" class="link grow" @click="stop">
            {{ t('暂停', 'Pause') }}
          </button>
        </div>
        <p class="hint">
          {{
            t('完成前请保持本页面打开，关闭设置不会中断。', 'Keep the tab open. You can close settings.')
          }}
        </p>
      </template>
      <p v-else-if="state === 'deleting'" class="hint">{{ t('正在移除…', 'Removing…') }}</p>
      <template v-else>
        <template v-if="state === 'ready'">
          <div class="row">
            <span role="status">{{ t('离线目录已就绪', 'Offline copy ready') }}</span>
            <button class="link" :disabled="version === 'checking'" @click="compareVersion">
              {{
                version === 'checking'
                  ? t('正在核对…', 'Checking…')
                  : t('核对站点版本', 'Check site version')
              }}
            </button>
          </div>
          <p v-if="version && version !== 'checking'" class="hint version-result" role="status">
            {{
              version === 'same'
                ? t('离线副本与站点版本一致。', 'Your offline copy matches the site.')
                : version === 'different'
                  ? t(
                      '站点版本已变化。更新会暂时占用额外空间，核验通过前可继续使用已安装版本。',
                      'The site has changed. Updating needs temporary storage. Your installed version remains available until verification finishes.',
                    )
                  : t(
                      '未能核对站点。请检查网络或本机服务。现有离线副本已保留。',
                      'Could not check the site. Check your connection or local server. Your offline copy is unchanged.',
                    )
            }}
          </p>
          <template v-if="reload">
            <p class="hint">
              {{
                t(
                  '当前标签页仍使用原版本，请在完成手头的工作后重新载入。',
                  'This tab still uses the earlier version. Finish your work before reloading.',
                )
              }}
            </p>
            <button class="button primary align-left" @click="reloadApp">
              {{ t('重新载入', 'Reload now') }}
            </button>
          </template>
          <template v-else-if="version === 'different' || pending">
            <button
              class="button primary align-left"
              :disabled="version === 'checking'"
              @click="start()"
            >
              <Download />
              {{ pending ? t('继续更新', 'Resume update') : t('更新离线目录', 'Update offline copy') }}
            </button>
          </template>
          <div v-if="!reload" class="row">
            <button class="link" :disabled="version === 'checking'" @click="start(true)">
              {{ t('核验本机文件', 'Verify local files') }}
            </button>
            <small v-if="verified" role="status">
              {{ t('文件和检索已通过核验', 'Files and search verified') }}
            </small>
          </div>
        </template>
        <template v-else>
          <p v-if="state === 'damaged'" role="status" class="hint">
            {{
              t(
                '离线文件缺失或损坏。连接站点后可修复，未损坏的文件将继续使用。',
                'Some offline files are missing or damaged. Reconnect to repair. Verified files will be reused.',
              )
            }}
          </p>
          <button class="button primary align-left" @click="start()">
            <Download />
            {{
              state === 'partial'
                ? t('继续下载', 'Resume download')
                : state === 'damaged'
                  ? t('修复离线目录', 'Repair offline copy')
                  : t('下载离线目录', 'Download offline catalog')
            }}
          </button>
        </template>
        <button v-if="state !== 'fresh' && !ask" class="link danger align-left" @click="ask = true">
          {{ t('移除离线目录', 'Remove offline copy') }}
        </button>
        <template v-if="ask">
          <p class="hint">
            {{
              t(
                '移除后需要连接站点才能重新打开。个人笔记、收藏与译文会保留。',
                'You will need access to the site to reopen it. Your notes, bookmarks and translations will stay on this device.',
              )
            }}
          </p>
          <div class="row">
            <button class="button" @click="ask = false">{{ t('取消', 'Cancel') }}</button>
            <button class="text danger" @click="removeCopy">
              {{ t('确认移除', 'Confirm removal') }}
            </button>
          </div>
        </template>
      </template>
      <p v-if="failure" class="error" role="alert">{{ failureText(failure) }}</p>
    </template>
    <button class="link align-left" @click="sheet = 'sources'">
      {{ t('查看目录版本与来源', 'Catalog and sources') }}
    </button>
  </section>
</template>
