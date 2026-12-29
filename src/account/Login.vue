<script setup lang="ts">
import { nextTick, ref, onBeforeUnmount } from 'vue'
import { ArrowRight, Mail, LoaderCircle } from '@lucide/vue'
import { t } from '../ui/preferences.ts'
import { pending } from '../library/notes.ts'
import { accountCall, switchOwner, type Account } from './session.ts'
const props = defineProps<{ backTo?: string; paperId?: string | undefined }>()
const email = ref(''),
  code = ref(''),
  sent = ref(false),
  busy = ref(false),
  error = ref(''),
  field = ref<HTMLInputElement>()
const life = new AbortController()
onBeforeUnmount(() => life.abort())
async function submit(resend = false) {
  if (busy.value || pending.value) return
  busy.value = true
  error.value = ''
  try {
    const address = email.value.trim().toLowerCase()
    if (!sent.value || resend) {
      await accountCall(
        'code',
        { email: address },
        'POST',
        AbortSignal.any([life.signal, AbortSignal.timeout(30000)]),
      )
      sent.value = true
      code.value = ''
    } else {
      const user = await accountCall<Account>(
        'verify',
        { email: address, code: code.value },
        'POST',
        AbortSignal.any([life.signal, AbortSignal.timeout(30000)]),
      )
      code.value = ''
      if (!life.signal.aborted) switchOwner(user.id, props.backTo ?? 'account', props.paperId)
    }
  } catch (e) {
    const reason = e instanceof Error ? e.message : ''
    error.value =
      reason === 'INVALID_CODE'
        ? t('验证码无效或已过期，请检查最新邮件。', 'Check the latest code. It may have expired.')
        : reason === 'OTP_RATE_LIMIT'
          ? t('验证码请求过于频繁，请稍后再试。', 'Too many attempts. Please wait and try again.')
          : reason === 'INVALID_EMAIL'
            ? t('请输入有效邮箱地址。', 'Enter a valid email address.')
            : reason === 'OTP_UNAVAILABLE'
              ? t(
                  '验证码未发送，请检查邮箱地址或稍后重试。',
                  'Email could not be sent. Check your address or try later.',
                )
              : t(
                  '暂时无法登录。请检查网络和浏览器站点存储权限。',
                  'Unable to sign in. Check your connection and site storage permissions.',
                )
  } finally {
    busy.value = false
    await nextTick()
    field.value?.focus()
  }
}
function changeEmail() {
  sent.value = false
  code.value = ''
  error.value = ''
}
</script>
<template>
  <form class="form-flow" @submit.prevent="submit()">
    <template v-if="!sent">
      <div class="login-intro">
        <Mail />
        <h3>{{ t('用邮箱登录', 'Sign in with email') }}</h3>
        <p>
          {{
            t(
              '同步收藏、笔记和阅读位置，在手机和电脑上使用同一套模型与译稿。',
              'Sync your library, notes, reading position, models and translations across devices.',
            )
          }}
        </p>
      </div>
      <label class="stack">
        {{ t('邮箱地址', 'Email address') }}
        <input
          type="email"
          name="email"
          inputmode="email"
          required
          data-first
          autocomplete="email"
          autocapitalize="off"
          spellcheck="false"
          maxlength="254"
          placeholder="name@university.edu"
          v-model="email"
          :disabled="busy"
        />
      </label>
    </template>
    <template v-else>
      <p>
        {{ t('验证码有效期为 3 分钟，已发送至 ', 'Your code is valid for 3 minutes. Check ') }}
        <strong>{{ email }}</strong>
      </p>
      <label class="stack">
        {{ t('6 位验证码', '6-digit code') }}
        <input
          ref="field"
          type="text"
          name="code"
          inputmode="numeric"
          pattern="[0-9]{6}"
          maxlength="6"
          autocomplete="one-time-code"
          required
          v-model="code"
          class="otp-input"
          :disabled="busy"
        />
      </label>
      <div class="row">
        <button type="button" class="link" :disabled="busy" @click="changeEmail">
          {{ t('更换邮箱', 'Change email') }}
        </button>
        <button type="button" class="link grow" :disabled="busy" @click="submit(true)">
          {{ t('重新发送', 'Resend code') }}
        </button>
      </div>
    </template>
    <p v-if="pending" class="hint">{{ t('请先保存正在编辑的笔记。', 'Save open notes first.') }}</p>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <button class="button primary" type="submit" :disabled="busy || pending">
      <LoaderCircle v-if="busy" />
      {{
        busy
          ? t('请稍候…', 'Please wait…')
          : sent
            ? t('验证并登录', 'Verify and sign in')
            : t('发送验证码', 'Send code')
      }}
      <ArrowRight v-if="!busy" />
    </button>
    <p class="hint">
      {{
        t(
          '首次验证会自动创建账号。本机未登录时的资料会单独保留，可在登录后导入。',
          'Your first verification creates an account. Guest records stay separate until you import them.',
        )
      }}
    </p>
  </form>
</template>
<style scoped>
.login-intro {
  display: grid;
  gap: 8px;
}
.login-intro svg {
  width: 2.25rem;
  height: 2.25rem;
  padding: 7px;
  color: var(--key);
  background: var(--tint);
  border-radius: 10px;
}
.login-intro h3 {
  font-size: 1.22rem;
}
.login-intro p {
  color: var(--dim);
  font-size: var(--label);
}
.otp-input {
  font-size: 1.35rem;
  letter-spacing: 0.36em;
  font-variant-numeric: tabular-nums;
}
</style>
