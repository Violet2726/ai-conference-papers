import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import { listFilter, searchInput } from './ui/search.ts'
import { catalog } from './data/client.ts'
import { parseSearch, searchPath } from './data/exchange.ts'
import { queryFrom, emptyQuery } from '../../contracts/query.ts'
import { CatalogFailure, fail, isId, isObject } from '../../contracts/catalog.ts'
import type {
  CatalogInfo,
  Query,
  Poll,
  Page,
  Detail,
  Paper,
  Card,
  Hit,
  Review,
  Report,
} from '../../contracts/catalog.ts'
import {
  comparing,
  initLibrary,
  items,
  rememberQuery,
  visit,
  saved,
  annotated,
  recent,
  searches,
  recordedSearch,
} from './library/library.ts'
import { t, issue, notify, wide, language, recordVisits } from './ui/preferences.ts'

declare const __SOURCE_REF__: string
export const sourceRef = __SOURCE_REF__
export const repositoryUrl = 'https://github.com/Violet2726/ai-conference-papers'

export type View = 'home' | 'search' | 'venues' | 'library' | 'review' | 'compare'
export type Route = { view: View; q: Query; page: number; paper: string | null; parent?: string }
const initial = (): Route => ({ view: 'home', q: emptyQuery(), page: 1, paper: null })
export const info = shallowRef<CatalogInfo>()
export const catalogYears = computed(() =>
  [...new Set(info.value?.editions.map((e) => e.year))].sort((a, b) => b - a),
)
export const catalogPeriod = computed(() => {
  const years = catalogYears.value
  return years.length < 2 ? String(years[0] ?? '') : years.at(-1) + '–' + years[0]
})
export const route = shallowRef<Route>(initial())
// The home and results views edit the same draft. Only submitted queries
// go into the route, search history, exports and share links.
export const queryDraft = ref({ ...searchInput(''), wholePaste: '', picked: false })
export function resetInput(q = '', explore = false) {
  queryDraft.value = { ...searchInput(q, explore), wholePaste: '', picked: false }
}
export const result = shallowRef<Page>()
export const current = shallowRef<Detail>()
export const preview = ref(false)
export const focused = ref(false)
export const busy = ref(false),
  opening = ref(false)
export const onlyUnread = ref(false)
export const problem = shallowRef<unknown>()
export const readerProblem = shallowRef<{ cause: unknown; retry: () => void }>()
// Page length is local navigation state. Only a successful query may change it.
export const pageSizes = [10, 20, 50]
let pageSize = 20
export const sheet = ref<
  | ''
  | 'account'
  | 'help'
  | 'settings'
  | 'backup'
  | 'offline'
  | 'filters'
  | 'export'
  | 'compare'
  | 'export-compare'
  | 'cite'
  | 'review'
  | 'sources'
  | 'translate'
  | 'translate-pdf'
  | 'saved'
  | 'share'
  | 'result'
  | 'actions'
>('')
export const selected = shallowRef<Paper>()
export function translationJobs() {
  selected.value = undefined
  sheet.value = 'translate'
}
export const reviewState = shallowRef<{ document: Review; report: Report; hits: Map<string, Hit> }>()
// Verified review IDs and local translations can both precede their cards.
export const libraryOrder = shallowRef<(Card | { id: string; translationKey?: string })[]>([])
// Personal reading order includes saved cards from other snapshots. Public
// exports must never attribute those records to the installed catalog.
export function fromOtherCatalog(id: string) {
  return route.value.view === 'library' && items.get(id)?.snapshot !== info.value?.snapshot
}
export const catalogListIds = computed(() =>
  libraryOrder.value.filter((row) => !fromOtherCatalog(row.id)).map((row) => row.id),
)
export function listedCard(id: string | undefined | null) {
  if (route.value.view === 'review' && id) return reviewState.value?.hits.get(id)?.card
  const row = libraryOrder.value.find((c) => c.id === id)
  return row && 'title' in row ? row : undefined
}
export const readingTranslation = computed(() => {
  if (route.value.view !== 'library' || librarySection.value !== 'translations') return
  const row = libraryOrder.value.find((c) => c.id === readerId.value)
  return row && 'translationKey' in row ? row.translationKey : undefined
})
export type LibrarySection = 'saved' | 'notes' | 'recent' | 'queries' | 'translations'
function restoredSection(): LibrarySection | undefined {
  const section = history.state?.section
  return ['saved', 'notes', 'recent', 'queries', 'translations'].includes(section) ? section : undefined
}
export const librarySection = ref<LibrarySection>(restoredSection() ?? 'saved')
function preferredSection(): LibrarySection {
  if (!saved.value.length) {
    if (annotated.value.length) return 'notes'
    if (searches.value.some((s) => s.pinned)) return 'queries'
    if (recordVisits.value === 'enabled' && recent.value.length) return 'recent'
  }
  return 'saved'
}
export const searchPinned = computed(() => !!recordedSearch(route.value.q, info.value?.snapshot)?.pinned)
// Note text and local searches stay out of both the URL and browser history.
const privateTerm = ref(''),
  reviewTerm = ref('')
