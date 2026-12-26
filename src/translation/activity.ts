import { computed, shallowRef, watch } from 'vue'
import { connection, fetchTask } from './client.ts'
import { ongoing, type Task } from './contract.ts'
import { statusOf } from './status.ts'
import { t } from '../ui/preferences.ts'

// Follow the last running job opened in this tab. Keep a completion reached
// outside the dialog until the researcher has opened it. History owns the rest.
export const activity = shallowRef<Task>()
export const interrupted = shallowRef<unknown>()
export const activityLabel = computed(() => {
  const item = activity.value
  if (!item) return ''
  if (interrupted.value) return t('核对进度', 'Check status')
  if (item.status === 'queued') return t('等待翻译', 'Queued')
  if (item.status === 'running')
    return t('翻译 ', 'Translating ') + Math.floor(item.progress.percent) + '%'
  return statusOf(item)
})

// Announce a background outcome once. Polling percentages stay on the control.
export const activityNotice = computed(() =>
  activity.value && (interrupted.value || !ongoing(activity.value)) ? activityLabel.value : '',
)
export function activityFor(id?: string) {
  const item = activity.value
  if (!id || id === (item?.source.reader_paper_id ?? item?.source.paper_id)) return item
}
let pending: AbortController | undefined
let timer: ReturnType<typeof setTimeout> | undefined
function stop() {
  clearTimeout(timer)
  document.removeEventListener('visibilitychange', visibility)
  pending?.abort()
  pending = undefined
}
function visibility() {
  if (!document.hidden) void checkProgress()
}
export function follow(item?: Task) {
  stop()
  activity.value = item
  interrupted.value = undefined
  if (!item || !ongoing(item)) return
  document.addEventListener('visibilitychange', visibility)
  timer = setTimeout(visibility, 2500)
}
export async function checkProgress() {
  const job = activity.value
  if (!job) return
  stop()
  const request = new AbortController()
  pending = request
  try {
    const item = await fetchTask(job.id, request.signal)
    if (!request.signal.aborted) follow(item)
  } catch (e) {
    if (!request.signal.aborted) interrupted.value = e
  }
}
watch(connection, () => follow(), { flush: 'sync' })
