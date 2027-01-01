<script setup lang="ts">
import { computed, ref, onBeforeUnmount, watch } from 'vue'
import { Check, LoaderCircle, Plus, Trash2 } from '@lucide/vue'
import { t } from '../ui/preferences.ts'
import { apiBase, type CloudModel } from '../../../contracts/model.ts'
import { credential, hasKey, profiles, saveProfile, changeProfile, prefer } from './profiles.ts'
import { serviceIssue, syncProviders, testProfile } from './client.ts'

const emit = defineEmits<{ done: []; draft: [] }>()
const props = defineProps<{ initial: string }>()
const presets = [
  ['OpenAI', 'https://api.openai.com/v1'],
  ['OpenRouter', 'https://openrouter.ai/api/v1'],
  ['Vercel AI Gateway', 'https://ai-gateway.vercel.sh/v1'],
] as const
let editVersion = 0
const editing = ref(''),
  label = ref(''),
  base = ref(''),
  model = ref(''),
  key = ref(''),
  reasoning = ref(false),
  legacy = ref(false),
  plainJson = ref(false),
  remember = ref(true),
  makeDefault = ref(false),
  remove = ref(false)
const choices = ref<string[]>([])
const error = ref(''),
  note = ref(''),
  busy = ref<'test' | 'models' | 'save' | ''>('')
const active = computed(() => profiles.value.find((p) => p.id === editing.value))
const endpoint = computed(() => apiBase(base.value.trim()))
const existing = computed(
  () => active.value && hasKey.value.has(active.value.id) && endpoint.value === active.value.base_url,
)
const preset = computed(() => presets.find((item) => item[1] === endpoint.value)?.[1] ?? '')
const life = new AbortController()
onBeforeUnmount(() => {
  life.abort()
  key.value = ''
})
function clear() {
  error.value = ''
  note.value = ''
  remove.value = false
}
watch(
  [base, key],
  () => {
    choices.value = []
  },
  { flush: 'sync' },
)
watch([base, model, key, reasoning, legacy, plainJson], clear, { flush: 'sync' })
watch(
  base,
  () => {
    key.value = ''
    remember.value = true
  },
  { flush: 'sync' },
)
function load(id: string) {
  editing.value = id
  const p = active.value
  editVersion = p?.version ?? 0
  base.value = p?.base_url ?? ''
  label.value = p?.label ?? ''
  model.value = p?.model ?? ''
  reasoning.value = p?.reasoning ?? false
  legacy.value = p?.legacy_max_tokens ?? false
  plainJson.value = p?.json_mode === false
  remember.value = p?.has_key ?? true
  // The server assigns the first default under the account lock. A profile
  // created in another tab while this form is open must keep its priority.
  makeDefault.value = p?.is_default ?? false
  key.value = ''
  choices.value = []
  clear()
}
load(props.initial)
function choose(url: string) {
  base.value = url
  model.value = ''
  label.value = ''
  reasoning.value = false
  legacy.value = false
  plainJson.value = false
}
const canCheck = computed(() => !busy.value && endpoint.value && (existing.value || key.value.trim()))
const fresh = 'm' + crypto.randomUUID().replaceAll('-', '')
function fields(list = false) {
  if (editVersion !== (active.value?.version ?? 0)) {
    error.value = t(
      '此配置已变更，请重新选择后再编辑。',
      'This profile changed. Reopen it before editing.',
    )
    key.value = ''
    return
  }
  const id = editing.value || fresh
  const name = model.value.trim()
  const url = endpoint.value
  if (!url) {
    error.value = t(
      '请输入以 https:// 开头的公开 API 基础地址，不含 /chat/completions、查询或密钥。',
      'Enter a public HTTPS API base, without /chat/completions, query or key.',
    )
    return
  }
  if (!list && (!name || name.length > 200)) {
    error.value = t('请输入提供方的模型 ID。', 'Enter a model ID.')
    return
  }
  const p: CloudModel = {
    id,
    model: name,
    base_url: url,
    reasoning: reasoning.value,
    legacy_max_tokens: legacy.value,
    json_mode: !plainJson.value,
  }
  const secret = key.value.trim() || (existing.value && active.value ? credential(active.value) : '')
  if (
    (!secret && remember.value && !existing.value) ||
    (secret &&
      (!/^[!-~]{8,8192}$/.test(secret) || [name, url, label.value].some((v) => v.includes(secret))))
  ) {
    error.value = t('请将有效密钥单独填入 API Key。', 'Enter a valid key in the API Key field only.')
    return
  }
  return { p, secret }
}
async function check(action: 'models' | 'test') {
  clear()
  try {
    const data = fields(action === 'models')
    if (!data) return
    busy.value = action
    const items = await testProfile(data.p, data.secret, action === 'models', life.signal)
    if (items) {
      choices.value = items
      note.value = items.length
        ? t('已获取模型，也可以手动输入。', 'Models loaded. You may also enter an ID.')
        : t('没有可列出的模型，请手动输入。', 'No models listed. Enter an ID manually.')
    } else
      note.value = t(
        '连接成功，已通过短题名翻译测试。',
        'Connected. A short title was translated successfully.',
      )
  } catch (e) {
    error.value =
      serviceIssue(e) +
      (action === 'models' ? t(' 仍可手动输入模型名。', ' You can still enter a model ID.') : '')
  } finally {
    busy.value = ''
  }
}
async function save() {
  if (busy.value) return
  try {
    const data = fields()
    if (!data) return
    const { p, secret } = data
    const name = label.value.trim() || new URL(p.base_url).hostname
    busy.value = 'save'
    await saveProfile(p, name, remember.value, makeDefault.value, secret, editVersion)
    prefer(p.id)
    syncProviders()
    key.value = ''
    emit('done')
  } catch (e) {
    error.value = serviceIssue(e)
  } finally {
    busy.value = ''
  }
}
async function forget(keyOnly = false) {
  const p = active.value
  if (!p || p.version !== editVersion) {
    error.value = t('请重新选择最新的配置。', 'Reopen the latest profile.')
    return
  }
  try {
    busy.value = 'save'
    await changeProfile(p, keyOnly ? 'clear' : 'delete')
    syncProviders()
    load(profiles.value[0]?.id ?? '')
    if (!profiles.value.length) emit('done')
    else
      note.value = keyOnly
        ? t('已清除此模型的密钥。', 'Model key cleared.')
        : t('配置已删除。', 'Profile deleted.')
  } catch (e) {
    error.value = serviceIssue(e)
  } finally {
    busy.value = ''
  }
}
</script>