watch(reviewState, () => {
  reviewTerm.value = ''
})
const activeTerm = () => (route.value.view === 'review' ? reviewTerm : privateTerm)
export const libraryTerm = computed({
  get: () => activeTerm().value,
  set: (s: string) => {
    activeTerm().value = s
  },
})
export const localFilter = computed(() =>
  route.value.view === 'library' || route.value.view === 'review'
    ? listFilter(libraryTerm.value)
    : undefined,
)
export const libraryUnread = ref(false)
export const readerId = computed(() => (preview.value ? current.value?.paper.id : route.value.paper))
export const reading = computed(() => Boolean(readerId.value))
export const inComparison = computed(() => route.value.view === 'compare')
export const split = computed(() => reading.value && !inComparison.value && wide.value && !focused.value)
export const inSearch = computed(() => route.value.view === 'search')
export function visiblePaper(id: string | undefined) {
  if (!isId(id)) return
  return (
    [selected.value, current.value?.paper].find((p) => p?.id === id) ??
    result.value?.hits.find((h) => h.card.id === id)?.card ??
    (fromOtherCatalog(id) ? undefined : listedCard(id))
  )
}
export const paperPosition = computed(() => {
  const id = readerId.value
  if (!id) return -1
  if (inComparison.value) return comparing.value.indexOf(id)
  if (!inSearch.value) return libraryOrder.value.findIndex((c) => c.id === id)
  if (result.value?.position != null && route.value.paper === id) return result.value.position
  const i = result.value?.hits.findIndex((h) => h.card.id === id) ?? -1
  return i < 0 ? -1 : i + (result.value?.offset ?? 0)
})
export const shownTotal = computed(() =>
  inComparison.value
    ? comparing.value.length
    : inSearch.value
      ? result.value?.total || 0
      : libraryOrder.value.length,
)
let version = 0,
  readTicket = 0,
  restoring = false
