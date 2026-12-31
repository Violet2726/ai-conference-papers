<script setup lang="ts">
import type { Paper } from '../../../contracts/catalog.ts'
import type { Translation } from '../../../contracts/library.ts'
import { reasonText } from '../translation/status.ts'
import PaperText from '../ui/PaperText.vue'
import { t, small } from '../ui/preferences.ts'
import AbstractSource from './AbstractSource.vue'
defineProps<{ paper: Paper; translated: boolean; entry: Translation | undefined }>()
</script>
<template>
  <template v-if="paper.abstract">
    <template v-if="translated && entry">
      <p class="compare-translation-title" lang="zh-CN"><PaperText :text="entry.title" math /></p>
      <p v-for="(hint, i) in entry.signals" :key="i" class="hint">{{ reasonText(hint) }}</p>
      <p class="comparison-value" lang="zh-CN"><PaperText :text="entry.abstract" math /></p>
      <small class="attribution">{{ t('机器译文', 'Machine translation') }} · {{ entry.model }}</small>
    </template>
    <template v-else>
      <p v-if="translated" class="hint">
        {{ t('原文 · 本机暂无对应译文', 'Original · No matching translation on this device') }}
      </p>
      <p class="comparison-value" lang="en"><PaperText :text="paper.abstract" math links /></p>
    </template>
    <AbstractSource :paper="paper" />
  </template>
  <p v-else-if="small" class="hint">
    {{ t('此目录未收录摘要，请核对原文。', 'Abstract unavailable. Check the source.') }}
  </p>
  <a v-else :href="paper.url" target="_blank" rel="noreferrer">
    {{ t('在来源页核对', 'Check source') }}
  </a>
</template>