<template>
  <form class="form-flow cloud-models" @input="emit('draft')" @submit.prevent="save">
    <fieldset :disabled="!!busy" class="form-flow">
      <div v-if="profiles.length" class="row profile-switch">
        <select
          :value="editing"
          :aria-label="t('常用配置', 'Saved profiles')"
          class="flex"
          @change="load(($event.target as HTMLSelectElement).value)"
        >
          <option v-if="!editing" value="">{{ t('新配置', 'New profile') }}</option>
          <option v-for="p in profiles" :value="p.id" :key="p.id">
            {{ p.is_default ? '★ ' : '' }}{{ p.label }} · {{ p.model }}
          </option>
        </select>
        <button :disabled="!editing" type="button" class="text" @click="load('')">
          <Plus />
          {{ t('新增', 'Add') }}
        </button>
      </div>
      <div class="input-pair">
        <label class="stack">
          {{ t('模型提供方', 'Provider') }}
          <select
            :aria-label="t('模型提供方', 'Provider')"
            :value="preset"
            @change="choose(($event.target as HTMLSelectElement).value)"
          >
            <option value="">{{ t('自定义兼容接口', 'Custom endpoint') }}</option>
            <option v-for="[name, url] in presets" :key="name" :value="url">{{ name }}</option>
          </select>
        </label>
        <label class="stack">
          {{ t('名称（可选）', 'Label (optional)') }}
          <input
            v-model="label"
            maxlength="64"
            :placeholder="t('如：论文精读', 'e.g. Paper review')"
            autocomplete="off"
          />
        </label>
      </div>
      <label class="stack">
        API Base URL
        <input
          type="url"
          v-model="base"
          required
          maxlength="512"
          autocapitalize="off"
          spellcheck="false"
          autocomplete="off"
          placeholder="https://api.example.com/v1"
        />
      </label>
      <p class="hint">
        {{
          t(
            '使用可信的 Chat Completions 接口，更改地址需重填密钥。',
            'Use a trusted Chat Completions endpoint. Changing the endpoint requires a new key.',
          )
        }}
      </p>
      <label class="stack">
        API Key
        <input
          type="password"
          v-model="key"
          maxlength="8192"
          spellcheck="false"
          autocomplete="off"
          :required="remember && !existing"
          :placeholder="
            existing
              ? t('已配置，留空保持不变', 'Configured. Leave blank to keep.')
              : t('仅输入此提供方的密钥', 'Key for this provider only')
          "
        />
      </label>
      <div class="model-input">
        <label class="stack">
          {{ t('模型 ID', 'Model ID') }}
          <input
            v-model="model"
            required
            maxlength="200"
            autocapitalize="off"
            autocomplete="off"
            spellcheck="false"
            :placeholder="t('手动输入或从列表选择', 'Type or select an ID')"
          />
        </label>

        <button type="button" class="button" :disabled="!canCheck" @click="check('models')">
          <LoaderCircle v-if="busy === 'models'" />
          {{ t('获取列表', 'List models') }}
        </button>
      </div>
      <select
        v-if="choices.length"
        :aria-label="t('可用模型', 'Available models')"
        @change="model = ($event.target as HTMLSelectElement).value"
      >
        <option value="">{{ t('选择可用模型', 'Select a model') }}</option>
        <option v-for="m in choices" :key="m" :value="m">{{ m }}</option>
      </select>
      <div class="setting-group">
        <label class="choice">
          <input type="checkbox" v-model="remember" />
          {{ t('加密保存到账号，跨设备使用', 'Encrypt and save to my account') }}
        </label>
        <p class="hint">
          {{
            remember
              ? t(
                  '保存后仅显示密钥状态。可随时替换或清除，密钥不进入资料备份。',
                  'Saved keys can be replaced or cleared. They stay out of backups.',
                )
              : t(
                  '仅用于下一次提交。任务执行期间加密暂存，结束即清除。只保存模型参数。',
                  'For the next submission only. The encrypted job key is erased when the job ends. Only model settings are saved.',
                )
          }}
        </p>
        <p class="notice" v-if="active?.has_key && !remember">
          {{
            t('保存后会清除此配置的已托管密钥。', 'Saving will remove the stored key from this profile.')
          }}
        </p>
        <label v-if="profiles.length && !active?.is_default" class="choice">
          <input v-model="makeDefault" type="checkbox" />
          {{ t('设为账号默认模型', 'Use as account default') }}
        </label>
      </div>
      <details class="budget">
        <summary>{{ t('兼容性设置', 'Compatibility') }}</summary>
        <label class="choice">
          <input type="checkbox" v-model="reasoning" />
          {{ t('模型支持按任务调整 reasoning_effort', 'Model supports per-task reasoning_effort') }}
        </label>
        <label class="choice">
          <input type="checkbox" v-model="legacy" />
          {{
            t(
              '使用 max_tokens 代替 max_completion_tokens',
              'Use max_tokens instead of max_completion_tokens',
            )
          }}
        </label>
        <label class="choice">
          <input type="checkbox" v-model="plainJson" />
          {{
            t(
              '不发送 response_format，仍检查 JSON 结果',
              'Omit response_format while validating JSON replies',
            )
          }}
        </label>
      </details>
      <p class="hint">
        {{
          t(
            '测试将发送一条示例题名，可能计费。保存配置不会调用模型。',
            'Testing sends a sample title and may incur charges. Saving makes no model call.',
          )
        }}
      </p>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <p v-else-if="note || busy" class="hint" role="status">
        {{ busy ? t('正在连接…', 'Connecting…') : note }}
      </p>
      <div class="row">
        <button
          type="button"
          class="button"
          :disabled="!canCheck || !model.trim()"
          @click="check('test')"
        >
          {{ t('测试连接', 'Test connection') }}
        </button>
        <button type="submit" class="button primary grow">
          <Check />
          {{ t('保存并使用', 'Save and use') }}
        </button>
      </div>
      <div v-if="active" class="row">
        <button v-if="hasKey.has(active.id)" type="button" class="link" @click="forget(true)">
          {{ t('清除密钥', 'Clear key') }}
        </button>
        <button type="button" class="text danger grow" @click="remove ? forget() : (remove = true)">
          <Trash2 />
          {{ remove ? t('确认删除', 'Confirm deletion') : t('删除配置', 'Delete profile') }}
        </button>
      </div>
    </fieldset>
  </form>
</template>