const searchHistory = new Map<string, string[]>()
export const excluding = shallowRef<string[]>([])
// The URL changes before its results arrive. Keep the visible route committed
// for cancellation, but never submit new input against its obsolete scope.
const destination = shallowRef<{ q: Query; paper: string | null; limit: number; unread: boolean }>()
export const restoringSearch = computed(() => !!destination.value)
let priorAnchor: string | null = null
let repeatSearch: (() => void) | undefined
type HistoryMode = 'push' | 'replace' | 'pop'
const session = globalThis.crypto?.randomUUID?.() ?? String(performance.timeOrigin)
const savedScroll = new Map<string, number>()
function scrollPane() {
  return document.querySelector<HTMLElement>('.results-scroll,.library-scroll,.discover')
}
function anchorFocus(id: string | null) {
  const target = id ? document.querySelector<HTMLElement>('[data-open="' + CSS.escape(id) + '"]') : null
  const dest = target ?? document.querySelector<HTMLElement>('#view-title')
  if (dest) {
    dest.focus({ preventScroll: true })
    if (target) target.scrollIntoView({ block: 'nearest', behavior: 'instant' })
  }
}
function trackScroll() {
  const el = scrollPane()
  const key = history.state?.key
  if (el && el.clientHeight && key) {
    if (!savedScroll.has(key) && savedScroll.size >= 120)
      savedScroll.delete(savedScroll.keys().next().value!)
    savedScroll.set(key, el.scrollTop)
  }
}
function locationFor(r: Route) {
  if (r.view === 'home') return '#/'
  if (r.view === 'search') {
    const hash = searchPath(info.value!.snapshot, r.q, r.paper ?? undefined).slice(1)
    return hash + (r.page > 1 ? '&page=' + r.page : '')
  }
  if (r.view === 'library' || r.view === 'review' || r.view === 'compare') return '#/' + r.view
  return '#/venues'
}
function setRoute(r: Route, mode: HistoryMode, depth = 0) {
  destination.value = undefined
  // Pasting a hash link into this tab creates a history entry with no key.
  // Stamp it in place so a reader opened from Compare has a return target.
  if (mode !== 'pop' || !mine()) {
    if (mode !== 'pop') trackScroll()
    const state = {
      session,
      key: globalThis.crypto?.randomUUID?.() ?? String(Date.now() + Math.random()),
      depth,
      // Library and imported selection identity are local and never shared in URLs.
      local: r.view === 'search' ? null : r.paper,
      parent: r.parent,
      section: r.view === 'library' ? librarySection.value : undefined,
      unread: r.view === 'search' && onlyUnread.value,
      size: pageSize,
    }
    const target = locationFor(r)
    if (state.unread) {
      if (searchHistory.size >= 80) searchHistory.delete(searchHistory.keys().next().value!)
      searchHistory.set(state.key, excluding.value)
    }
    if (mode === 'push') history.pushState(state, '', target)
    else history.replaceState(state, '', target)
  }
  route.value = r
}
const mine = () => history.state?.session === session
function depth() {
  return mine() ? Number(history.state.depth) || 0 : 0
}
function clearReader(keepFocus = false) {
  catalog.cancel('detail')
  readTicket++
  opening.value = false
  readerProblem.value = undefined
  current.value = undefined
  preview.value = false
  if (!keepFocus) focused.value = false
}
function clearSearch() {
  destination.value = undefined
  version++
  catalog.cancel('query')
  busy.value = false
  result.value = undefined
  problem.value = undefined
  repeatSearch = undefined
}
// Navigation between sections suspends just the submitted results in this
// tab. Neither a draft nor the library filter becomes a public query.
const suspended = shallowRef<{
  route: Route
  top: number
  unread: boolean
  recorded: string | undefined
}>()
watch([recordVisits, searches], ([enabled, records]) => {
  const id = suspended.value?.recorded
  if (enabled !== 'enabled' || (id && !records.some((s) => s.id === id))) suspended.value = undefined
})
export const searchTab = computed(() =>
  suspended.value && !suspended.value.unread && !inSearch.value
    ? locationFor(suspended.value.route)
    : '#/',
)
export function showSearch() {
  const previous = suspended.value
  if (inSearch.value || !previous) return go('home')
  const { q, page, paper } = previous.route
  void search(q, { page, anchor: paper, unread: previous.unread, scrollTop: previous.top })
}

