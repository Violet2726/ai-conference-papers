import { computed, shallowReactive, shallowRef, watch } from 'vue'
import { connection, fetchTask, canResumeProgress, cloudJobs, paperOf, listJobs } from './client.ts'
import { ongoing, type Task } from './contract.ts'
import { briefStatus } from './status.ts'
import { isId } from '../data/types.ts'
import { t } from '../ui/preferences.ts'

// Follow the last running job opened in this tab. Keep a completion reached
// outside the dialog until the researcher has opened it. History owns the rest.
export const activity = shallowRef<Task>()
export const interrupted = shallowRef<unknown>()
export const activityLabel = computed(() => {
  const item = activity.value
  if (!item) return ''
  if (interrupted.value) return t('核对进度', 'Check status')
  return briefStatus(item)
})

// Announce a background outcome once. Polling percentages stay on the control.
export const activityNotice = computed(() =>
  activity.value && (interrupted.value || !ongoing(activity.value)) ? activityLabel.value : '',
)
export function activityFor(id?: string) {
  const item = activity.value
  if (item && (!id || id === paperOf(item))) return item
  return cloudJobs.value.find((j) => ongoing(j) && (!id || id === paperOf(j)))
}
// Remember navigation only. Browsing papers never contacts the service.
export const openedPdfs = shallowReactive(new Map<string, string>())
export function pdfPaperId(task: Task) {
  if (task.kind !== 'pdf') return
  const { source } = task
  const id = source.type === 'paper' ? source.paper_id : source.reader_paper_id
  if (isId(id)) return id
}
export function forgetPdf(item: Task) {
  const paper = pdfPaperId(item)
  if (paper && openedPdfs.get(paper) === item.id) openedPdfs.delete(paper)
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
  delay = connection.value?.cloud && item?.kind === 'pdf' ? 8000 : interval
  if (item && ongoing(item)) schedule()
}
export async function checkProgress() {
  const job = activity.value
  if (!job || !ongoing(job)) return
  stop()
  const request = new AbortController()
  pending = request
  try {
    const others = cloudJobs.value.filter((j) => ongoing(j))
    const latest = others.length > 1 ? await listJobs(request.signal) : undefined
    const item = latest?.items.find((j) => j.id === job.id) ?? (await fetchTask(job.id, request.signal))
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
watch(
  connection,
  () => {
    follow()
    openedPdfs.clear()
  },
  { flush: 'sync' },
)

watch(cloudJobs, (items) => {
  const current = activity.value
  if (current && ongoing(current)) {
    const latest = items.find((j) => j.id === current.id)
    if (!latest && connection.value?.cloud) follow(items.find(ongoing))
    else if (latest && !ongoing(latest)) follow(latest)
    return
  }
  const next = items.find(ongoing)
  if (next) follow(next)
  else if (current && connection.value?.cloud && !items.some((j) => j.id === current.id)) follow()
})
