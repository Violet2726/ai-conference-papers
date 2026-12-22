<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { Download } from '@lucide/vue'
import { t } from '../ui/preferences.ts'
import { sheet, info } from '../workspace.ts'
import {
  supported,
  inspectLocal,
  state,
  install,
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
const mb = (v: number) => (v / 1048576).toFixed(1) + ' MB'
onMounted(inspectLocal)
function removeCopy() {
  ask.value = false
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
      <p class="hint">
        {{ t('保存整份公开目录与应用，约 ', 'Save the complete public catalog and app, about ')
        }}{{ mb(downloadSize)
        }}{{
          t(
            ' 数据，另加界面资源。离线版固定当前版本。浏览器可能回收空间，请另外备份个人资料。',
            ' of data plus the app. The offline version stays pinned. Browsers may evict data. Back up your personal library separately.',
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
                ? t('正在核验离线检索…', 'Checking offline search…')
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
        <p v-if="state === 'ready'" role="status">
          {{
            t(
              '离线目录已就绪。移除后再刷新可使用站点新版。',
              'Offline copy ready. Remove it and refresh to use an updated site.',
            )
          }}
        </p>
        <button class="button align-left" v-else @click="install(info!)">
          <Download />
          {{
            state === 'partial'
              ? t('继续下载', 'Resume download')
              : t('下载离线目录', 'Download offline catalog')
          }}
        </button>
        <button v-if="state !== 'fresh' && !ask" class="link danger align-left" @click="ask = true">
          {{ t('移除离线目录', 'Remove offline copy') }}
        </button>
        <template v-if="ask">
          <p class="hint">
            {{
              t(
                '仅移除可重新下载的目录和应用缓存，个人笔记、收藏与译文不受影响。',
                'Only the public catalog and app cache are removed. Your library stays intact.',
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