export function go(
  view: Exclude<View, 'search'>,
  mode: HistoryMode = 'push',
  local: string | null = null,
) {
  const restore = mode === 'pop' ? priorAnchor : null
  priorAnchor = null
  if (restore) local = null
  const backToItem = mode === 'pop' && route.value.view === view && !local ? route.value.paper : null
  if (view === 'review') {
    if (local && !reviewState.value?.report.matched.includes(local)) local = null
    if (!reviewState.value) view = 'home'
  }
  if (view === 'library') {
    const previous = mode !== 'push' && restoredSection()
    if (previous) librarySection.value = previous
    else if (route.value.view !== view && librarySection.value === 'saved' && !privateTerm.value)
      librarySection.value = preferredSection()
  }
  if (view === 'home') suspended.value = undefined
  else if (inSearch.value && result.value && recordVisits.value === 'enabled') {
    suspended.value = {
      route: route.value,
      top: scrollPane()?.scrollTop ?? 0,
      unread: onlyUnread.value,
      recorded: recordedSearch(route.value.q, info.value?.snapshot)?.id,
    }
  }
  if (route.value.view !== view) {
    libraryOrder.value = []
    resetInput()
  }
  clearReader()
  clearSearch()
  onlyUnread.value = false
  excluding.value = []
  sheet.value = ''
  const r: Route = { ...initial(), view, paper: local }
  if (view === 'review' && reviewState.value) r.q = queryFrom(reviewState.value.document.query)
  if (view === 'compare') r.parent = mode === 'push' ? history.state?.key : history.state?.parent
  setRoute(r, mode)
  if (local) void read(local, view === 'review' ? r.q : undefined, false)
  void nextTick(() => {
    const pane = scrollPane()
    if (pane && mode === 'pop') pane.scrollTop = savedScroll.get(history.state?.key) ?? 0
    if (!local) anchorFocus(restore ?? backToItem)
  })
}
async function read(id: string, q: Query | undefined, peek: boolean) {
  const ticket = ++readTicket
  const source = document.activeElement
  opening.value = true
  readerProblem.value = undefined
  try {
    const data = await catalog.call('detail', q ? { id, q } : { id }, { channel: 'detail' })
    if (ticket !== readTicket) return
    if (data.paper.id !== id) fail('INTEGRITY_FAILED', 'identity')
    current.value = data
    preview.value = peek
    if (!peek) {
      const retainSearch =
        inSearch.value &&
        !onlyUnread.value &&
        result.value?.position != null &&
        !data.matches.some((m) => m.field === 'identifier')
      void visit(data.paper, info.value!.snapshot, retainSearch ? q : undefined)
    }
    await nextTick()
    const el = document.querySelector<HTMLElement>('#reader-title')
    if (
      !peek &&
      !document.activeElement?.closest('.notes-area') &&
      (!wide.value ||
        document.activeElement === document.body ||
        (source === document.activeElement &&
          !source?.closest('input,textarea,select,[contenteditable]')))
    )
      el?.focus({ preventScroll: true })
  } catch (e) {
    if (ticket === readTicket) {
      if (peek) notify(issue(e))
      else readerProblem.value = { cause: e, retry: () => openPaper(id) }
    }
  } finally {
    if (ticket === readTicket) opening.value = false
  }
}
export function openPaper(id: string, peek = false): Promise<void> | undefined {
  if (!isId(id)) return
  if (peek && !wide.value) return openPaper(id, false)
  if (peek && route.value.paper) return
  if (busy.value) stopSearch()
  const r = route.value
  if (!peek) {
    preview.value = false
    if (r.paper !== id) setRoute({ ...r, paper: id }, 'push', depth() + 1)
    const page = result.value
    if (page) {
      const i = page.hits.findIndex((x) => x.card.id === id)
      result.value = { ...page, position: i < 0 ? null : page.offset + i }
    }
    if (current.value?.paper.id !== id) current.value = undefined
  }
  return read(id, r.view === 'search' || r.view === 'review' ? r.q : undefined, peek)
}
export function closeReader() {
  if (busy.value) stopSearch()
  if (preview.value) {
    clearReader()
    return
  }
  if (!reading.value) return
  const id = readerId.value ?? null
  if (inComparison.value) {
    if (route.value.parent) history.back()
    else {
      go('home', 'replace')
      if (comparing.value.length) sheet.value = 'compare'
    }
    return
  }
  const levels = depth()
  if (levels > 0 && history.length > levels) {
    priorAnchor = id
    history.go(-levels)
    return
  }
  clearReader()
  setRoute({ ...route.value, paper: null }, 'replace')
  void nextTick(() => anchorFocus(id))
}
function restoreCommittedLocation() {
  if (!destination.value) return
  const before = route.value
  const { text, field } = searchInput(destination.value.q.q, destination.value.q.explore)
  if (queryDraft.value.text === text && queryDraft.value.field === field)
    resetInput(before.q.q, before.q.explore)
  setRoute(before, 'replace')
}
export function stopSearch() {
  restoreCommittedLocation()
  version++
  catalog.cancel('query')
  busy.value = false
  problem.value = undefined
  if (inSearch.value && !result.value) go('home', 'replace')
}
type SearchOptions = {
  fromInput?: 'text' | 'paste'
  mode?: HistoryMode
  page?: number
  limit?: number | undefined
  anchor?: Poll['anchor'] | null
  keep?: boolean
  fromReader?: boolean
  keepUnread?: boolean
  remember?: boolean
  unread?: boolean
  retainOmissions?: boolean
  scrollTop?: number
}
export async function search(input: Partial<Query>, options: SearchOptions = {}) {
  const mode = options.mode ?? 'push'
  const ticket = ++version
  busy.value = true
  problem.value = undefined
  // Closing a reader opened from a deep link can pop back to another
  // reader entry. Restore the list on the last paper, even across pages.
  const restore = mode === 'pop' ? priorAnchor : null
  priorAnchor = null
  const pending = destination.value
  const requested = restore
    ? null
    : (options.anchor ?? (options.keep && inSearch.value ? (pending ?? route.value).paper : null))
  const pageNo = options.page ?? 1
  const limit = options.limit ?? pending?.limit ?? pageSize
  const firstOnPage =
    options.limit && mode === 'push' && result.value?.offset ? result.value.hits[0]?.card.id : null
  const before = document.activeElement
  const { field, text } = queryDraft.value
  const unread =
    options.unread ??
    (options.keepUnread || options.keep ? (pending?.unread ?? onlyUnread.value) : false)
  const cached =
    mode === 'pop'
      ? requested != null
        ? searchHistory.get(history.state?.key)
        : undefined
      : options.retainOmissions
        ? excluding.value
        : undefined
  const omit = unread ? (cached ?? [...items.values()].filter((r) => r.read).map((r) => r.card.id)) : []
  const hadReader = route.value.paper
  if (current.value) readerProblem.value = undefined
  // A failed title check must retry the original intent, including its filters.
  repeatSearch = () =>
    void search(input, {
      ...options,
      mode: mode === 'pop' ? 'replace' : mode,
      anchor: requested,
      unread,
    })
  try {
    const q = queryFrom(input)
    const target = requested ?? restore
    const response = await catalog.call(
      'page',
      {
        q,
        ...(options.fromInput ? { fromInput: options.fromInput } : {}),
        offset: (pageNo - 1) * limit,
        limit,
        firstVisible:
          target != null || mode === 'pop'
            ? 0
            : Math.min(6, Math.max(1, Math.ceil((window.innerHeight - 160) / 160))),
        ...(target != null ? { anchor: target } : {}),
        ...(unread ? { omit } : {}),
      },
      { channel: 'query' },
    )
    if (ticket !== version) return
    const anchor =
      typeof requested === 'number'
        ? (response.hits[requested - response.offset]?.card.id ?? fail('INTEGRITY_FAILED', 'position'))
        : requested
    // A slow lookup may finish after the user has started composing the next one.
    const active = document.activeElement
    const edited = queryDraft.value.text !== text || queryDraft.value.field !== field
    const caret =
      edited && active instanceof HTMLInputElement && active.id === 'query'
        ? ([active.selectionStart, active.selectionEnd] as const)
        : null
    if (
      !edited &&
      (!inSearch.value ||
        options.fromInput ||
        response.query.q !== route.value.q.q ||
        response.query.explore !== route.value.q.explore)
    )
      resetInput(response.query.q, response.query.explore)
    pageSize = response.limit
    const pageIndex = Math.floor(response.offset / pageSize) + 1
    // Native Back should restore the same tab stop as the reader's return
    // button, without changing the older history entry's query or page.
    const backToItem =
      mode === 'pop' &&
      !anchor &&
      inSearch.value &&
      JSON.stringify(route.value.q) === JSON.stringify(response.query)
        ? hadReader
        : null
    const returnTo = restore ?? backToItem ?? firstOnPage ?? null
    if (!anchor || anchor !== current.value?.paper.id) clearReader(!!anchor && options.fromReader)
    onlyUnread.value = unread
    excluding.value = omit
    suspended.value = undefined
    result.value = response
    // Only stale rows are inert. Enable the committed page in this render so
    // focus can return to the item when the reader closes.
    busy.value = false
    if (sheet.value === 'filters') sheet.value = ''
    const next: Route = { view: 'search', q: response.query, page: pageIndex, paper: anchor }
    const level = options.fromReader ? depth() + 1 : 0
    setRoute(next, mode, level)
    if (restore) history.replaceState({ ...history.state, depth: 0 }, '', locationFor(next))
    if (options.remember && (response.query.q || response.query.author))
      void rememberQuery(response.query, info.value!.snapshot)
    if (anchor) {
      if (hadReader !== anchor || mode === 'pop' || !options.fromReader)
        void read(anchor, response.query, false)
      else if (!current.value) void read(anchor, response.query, false)
    }
    await nextTick()
    if (ticket !== version) return
    const pane = scrollPane()
    if (pane)
      pane.scrollTop =
        mode === 'pop' ? (savedScroll.get(history.state?.key) ?? 0) : (options.scrollTop ?? 0)
    if (edited) {
      // The home field was replaced by the header field. Restore its cursor
      // only if it still had focus at the time the results arrived.
      if (caret && !active?.isConnected) {
        const input = document.querySelector<HTMLInputElement>('#query')
        input?.focus({ preventScroll: true })
        input?.setSelectionRange(...caret)
      }
      return
    }
    if (
      !anchor &&
      (returnTo ||
        document.activeElement === document.body ||
        (before === document.activeElement && !before?.closest('.rail')))
    )
      anchorFocus(returnTo)
  } catch (e) {
    if (ticket !== version) return
    if (options.fromReader && current.value) {
      readerProblem.value = { cause: e, retry: repeatSearch }
      return
    }
    problem.value = e
    if (mode === 'pop' || !result.value) {
      clearReader()
      result.value = undefined
      const failed: Route = {
        view: 'search',
        q: { ...emptyQuery(), ...input },
        page: pageNo,
        paper: null,
      }
      if (mode === 'pop') setRoute(failed, mode)
      else
        route.value = {
          ...failed,
          q: { ...emptyQuery(), q: input.q || '', explore: input.explore === true },
        }
    } else restoreCommittedLocation()
  } finally {
    if (ticket === version) busy.value = false
  }
}
export function retry() {
  if (repeatSearch) repeatSearch()
  else void launch()
}
export function submit(q: string, pasted = false) {
  const { field } = queryDraft.value
  void search(
    {
      ...(inSearch.value ? (destination.value ?? route.value).q : emptyQuery()),
      q,
      explore: field === 'explore' && !!q,
      ...(field === 'author' ? { q: '', author: q } : {}),
    },
    { keep: inSearch.value, remember: true, fromInput: pasted ? 'paste' : 'text' },
  )
}
export function findAuthor(author: string) {
  void search({ author }, { remember: true })
}
export function turn(page: number, limit?: number) {
  void search(route.value.q, { page, limit, keepUnread: true, retainOmissions: true })
}
export function apply(patch: Partial<Query>, unread = onlyUnread.value) {
  void search({ ...route.value.q, ...patch }, { keep: true, unread })
}
// The compact list has different row heights. Wait for v-show to expose
// the pane before scrolling, including when leaving focus mode.
watch(
  () => (split.value && (!inSearch.value || result.value) ? route.value : null),
  async (target, previous) => {
    if (!target?.paper) return
    await nextTick()
    if (route.value !== target || !split.value) return
    document
      .querySelector<HTMLElement>('[data-open="' + CSS.escape(target.paper) + '"]')
      ?.closest('.paper-row, .saved-translation')
      ?.scrollIntoView({ block: previous?.paper ? 'nearest' : 'center', behavior: 'instant' })
  },
)

