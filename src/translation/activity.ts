import { computed, shallowRef, watch } from 'vue'
import { connection, fetchTask, canResumeProgress } from './client.ts'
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
const interval = 2500
let delay = interval
let pending: AbortController | undefined
let timer: ReturnType<typeof setTimeout> | undefined
function stop() {
  clearTimeout(timer)
  document.removeEventListener('visibilitychange', visibility)
  window.removeEventListener('online', visibility)
  pending?.abort()
  pending = undefined
}
function visibility() {
  if (!document.hidden) void checkProgress()
}
function schedule() {
  document.addEventListener('visibilitychange', visibility)
  if (interrupted.value) window.addEventListener('online', visibility)
  timer = setTimeout(visibility, delay)
}
export function follow(item?: Task) {
  stop()
  activity.value = item
  interrupted.value = undefined
  delay = interval
  if (item && ongoing(item)) schedule()
}
export async function checkProgress() {
  const job = activity.value
  if (!job || !ongoing(job)) return
  stop()
  const request = new AbortController()
  pending = request
  try {
    const item = await fetchTask(job.id, request.signal)
    if (!request.signal.aborted) follow(item)
  } catch (e) {
    if (request.signal.aborted) return
    interrupted.value = e
    if (canResumeProgress(e)) {
      delay = Math.min(delay * 2, 60000)
      schedule()
    }
  }
}
watch(connection, () => follow(), { flush: 'sync' })