export function returnToPaper(id: string) {
  if (readerId.value === id) return
  if (inSearch.value && result.value) {
    const page = result.value
    if (page.hits.some((h) => h.card.id === id)) return openPaper(id)
    return search(page.query, {
      page: route.value.page,
      anchor: id,
      fromReader: reading.value,
      keepUnread: true,
      retainOmissions: true,
    })
  }
  if (libraryOrder.value.some((c) => c.id === id)) return openPaper(id)
  if (inComparison.value && comparing.value.includes(id)) return go('compare', 'replace', id)
  if (suspended.value?.route.paper === id) return showSearch()
  return search({ q: id }, { anchor: id })
}

export async function step(by: number) {
  const next = paperPosition.value + by
  if (next < 0 || next >= shownTotal.value || busy.value) return
  if (inComparison.value) {
    const id = comparing.value[next]
    if (id) go('compare', 'replace', id)
    return
  }
  if (!inSearch.value) {
    const c = libraryOrder.value[next]
    if (c) await openPaper(c.id)
    return
  }
  const page = result.value!
  const row = page.hits[next - page.offset]
  if (row) return openPaper(row.card.id)
  await search(page.query, {
    anchor: next,
    fromReader: true,
    keepUnread: true,
    retainOmissions: true,
  })
}
async function locationChanged(mode: HistoryMode) {
  if (!info.value) return
  const [path, raw = ''] = location.hash.slice(1).split(/\?(.*)/s)
  sheet.value = ''
  focused.value = false
  preview.value = false
  const backToComparison =
    mode === 'pop' && inComparison.value && mine() && route.value.parent === history.state?.key
  try {
    if (path === '/search') {
      const { q, pin, paper, page } = parseSearch(new URLSearchParams(raw))
      const prior = (destination.value ?? route.value).q
      const mismatch = pin && pin !== info.value.snapshot
      if (!result.value || mismatch || q.q !== prior.q || q.explore !== prior.explore)
        resetInput(q.q, q.explore)
      if (mismatch) {
        priorAnchor = null
        clearSearch()
        clearReader()
        onlyUnread.value = false
        route.value = { view: 'search', q, paper: null, page: 1 }
        // Keep the paper off the active route until the reader accepts
        // the new catalog. Resolve its position in the new ranking.
        repeatSearch = () => void search(q, { anchor: paper, page, mode: 'replace' })
        problem.value = new CatalogFailure('SNAPSHOT_MISMATCH')
        return
      }
      // Mount the final search field before waiting for the index. Swapping
      // a temporary home field for it would discard input made during reload.
      const unread = Boolean(mine() && history.state.unread)
      const saved = history.state?.size
      const limit = pageSizes.includes(saved) ? saved : 20
      if (!result.value) {
        route.value = { view: 'search', q, page, paper }
        onlyUnread.value = unread
      } else destination.value = { q, paper, limit, unread }
      await search(q, { page, limit, anchor: paper, mode, unread })
    } else if (path === '/compare') {
      const local = mine() && history.state.local
      if (local && comparing.value.includes(local)) go('compare', mode, local)
      else {
        go('home', 'replace')
        if (comparing.value.length) sheet.value = 'compare'
      }
    } else if (path === '/library' || path === '/review')
      go(path === '/library' ? 'library' : 'review', mode, mine() ? history.state.local : null)
    else go(path === '/venues' ? 'venues' : 'home', mode)
    if (backToComparison && comparing.value.length && !sheet.value && !inComparison.value)
      sheet.value = 'compare'
  } catch (e) {
    priorAnchor = null
    clearReader()
    clearSearch()
    route.value = { ...initial(), view: 'search' }
    problem.value = e
  }
}
export async function launch() {
  problem.value = undefined
  try {
    info.value = await catalog.open()
    await locationChanged('replace')
    try {
      const saved = sessionStorage.getItem('papers.after-login')
      if (!saved) return
      sessionStorage.removeItem('papers.after-login')
      const resume: unknown = JSON.parse(saved)
      if (!isObject(resume) || sheet.value) return
      const { backTo, paperId } = resume
      if (backTo === 'cleanup') {
        notify(
          t(
            '账号已删除，但无法确认此设备的账号缓存已清空。检查网站存储前请备份匿名书库。',
            'Account deleted. Local cleanup was not confirmed. Back up your guest library before managing site storage.',
          ),
        )
      }
      if (backTo === 'account') sheet.value = 'account'
      if (backTo === 'translate' || backTo === 'translate-pdf') {
        // The result list can finish before its reader request. Preserve the
        // explicit selection, including launches from a row outside the reader.
        if (paperId !== undefined) {
          if (!isId(paperId)) return
          const here = location.href
          try {
            const paper =
              current.value?.paper.id === paperId
                ? current.value.paper
                : (await catalog.call('detail', { id: paperId })).paper
            if (sheet.value || location.href !== here || paper.id !== paperId) return
            selected.value = paper
          } catch (e) {
            notify(issue(e))
            return
          }
        } else selected.value = undefined
        sheet.value = backTo
      }
    } catch {
      /* Session storage can be disabled. */
    }
  } catch (e) {
    problem.value = e
  }
}
export function bootstrap() {
  const initial = restoredSection()
  void initLibrary().then(() => {
    if (
      !initial &&
      route.value.view === 'library' &&
      !reading.value &&
      librarySection.value === 'saved' &&
      !privateTerm.value
    ) {
      librarySection.value = preferredSection()
      history.replaceState({ ...history.state, section: librarySection.value }, '')
    }
  })
  history.scrollRestoration = 'manual'
  document.addEventListener(
    'scroll',
    (e) => {
      if (
        e.target instanceof HTMLElement &&
        e.target.matches('.results-scroll,.library-scroll,.discover')
      )
        trackScroll()
    },
    { capture: true, passive: true },
  )
  window.addEventListener('popstate', () => {
    restoring = true
    void locationChanged('pop').finally(() =>
      setTimeout(() => {
        restoring = false
      }, 0),
    )
  })
  window.addEventListener('hashchange', () => {
    if (!restoring && !mine()) void locationChanged('pop')
  })
  watch([route, language, current], () => {
    const name =
      current.value?.paper.title ||
      (inSearch.value ? route.value.q.q : '') ||
      t('论文检索', 'Paper search')
    document.title = name + ' · AI Conference Papers'
  })
  void launch()
}
