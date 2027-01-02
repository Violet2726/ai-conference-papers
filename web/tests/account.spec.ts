import { test as base, expect, type BrowserContext, type Page } from '@playwright/test'
import { createHash, randomBytes, randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { gunzipSync } from 'node:zlib'
import type { Card } from '../../contracts/catalog.ts'
import { database } from '../../cloud/db.ts'
import { jobPath } from '../../cloud/storage.ts'
import { eraseRecords } from '../../cloud/account-data.ts'
import { sync } from '../../cloud/library.ts'
import { listModels, updateModel } from '../../cloud/models.ts'
import { features, initial, orderFor } from '../../cloud/policy.ts'

// Use real receipts wherever an edit must survive leaving the current view.
type Reader = { id: string; email: string; name: string }
const test = base.extend<{ person: Reader }, { sql: ReturnType<typeof database> }>({
  sql: [
    async ({}, use) => {
      process.env.DATABASE_URL = process.env.ACP_TEST_DATABASE_URL
      delete process.env.ACP_DATABASE_NAME
      const sql = database()
      try {
        await use(sql)
      } finally {
        await sql.end()
      }
    },
    { scope: 'worker' },
  ],
  person: async ({ sql, context }, use) => {
    const [person] = await sql<
      Reader[]
    >`insert into accounts(subject,email) values(${randomUUID()},'reader@example.org') returning id,email,name`
    try {
      await use(person!)
    } finally {
      // A last reading/sync request can outlive the last browser assertion.
      // Drain handlers while their account still exists and surface any errors.
      try {
        for (const page of context.pages()) await page.unrouteAll({ behavior: 'wait' })
        await context.unrouteAll({ behavior: 'wait' })
      } finally {
        await sql`delete from accounts where id=${person!.id}`
      }
    }
  },
})

test.use({
  trace: 'off',
  screenshot: 'off',
  video: 'off',
  // A classic scrollbar changes clientWidth. Exercise this even in headless Chromium.
  launchOptions: { ignoreDefaultArgs: ['--hide-scrollbars'] },
})
test.skip(
  !process.env.ACP_TEST_DATABASE_URL || process.env.VITE_ACCOUNTS !== '1',
  'Requires the account build and a disposable PostgreSQL database.',
)
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const openPaper = async (page: Page) => {
  await page.goto('/#/search?s=' + features.snapshot + '&venue=icml&paper=icml-2025-x5RQnF7Vw9')
  await expect(page.locator('#paper-notes')).toBeAttached()
}

test('independent devices sync notes, recover offline edits and share a masked model', async ({
  browser,
  browserName,
  baseURL,
  person,
  sql,
}) => {
  process.env.ACP_KEY_VERSION = '1'
  process.env.ACP_KEY_V1 = randomBytes(32).toString('base64')
  const owner = person.id
  const key = randomBytes(16).toString('hex')
  const contexts: BrowserContext[] = []
  const device = async (width: number) => {
    const context = await browser.newContext({
      baseURL: baseURL!,
      locale: 'zh-CN',
      viewport: { width, height: 880 },
    })
    contexts.push(context)
    const page = await context.newPage()
    // The identity provider is isolated in CI. All synchronization and model
    // writes exercise the same PostgreSQL transactions as the Functions.
    await context.route('**/api/**', async (route) => {
      const req = route.request(),
        url = new URL(req.url()),
        path = url.searchParams.get('path')
      const body = req.postDataJSON()
      let data: unknown
      if (path === 'session' && url.pathname === '/api/translation')
        data = {
          client_id: owner,
          features,
          models: await listModels(owner),
          recent: [],
          uploads: [],
          active: [],
        }
      else if (path === 'verify' || path === 'session') data = person
      else if (path === 'code') data = {}
      else {
        expect(req.headers()['x-acp-account']).toBe(owner)
        if (path === 'library') data = await sync(owner, body)
        else if (path === 'models') data = await updateModel(owner, body)
        else throw Error('Unexpected path ' + path)
      }
      expect(JSON.stringify(data).includes(key)).toBeFalsy()
      await route.fulfill({ json: data })
    })
    await page.goto('/')
    await button(page, '登录').first().click()
    await page.getByLabel('邮箱地址').fill('reader@example.org')
    await button(page, '发送验证码').click()
    await page.locator('[autocomplete=one-time-code]').fill('123456')
    await button(page, '验证并登录').click()
    await expect(page.locator('input[autocomplete=nickname]')).toBeEnabled()
    await button(page, '关闭').last().click()
    return page
  }
  try {
    const desktop = await device(1440)
    await openPaper(desktop)
    await desktop.locator('#paper-notes').fill('desktop')
    await desktop.getByLabel('个人标签', { exact: true }).fill('review')
    await button(desktop, '添加').click()
    const note = async () =>
      (
        await sql`select value->>'note' note from library where owner=${owner} and collection='papers'`
      )[0]?.note
    await expect.poll(note).toBe('desktop')
    // PostgreSQL commits one edit but the client never sees the reply.
    // An undo reaches IndexedDB before a reload, with no connectivity.
    const library = '**/api/account?path=library'
    let committed = false,
      reverted = false
    await desktop.route(library, async (route) => {
      const batch = route.request().postDataJSON()
      if (!committed) {
        if (!batch.edits.some((e: { value?: { note?: string } }) => e.value?.note === 'withdrawn'))
          return route.fallback()
        await sync(owner, batch)
        committed = true
      } else if (batch.edits.some((e: { value?: { note?: string } }) => e.value?.note === 'desktop')) {
        reverted = true
      }
      await route.abort()
    })
    await desktop.locator('#paper-notes').fill('withdrawn')
    await expect.poll(note).toBe('withdrawn')
    await expect(desktop.getByText('已存本机，同步失败')).toBeVisible()
    await desktop.locator('#paper-notes').fill('desktop')
    await expect.poll(() => reverted).toBeTruthy()
    await desktop.unroute(library)
    await desktop.reload()
    await expect.poll(note).toBe('desktop')
    await expect(desktop.locator('#paper-notes')).toHaveValue('desktop')
    await expect(desktop.getByText('已同步', { exact: true })).toBeVisible()
    const phone = await device(390)
    await openPaper(phone)
    await expect(phone.locator('#paper-notes')).toHaveValue('desktop')
    await expect(button(phone, '移除标签 review')).toBeAttached()
    await phone.context().route('**/api/account?path=library', (r) => r.abort())
    await phone.locator('#paper-notes').fill('phone offline')
    await expect(phone.getByText('已存本机，同步失败')).toBeVisible()
    await desktop.locator('#paper-notes').fill('desktop edited')
    await expect.poll(note).toBe('desktop edited')
    await phone.context().unroute('**/api/account?path=library')
    await phone.evaluate(() => window.dispatchEvent(new Event('online')))
    await phone.goto('/')
    await button(phone, '我的').click()
    await expect(phone.getByText('同时编辑了同一条记录', { exact: false })).toBeVisible()
    const editor = await phone.context().newPage()
    await openPaper(editor)
    await expect(editor.locator('#paper-notes')).toHaveValue('desktop edited')
    await editor.locator('#paper-notes').fill('third edit')
    await expect.poll(note).toBe('third edit')
    await button(phone, '使用本机版本').click()
    await expect(phone.getByText('third edit', { exact: true })).toBeVisible()
    await expect(phone.getByText('phone offline', { exact: true })).toBeVisible()
    await expect(button(phone, '使用本机版本')).toBeDisabled()
    await expect(button(phone, '把本机笔记接在云端笔记后')).toBeDisabled()
    expect(await phone.evaluate(() => document.body.scrollWidth <= innerWidth)).toBeTruthy()
    await button(phone, '保留当前书库内容').click()
    await expect(phone.getByText('同时编辑了同一条记录', { exact: false })).toHaveCount(0)
    expect(await note()).toBe('third edit')
    await desktop.evaluate(() => window.dispatchEvent(new Event('focus')))
    await expect(desktop.locator('#paper-notes')).toHaveValue('third edit')
    await editor.close()
    // Resolve two independent conflicts after reloading from IndexedDB.
    // A second tab must not be able to submit the same local text twice.
    const combined = 'desktop again\n\nnew phone draft'
    for (const [local, remote, action, expected] of [
      ['new phone draft', 'desktop again', '把本机笔记接在云端笔记后', combined],
      ['phone offline', 'other device', '使用本机版本', 'phone offline'],
    ] as const) {
      await button(phone, '关闭').last().click()
      await openPaper(phone)
      await phone.context().route('**/api/account?path=library', (r) => r.abort())
      await phone.locator('#paper-notes').fill(local)
      await expect(phone.getByText('已存本机，同步失败')).toBeVisible()
      await desktop.locator('#paper-notes').fill(remote)
      await expect.poll(note).toBe(remote)
      await phone.context().unroute('**/api/account?path=library')
      await phone.goto('/')
      await button(phone, '我的').click()
      await expect(phone.getByText(local, { exact: true })).toBeVisible()
      await expect(phone.getByText(remote, { exact: true })).toBeVisible()
      if (expected === combined) {
        // Local conflicts must be recoverable even when the page can load
        // but account discovery fails during startup.
        await phone.route('**/api/account?path=session', (route) => route.abort())
        await phone.reload()
        await button(phone, '我的').click()
        await expect(phone.getByText(local, { exact: true })).toBeVisible()
        await expect(phone.getByText(remote, { exact: true })).toBeVisible()
        await expect(phone.getByText('正在使用本机资料')).toBeVisible()
        await expect(phone.locator('input[autocomplete=nickname]')).toHaveCount(0)
        await button(phone, '备份本机资料').click()
        const downloads: string[] = []
        phone.on('download', (file) => downloads.push(file.suggestedFilename()))
        await button(phone, '导出私人备份').click()
        await expect(phone.getByText(/有 1 项同步冲突待处理/)).toBeVisible()
        expect(downloads).toHaveLength(0)
        const [partial] = await Promise.all([
          phone.waitForEvent('download'),
          button(phone, '仅下载当前书库版本').click(),
        ])
        const backup = readFileSync(await partial.path(), 'utf8')
        expect(backup).toContain(remote)
        expect(backup).not.toContain(local)
        expect(Object.keys(JSON.parse(backup)).sort()).toEqual([
          'checksum',
          'contract',
          'created_at',
          'kind',
          'papers',
          'queries',
          'translations',
        ])
        await button(phone, '查看待处理的修改').click()
        await expect(phone.getByText(local, { exact: true })).toBeVisible()
        // Install the complete public catalog once. With both the server
        // and session unavailable a cold page must still find both drafts.
        if (browserName === 'chromium') {
          await button(phone, '备份本机资料').click()
          await phone.getByRole('tab', { name: '离线与服务' }).click()
          await button(phone, '下载离线目录').click()
          const ready = phone.getByRole('status').filter({ hasText: '离线目录已就绪' })
          await expect(ready).toBeVisible({ timeout: 60000 })
          await expect.poll(() => phone.evaluate(() => !!navigator.serviceWorker.controller)).toBe(true)
          await phone.context().setOffline(true)
          await phone.reload()
          expect(await phone.evaluate(() => navigator.onLine)).toBe(false)
          await button(phone, '我的').click()
          await expect(phone.getByText(local, { exact: true })).toBeVisible()
          await expect(phone.getByText(remote, { exact: true })).toBeVisible()
        }
        await phone.unroute('**/api/account?path=session')
        if (browserName === 'chromium') await phone.context().setOffline(false)
        const other = await phone.context().newPage()
        await other.goto('/')
        await button(other, '我的').click()
        await expect(button(other, action)).toBeEnabled()
        await phone.context().setOffline(true)
        await button(phone, action).click()
        await expect(button(phone, action)).toHaveCount(0)
        await button(other, '使用本机版本').click()
        await expect(other.getByText(/其他窗口已处理这条冲突/)).toBeVisible()
        await other.close()
        await phone.context().setOffline(false)
        await phone.evaluate(() => window.dispatchEvent(new Event('online')))
      } else {
        await button(phone, action).click()
      }
      await expect.poll(note).toBe(expected)
      await desktop.evaluate(() => window.dispatchEvent(new Event('focus')))
      await expect(desktop.locator('#paper-notes')).toHaveValue(expected)
      await expect(button(desktop, '移除标签 review')).toBeAttached()
    }
    // Simulate the server reporting an older restore. Reloading the client
    // must not bypass the review or discard the original pending mutation.
    let rejected: string | undefined
    const attempts: string[] = []
    await desktop.route('**/api/account?path=library', async (route) => {
      const edits = route.request().postDataJSON().edits as {
        mutation: string
        value?: { note?: string }
      }[]
      const draft = edits.find((edit) => edit.value?.note === 'retained during restore')
      if (draft) {
        attempts.push(draft.mutation)
        if (!rejected) {
          rejected = draft.mutation
          return route.fulfill({ status: 409, json: { code: 'SYNC_RESET' } })
        }
      }
      return route.fallback()
    })
    await desktop.locator('#paper-notes').fill('retained during restore')
    await expect(desktop.getByText('已存本机，同步失败')).toBeVisible()
    await desktop.goto('/')
    await desktop.reload()
    await button(desktop, '我的账号').click()
    await expect(desktop.getByText('云端书库版本早于本机')).toBeVisible()
    await expect(desktop.getByText(/已暂停自动同步/)).toBeVisible()
    expect(await note()).toBe('phone offline')
    expect(attempts).toEqual([rejected])
    await button(desktop, '立即同步').click()
    await expect(desktop.getByText('已同步', { exact: true })).toBeVisible()
    await expect.poll(note).toBe('retained during restore')
    expect(attempts).toEqual([rejected, rejected])
    await desktop.goto('/')
    await button(desktop, '翻译与任务').click()
    await desktop
      .locator('input[placeholder="https://api.example.com/v1"]')
      .fill('https://model.example.org/v1')
    await desktop.locator('input[type=password]').fill(key)
    await desktop.getByLabel('模型 ID', { exact: true }).fill('sample-model')
    await button(desktop, '保存并使用').click()
    await expect(button(desktop, '在线链接')).toBeVisible()
    expect(
      JSON.stringify(await desktop.context().storageState({ indexedDB: true })).includes(key),
    ).toBeFalsy()
    await button(phone, '关闭').last().click()
    await button(phone, '更多').click()
    await button(phone, '翻译与任务').click()
    // Opening the sheet should refresh the saved model immediately, even
    // while the phone has been active and the 45 s timer has not fired.
    await expect(button(phone, '在线链接')).toBeVisible()
    await button(phone, '在线链接').click()
    await phone.locator('input[type=url]').fill('https://arxiv.org/pdf/1706.03762')
    await expect(phone.getByText(/账号密钥/)).toBeVisible()
    await expect(phone.locator('input[type=password]')).toHaveCount(0)
    expect(await phone.evaluate(() => document.body.scrollWidth <= innerWidth)).toBeTruthy()
  } finally {
    for (const context of contexts) await context.close()
  }
})

test('undo after a lost receipt keeps another device’s tag across a restart', async ({
  page,
  person,
  sql,
}) => {
  await page.addInitScript((id) => localStorage.setItem('papers.account-id', id), person.id)
  let written = false,
    undone = false,
    online = false
  await page.route('**/api/**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.pathname === '/api/translation')
      return route.fulfill({
        json: { client_id: person.id, features, models: [], active: [], recent: [], uploads: [] },
      })
    if (url.searchParams.get('path') !== 'library') return route.fulfill({ json: person })
    const batch = request.postDataJSON()
    const edit = batch.edits.find((e: { table: string }) => e.table === 'papers')
    if (!online && written) {
      if (edit && !edit.value.tags?.includes('temporary')) undone = true
      return route.abort()
    }
    const result = await sync(person.id, batch)
    if (!online && edit?.value.tags?.includes('temporary')) {
      expect(Object.keys(edit).sort()).toEqual(['base', 'key', 'mutation', 'table', 'value'])
      const receipt = result.accepted.find((a) => a.mutation === edit.mutation)!
      // A new writer supersedes the missing receipt before this tab reconnects.
      const other = await sync(person.id, {
        cursor: result.cursor,
        edits: [
          {
            ...edit,
            base: receipt.revision,
            mutation: randomUUID(),
            value: { ...edit.value, tags: [...edit.value.tags, 'elsewhere'], read: true },
          },
        ],
      })
      expect(other.accepted).toHaveLength(1)
      written = true
      return route.abort()
    }
    return route.fulfill({ json: result })
  })
  await openPaper(page)
  await page.getByLabel('个人标签', { exact: true }).fill('temporary')
  await button(page, '添加').click()
  await expect.poll(() => written).toBe(true)
  await expect(page.getByText('已存本机，同步失败')).toBeVisible()
  await button(page, '移除标签 temporary').click()
  await expect.poll(() => undone).toBe(true)
  online = true
  await page.reload()
  await expect(button(page, '移除标签 elsewhere')).toBeAttached()
  await expect(button(page, '移除标签 temporary')).not.toBeAttached()
  await expect
    .poll(
      async () =>
        (
          await sql`select value->'tags' tags, value->'read' as read from library
      where owner=${person.id} and collection='papers'`
        )[0],
    )
    .toMatchObject({ tags: ['elsewhere'], read: true })
})

test('paged library sync reads only affected records and applies remote removals', async ({
  page,
  person,
}) => {
  const count = 213
  const root = (process.env.ACP_DATA ?? '../paperdata/release') + '/'
  const unpack = (path: string) => JSON.parse(gunzipSync(readFileSync(root + path)).toString())
  const cards: Card[] = []
  for (const chunk of unpack('search/cards.json.gz')) {
    cards.push(...unpack(chunk.path))
    if (cards.length >= count) break
  }
  const record = (index: number, base = 0, deleted = false) => {
    const card = cards[index - 1]!
    const key = card.id
    return {
      table: 'papers',
      key,
      mutation: randomUUID(),
      base,
      value: deleted
        ? null
        : {
            card,
            snapshot: features.snapshot,
            read: false,
            version: 1 + base,
            modified: 1 + base,
            saved: index,
            opened: 0,
            note: (base ? 'Revised note ' : 'Original note ') + 'test '.repeat(800),
          },
    }
  }
  let cursor = 0
  for (let start = 1; start <= count; start += 100) {
    const edits = Array.from({ length: Math.min(100, count - start + 1) }, (_, i) => record(start + i))
    const reply = await sync(person.id, { edits, cursor })
    expect(reply.accepted).toHaveLength(edits.length)
    cursor = reply.cursor
  }
  expect(cursor).toBe(count)
  await page.addInitScript((id) => {
    localStorage.setItem('papers.account-id', id)
    // Count materialized records rather than assuming a runtime on a particular runner.
    const getAll = IDBObjectStore.prototype.getAll
    IDBObjectStore.prototype.getAll = function (...args) {
      const result = getAll.apply(this, args)
      if (this.name === 'papers') {
        result.addEventListener('success', () => {
          const root = document.documentElement
          root.dataset.fullReads = String(Number(root.dataset.fullReads || 0) + result.result.length)
        })
      }
      return result
    }
  }, person.id)
  const pulls: number[] = []
  await page.context().route('**/api/**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.pathname === '/api/translation')
      return route.fulfill({
        json: { client_id: person.id, features, models: [], active: [], recent: [], uploads: [] },
      })
    if (url.searchParams.get('path') !== 'library') return route.fulfill({ json: person })
    expect(request.headers()['x-acp-account']).toBe(person.id)
    const data = await sync(person.id, request.postDataJSON())
    pulls.push(data.changes.length)
    return route.fulfill({ json: data })
  })
  await page.goto('/#/library')
  const saved = page.locator('.tabs button').filter({ hasText: '已收藏' })
  await expect(saved).toContainText(String(count))
  await expect(page.locator('.paper-row [data-open]').first()).toHaveAttribute(
    'data-open',
    cards[count - 1]!.id,
  )
  await page.locator('.tabs button').filter({ hasText: '有笔记' }).click()
  await expect(page.locator('.row-note').first()).toContainText('Original note')

  // This tab shares the database but cannot pull the replacement itself.
  const peer = await page.context().newPage()
  await peer.route('**/api/account?path=library', (route) => route.abort())
  await peer.goto('/#/library')
  const shelf = peer.locator('.tabs button').filter({ hasText: '已收藏' })
  await expect(shelf).toContainText(String(count))
  await sync(person.id, {
    cursor,
    edits: [record(count, count, true), record(count - 1, count - 1)],
  })
  await page.evaluate(() => window.dispatchEvent(new Event('online')))
  await expect(saved).toContainText(String(count - 1))
  await expect(page.locator('.row-note').first()).toContainText('Revised note')
  await expect(shelf).toContainText(String(count - 1))
  await peer.locator('.tabs button').filter({ hasText: '有笔记' }).click()
  await expect(peer.locator('.row-note').first()).toContainText('Revised note')
  await expect(page.locator('html')).toHaveAttribute('data-full-reads', '0')
  expect(pulls.filter(Boolean)).toEqual([100, 100, 13, 2])
})

test('another device adding the first model preserves a local draft and the remote default', async ({
  page,
}) => {
  const identity = { id: randomUUID(), name: '', email: 'reader@example.org' }
  const remote = {
    id: 'm' + randomUUID().replaceAll('-', ''),
    version: 1,
    label: 'Desktop',
    base_url: 'https://model.example.org/v1',
    model: 'remote-model',
    reasoning: false,
    has_key: true,
    is_default: true,
  }
  let published = false
  await page.addInitScript((id) => localStorage.setItem('papers.account-id', id), identity.id)
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url())
    if (url.pathname === '/api/account') {
      if (url.searchParams.get('path') === 'library')
        return route.fulfill({
          json: { accepted: [], conflicts: [], changes: [], more: false, cursor: 0 },
        })
      return route.fulfill({ json: identity })
    }
    return route.fulfill({
      json: {
        features,
        client_id: identity.id,
        models: published ? [remote] : [],
        uploads: [],
        active: [],
        recent: [],
      },
    })
  })
  await page.goto('/')
  await button(page, '翻译与任务').click()
  const base = page.locator('input[placeholder="https://api.example.com/v1"]')
  await base.fill('https://local.example.org/v1')
  const field = page.getByLabel('模型 ID', { exact: true })
  await field.fill('local-draft')
  published = true
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(page.getByLabel('常用配置')).toContainText('remote-model')
  await expect(base).toHaveValue('https://local.example.org/v1')
  await expect(field).toHaveValue('local-draft')
  await expect(page.getByLabel('设为账号默认模型')).not.toBeChecked()
  await button(page, '返回翻译').click()
  await expect(button(page, '在线链接')).toBeVisible()
})

test('sign-in from the reader restores the selected paper before mounting the order', async ({
  page,
}) => {
  const identity = { id: randomUUID(), name: '', email: 'reader@example.org' }
  const models = [
    {
      id: 'm' + randomUUID().replaceAll('-', ''),
      version: 1,
      label: 'Sample',
      model: 'sample',
      base_url: 'https://model.example.org/v1',
      reasoning: false,
      has_key: true,
      is_default: true,
    },
  ]
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url())
    const path = url.searchParams.get('path')
    const data =
      path === 'library'
        ? { cursor: 0, accepted: [], changes: [], conflicts: [], more: false }
        : url.pathname === '/api/translation'
          ? { client_id: identity.id, features, models, active: [], recent: [], uploads: [] }
          : identity
    if (path === 'library') {
      const req = route.request().postDataJSON()
      await route.fulfill({
        json: {
          ...data,
          accepted: req.edits.map((e: { mutation: string }, i: number) => ({
            mutation: e.mutation,
            revision: i + 1,
          })),
        },
      })
      return
    }
    await route.fulfill({ json: data })
  })
  await openPaper(page)
  await page.locator('.paper-actions').getByRole('button', { name: '翻译', exact: true }).click()
  await page.getByLabel('邮箱地址').fill(identity.email)
  await button(page, '发送验证码').click()
  await page.locator('input[autocomplete=one-time-code]').fill('123456')
  await button(page, '验证并登录').click()
  await expect(page.getByRole('dialog').locator('.service-title')).toContainText('Bayesian')
  await expect(page.getByText('核对原文摘要', { exact: true })).toBeVisible()
  await expect(button(page, '确认并开始翻译')).toBeDisabled()

  const d = page.getByRole('dialog')
  await d.getByRole('button', { name: 'PDF', exact: true }).click()
  const sources = d.getByRole('group', { name: '原文来源' })
  await expect(sources.locator('[aria-pressed=true]')).toHaveCount(1)
  await expect(sources.locator('[aria-pressed=true]')).toHaveText('出版方')
  const consent = d.getByLabel(/我有权处理/)
  await consent.check()
  await sources.getByRole('button', { name: '在线链接' }).click()
  await d.getByLabel('公开 PDF 链接').fill('https://example.org/paper.pdf')
  await expect(consent).not.toBeChecked()
  await consent.check()
  await sources.getByRole('button', { name: '本地文件' }).click()
  await expect(d.locator('input[type=file]')).toBeAttached()
  await expect(consent).toHaveCount(0)
  await sources.getByRole('button', { name: '在线链接' }).click()
  await expect(d.getByLabel('公开 PDF 链接')).toHaveValue('')
  await sources.getByRole('button', { name: '出版方' }).click()
  await expect(consent).not.toBeChecked()
})

test('an uncertain POST resolves once, and an absent submission never blocks another paper', async ({
  page,
}) => {
  const identity = { id: randomUUID(), name: '', email: 'reader@example.org' }
  const profile = {
    id: 'm' + randomUUID().replaceAll('-', ''),
    version: 1,
    label: 'Session',
    base_url: 'https://api.example.org/v1',
    model: 'example',
    reasoning: false,
    has_key: true,
    is_default: true,
  }
  let posts = 0,
    checked = 0
  let key = ''
  let accepted: ReturnType<typeof initial> | undefined
  await page.addInitScript((id) => localStorage.setItem('papers.account-id', id), identity.id)
  await page.route('**/api/**', async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      path = url.searchParams.get('path')!
    const body = request.postDataJSON()
    if (url.pathname === '/api/account') {
      if (path === 'library')
        return route.fulfill({
          json: {
            accepted: body.edits.map((r: { mutation: string }, i: number) => ({
              mutation: r.mutation,
              revision: body.cursor + i + 1,
            })),
            conflicts: [],
            changes: [],
            cursor: body.cursor + body.edits.length,
            more: false,
          },
        })
      return route.fulfill({ json: identity })
    }
    if (path === 'session')
      return route.fulfill({
        json: {
          features,
          client_id: identity.id,
          models: [profile],
          uploads: [],
          active: accepted ? [accepted] : [],
          recent: [],
        },
      })
    if (path === 'translations' && request.method() === 'POST') {
      posts++
      key = request.headers()['idempotency-key']!
      if (posts === 1) return route.fulfill({ status: 503, json: { code: 'CLOUD_UNAVAILABLE' } })
      accepted = initial(randomUUID(), orderFor(body.order, profile), Date.now())
      return route.abort('failed')
    }
    if (path === 'operations/' + key + '/resolve' && request.method() === 'POST') {
      checked++
      return route.fulfill({
        json: accepted
          ? { id: accepted.id, kind: 'translation', state: 'accepted', task: accepted }
          : { id: null, kind: 'translation', state: 'not_accepted' },
      })
    }
    if (accepted && path === 'translations/' + accepted.id) return route.fulfill({ json: accepted })
    await route.fulfill({ status: 404, json: { code: 'NOT_FOUND' } })
  })
  await openPaper(page)
  await page.locator('.paper-actions').getByRole('button', { name: '翻译', exact: true }).click()
  const consent = page.getByLabel(/我有权处理所选内容/)
  await consent.check()
  await button(page, '确认并开始翻译').click()
  await expect(page.getByText(/已核实这次提交未受理/)).toBeVisible()
  await expect(page.locator('.recovery')).toHaveCount(0)
  await button(page, '关闭').last().click()
  await page.goto('/#/search?s=' + features.snapshot + '&venue=icml&paper=icml-2024-35052')
  await expect(page.locator('#reader-title')).toContainText('DoRA')
  await page.locator('.paper-actions').getByRole('button', { name: '翻译', exact: true }).click()
  await expect(page.locator('.recovery')).toHaveCount(0)
  await consent.check()
  await button(page, '确认并开始翻译').click()
  await expect(page.locator('.job-heading')).toContainText('DoRA')
  await expect(page.locator('.recovery')).toHaveCount(0)
  await page.setViewportSize({ width: 320, height: 710 })
  await page.goto('/')
  const shortcut = page.locator('.header-actions .job-link')
  await expect(shortcut).toBeVisible()
  await expect(shortcut).toHaveAccessibleDescription('等待处理')
  expect(await page.evaluate(() => document.body.scrollWidth <= innerWidth)).toBeTruthy()
  await shortcut.click()
  await expect(page.locator('.job-heading')).toContainText('DoRA')
  expect({ posts, checked }).toEqual({ posts: 2, checked: 2 })
})

test('a phone verifies the inline summary and syncs excerpts with their translation label', async ({
  page,
  person,
  sql,
}) => {
  const formula = '$\\sigma_i^2$'
  const profile = {
    id: 'm' + randomUUID().replaceAll('-', ''),
    version: 1,
    model: 'sample',
    label: 'Sample',
    base_url: 'https://model.example.org/v1',
    reasoning: false,
    is_default: true,
    has_key: true,
  }
  const text = Buffer.from(
    JSON.stringify({
      title: '贝叶斯神经网络',
      abstract: '核验摘要字节并保留数学记号 ' + formula + '。',
      target_language: 'zh-CN',
    }),
  )
  const checksum = createHash('sha256').update(text).digest('hex')
  let reads = 0
  let published: ReturnType<typeof initial> | undefined
  await page.setViewportSize({ width: 390, height: 844 })
  await page.addInitScript((id) => localStorage.setItem('papers.account-id', id), person.id)
  await page.route('**/api/**', async (r) => {
    const req = r.request(),
      url = new URL(req.url()),
      path = url.searchParams.get('path')
    if (path === 'library') return r.fulfill({ json: await sync(person.id, req.postDataJSON()) })
    if (url.pathname === '/api/account') return r.fulfill({ json: person })
    if (path === 'session')
      return r.fulfill({
        json: {
          features,
          client_id: person.id,
          models: [profile],
          active: [],
          recent: published ? [published] : [],
          uploads: [],
        },
      })
    if (path === 'translations' && req.method() === 'POST') {
      const item = initial(randomUUID(), orderFor(req.postDataJSON().order, profile), Date.now())
      published = {
        ...item,
        status: 'succeeded',
        artifact_state: 'available',
        available_outputs: ['text'],
        quality: {
          level: 'review',
          reasons: [{ code: 'result_assignment', fields: ['abstract'] }],
          page_mapping: [],
          semantic_review: 'not_performed',
        },
        progress: { percent: 100, stage: 'done' },
      }
      return r.fulfill({ status: 202, json: published })
    }
    if (published && path === 'translations/' + published.id) return r.fulfill({ json: published })
    if (published && path === 'translations/' + published.id + '/artifacts/text') {
      expect(req.headers()['x-acp-account']).toBe(person.id)
      return r.fulfill({
        contentType: 'application/json',
        body: text,
        headers: { 'X-Content-SHA256': ++reads === 1 ? '0'.repeat(64) : checksum },
      })
    }
    await r.fulfill({ status: 404, json: { code: 'NOT_FOUND' } })
  })
  await openPaper(page)
  await page.locator('.paper-actions').getByRole('button', { name: '翻译', exact: true }).click()
  await page.getByLabel(/我有权处理所选内容/).check()
  await button(page, '确认并开始翻译').click()
  await expect(page.getByText(/未通过完整性校验/)).toBeVisible()
  await expect(button(page, '对照阅读')).toHaveCount(0)
  await button(page, '获取译文').click()
  await button(page, '对照阅读').click()
  const paragraph = page.locator('.translation-block p.abstract')
  await expect(
    page
      .locator('.translation-block')
      .getByText('请对照原文，核对各项得分对应的方法或实验条件 · 摘要', { exact: true }),
  ).toBeVisible()
  await expect(paragraph).toContainText('核验摘要字节并保留数学记号')
  await expect
    .poll(
      async () =>
        (
          await sql`select value->'signals' signals from library
      where owner=${person.id} and collection='translations'`
        )[0]?.signals,
    )
    .toEqual([{ code: 'result_assignment', fields: ['abstract'] }])
  await expect(paragraph.locator('.tex')).toHaveAttribute('title', formula)
  expect(reads).toBe(2)
  await button(page, '浏览摘要公式').click()
  await expect(page.getByRole('dialog', { name: '机译公式' }).locator('code')).toHaveText(formula)
  await button(page, '摘录机译到笔记').click()
  const note = '【机器译文】“' + formula + '”\n'
  await expect(page.locator('#paper-notes')).toHaveValue(note)
  await page.locator('#paper-notes').blur()
  await expect
    .poll(
      async () =>
        (
          await sql`select value->>'note' note from library where owner=${person.id} and collection='papers'`
        )[0]?.note,
    )
    .toBe(note)
})

test('a completed shortcut reads the newest file retention after another device saves', async ({
  page,
}) => {
  const user = { id: randomUUID(), email: 'reader@example.org', name: '' }
  const job = initial(
    randomUUID(),
    {
      kind: 'pdf',
      source: { type: 'paper', paper_id: 'icml-2024-35052', snapshot: features.snapshot },
      provider_id: 'm' + randomUUID().replaceAll('-', ''),
      model: 'example',
      target_language: 'zh-CN',
      outputs: ['monolingual'],
      pages: 'all',
      rights_confirmed: true,
      limits: features.limits,
    },
    Date.now(),
  )
  const finishedAt = Date.now() + 1000
  const kept = new Date(finishedAt + 1000).toISOString()
  let readKept = false
  await page.addInitScript((id) => localStorage.setItem('papers.account-id', id), user.id)
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const url = new URL(req.url()),
      path = url.searchParams.get('path')
    if (url.pathname === '/api/account')
      return route.fulfill({
        json:
          path === 'library'
            ? { cursor: 0, accepted: [], changes: [], conflicts: [], more: false }
            : user,
      })
    if (path === 'session') {
      const watch = req.postDataJSON()?.watch ?? {}
      const fresh = watch[job.id] !== job.updated_at + '/' + job.artifact_state
      if (!fresh && job.updated_at === kept) readKept = true
      return route.fulfill({
        json: {
          features,
          client_id: user.id,
          models: [],
          uploads: [],
          active: fresh && job.status === 'queued' ? [job] : [],
          recent: fresh && job.status === 'succeeded' ? [job] : [],
        },
      })
    }
    if (path === 'translations/' + job.id) return route.fulfill({ json: job })
    return route.fulfill({ status: 404, json: { code: 'NOT_FOUND' } })
  })
  await page.setViewportSize({ width: 375, height: 785 })
  await page.goto('/')
  const shortcut = page.locator('.job-link')
  await expect(shortcut).toHaveAccessibleDescription('等待处理')
  const refresh = () => page.evaluate(() => window.dispatchEvent(new Event('focus')))
  job.status = 'succeeded'
  job.progress = { stage: 'done', percent: 100 }
  job.available_outputs = ['monolingual']
  job.artifact_state = 'available'
  job.updated_at = new Date(finishedAt).toISOString()
  job.expires_at = new Date(finishedAt + 604800000).toISOString()
  await refresh()
  await expect(shortcut).toHaveAccessibleDescription('翻译完成')
  job.expires_at = null
  job.updated_at = kept
  job.quality = {
    level: 'review',
    semantic_review: 'not_performed',
    page_mapping: [{ source_page: 1, output_page: 1 }],
    reasons: [{ code: 'upstream_fallback_used', source_pages: [1], output_pages: [1] }],
  }
  // Confirm the new revision has reached this tab before opening a detail.
  await expect
    .poll(async () => {
      await refresh()
      return readKept
    })
    .toBeTruthy()
  await expect(shortcut).toHaveAccessibleDescription('衔接待核对')
  await shortcut.click()
  await expect(page.locator('.quality-report')).toContainText('阅读提示')
  await expect(page.locator('.quality-report')).toContainText('核对前后衔接')
  await expect(page.getByText(/已保存到账号，删除前/)).toBeVisible()
  await expect(button(page, '长期保存')).toHaveCount(0)
})

// A two-page public fixture with a named jump, a chapter and a web link.
function paperPdf(prose = false, whole = false) {
  const lines = prose
    ? Array.from(
        { length: 8 },
        (_, i) =>
          '0 -11 Td (Test ' +
          (i + 1) +
          ' documents the temperature trace for a second observation of the sample.) Tj',
      ).join(' ')
    : '0 -16 Td (Robust inter-) Tj 0 -11 Td (pretability with PMI-) Tj 0 -11 Td (based metrics) Tj'
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R /Dests << /figure [4 0 R /XYZ 20 410 null] >> /Outlines 9 0 R >>',
    '<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 /MediaBox [0 0 310 480] /Resources << /Font << /F1 6 0 R >> >> >>',
    '<< /Type /Page /Parent 2 0 R /Contents 5 0 R /Annots [7 0 R 8 0 R] >>',
    '<< /Type /Page /Parent 2 0 R /Contents 11 0 R >>',
    'BT /F1 13 Tf 30 400 Td (See Figure 1) Tj 0 -30 Td (Web) Tj /F1 6 Tf ' + lines + ' ET',
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    '<< /Type /Annot /Subtype /Link /Rect [29 397 118 415] /Dest /figure >>',
    '<< /Type /Annot /Subtype /Link /Rect [29 367 71 385] /A << /S /URI /URI (https://example.org/paper) >> >>',
    '<< /Type /Outlines /First 10 0 R /Last 10 0 R /Count 1 >>',
    '<< /Title (Results) /Parent 9 0 R /Dest [4 0 R /Fit] >>',
    'BT /F1 13 Tf 30 400 Td (Figure 1) Tj 0 -100 Td (Table 2: Timing) Tj 80 -70 Td (x = b) Tj 150 0 Td (\\(3\\)) Tj ET',
  ]
  if (whole) {
    objects[1] = objects[1]!.replace('[3 0 R 4 0 R] /Count 2', '[12 0 R 3 0 R 4 0 R 13 0 R] /Count 4')
    objects.push(
      '<< /Type /Page /Parent 2 0 R /Contents 14 0 R >>',
      '<< /Type /Page /Parent 2 0 R /Contents 15 0 R >>',
      'BT /F1 13 Tf 30 400 Td (Title page) Tj ET',
      'BT /F1 13 Tf 30 400 Td (Source appendix) Tj ET',
    )
  }
  let s = '%PDF-1.7\n'
  let xref = 'xref\n0 ' + (objects.length + 1) + '\n0000000000 65535 f \n'
  for (const [i, entry] of objects.entries()) {
    xref += String(s.length).padStart(10, '0') + ' 00000 n \n'
    const body = entry.startsWith('BT')
      ? '<< /Length ' + entry.length + ' >>\nstream\n' + entry + '\nendstream'
      : entry
    s += i + 1 + ' 0 obj\n' + body + '\nendobj\n'
  }
  return Buffer.from(
    s +
      xref +
      'trailer\n<< /Root 1 0 R /Size ' +
      (objects.length + 1) +
      ' >>\nstartxref\n' +
      s.length +
      '\n%%EOF\n',
  )
}
const privateStore = 'https://sample.private.blob.vercel-storage.com/'
function grantUrl(owner: string, task: string, kind: 'monolingual' | 'bilingual' | 'original') {
  return (
    privateStore +
    jobPath(owner, task, randomUUID(), kind) +
    '?cache=0&vercel-blob-delegation=fixture&vercel-blob-signature=fixture'
  )
}

test('a phone opens the right PDF edition, follows a citation and returns without losing its position', async ({
  page,
  browserName,
  sql,
  person: identity,
}) => {
  const file = paperPdf()
  const digest = createHash('sha256').update(file).digest('hex')
  const item = initial(
    randomUUID(),
    {
      kind: 'pdf',
      source: { type: 'paper', paper_id: 'icml-2025-x5RQnF7Vw9', snapshot: features.snapshot },
      pages: 'all',
      model: 'sample',
      provider_id: 'personal',
      outputs: ['monolingual'],
      limits: features.limits,
      rights_confirmed: true,
      target_language: 'zh-CN',
    },
    100,
  )
  const full = {
    ...item,
    created_at: new Date(9 * 3600000).toISOString(),
    source_sha256: digest,
    source_pages: 2,
    available_outputs: ['monolingual'],
    status: 'succeeded',
    source_version: 'proceedings',
    profile_version: 2,
    artifact_state: 'available',
  }
  const earlier = { ...full, id: randomUUID(), created_at: new Date(8 * 3600000).toISOString() }
  const update = {
    ...full,
    id: randomUUID(),
    created_at: new Date(300).toISOString(),
    pages: { first: 1, last: 1 },
    repair_from: item.id,
  }
  const preprint = {
    ...update,
    id: randomUUID(),
    created_at: new Date(400).toISOString(),
    pages: { first: 2, last: 3 },
    source_pages: 4,
    source_version: 'preprint',
    source_sha256: 'b'.repeat(64),
    preprint_id: '2401.12345v2',
    quality: {
      level: 'review',
      semantic_review: 'not_performed',
      coverage: { required: 45, verified: 43, retained: 8, source_pages: 2, checked_pages: 2 },
      page_mapping: [
        { output_page: 1, source_page: 2 },
        { output_page: 2, source_page: 3 },
      ],
      reasons: [
        {
          code: 'alignment_unverified',
          source_pages: [3],
          output_pages: [2],
          unverified_block_count: 1,
          unverified_source_char_share: 0.032,
        },
        { code: 'pdf_math_symbols', source_pages: [2] },
        { code: 'terminology_incomplete' },
      ],
    },
    outputs: ['bilingual', 'monolingual'],
    available_outputs: ['bilingual', 'monolingual'],
    repair_from: undefined,
    model: 'other',
  }
  await page.addInitScript((id) => localStorage.setItem('papers.account-id', id), identity.id)
  // Independent of the worker, a transient PDF.js module failure should
  // recover without a second PDF transfer. Older engines can cache a failed import.
  let chunkRequests = 0
  if (browserName === 'chromium')
    await page.route(/\/assets\/pdf-[^/]+\.js$/, (r) =>
      ++chunkRequests === 1 ? r.abort('failed') : r.continue(),
    )
  // A failed worker load must not poison the page or download the private file again.
  await page.addInitScript(() => {
    let failures = 2,
      interrupt = false
    window.addEventListener('interrupt-next-page', () => {
      interrupt = true
    })
    window.Worker = class extends Worker {
      constructor(url: string | URL, options?: WorkerOptions) {
        super(
          String(url).includes('pdf.worker') && failures-- > 0 ? '/assets/missing-test-worker.mjs' : url,
          options,
        )
        if (String(url).includes('pdf.worker')) {
          const send = this.postMessage.bind(this)
          this.postMessage = (msg, transfer?: Transferable[] | StructuredSerializeOptions) => {
            if (interrupt && msg?.action === 'GetPage') {
              interrupt = false
              queueMicrotask(() => this.dispatchEvent(new Event('messageerror')))
              return
            }
            if (Array.isArray(transfer)) send(msg, transfer)
            else send(msg, transfer)
          }
          window.addEventListener('lose-renderer', () => this.dispatchEvent(new Event('messageerror')), {
            once: true,
          })
        }
      }
    }
  })
  const blob = privateStore + '**'
  let corrupt = true,
    deny = false,
    listFull = true,
    downloads = 0
  let unblock!: () => void
  const blocked = new Promise<void>((resolve) => {
    unblock = resolve
  })
  const fetched: string[] = []
  await page.route(blob, (r) => {
    downloads++
    return r.fulfill({
      contentType: 'application/pdf',
      headers: { 'Access-Control-Allow-Origin': '*' },
      body: file,
    })
  })
  await page.route('**/api/**', async (r) => {
    const req = r.request(),
      url = new URL(req.url()),
      path = url.searchParams.get('path')!
    if (url.pathname === '/api/account') {
      if (path !== 'library') return r.fulfill({ json: identity })
      expect(req.headers()['x-acp-account']).toBe(identity.id)
      return r.fulfill({ json: await sync(identity.id, req.postDataJSON()) })
    }
    if (path === 'session')
      return r.fulfill({
        json: {
          features,
          client_id: identity.id,
          models: [],
          active: [],
          recent: listFull ? [preprint, update, full, earlier] : [preprint, update, earlier],
          uploads: [],
        },
      })
    if (path.endsWith('/artifacts/monolingual') || path.endsWith('/artifacts/bilingual')) {
      fetched.push(path.split('/')[1]!)
      if (deny) {
        await blocked
        return r.fulfill({ status: 410, json: { code: 'ARTIFACT_UNAVAILABLE' } })
      }
      return r.fulfill({
        json: {
          url: grantUrl(
            identity.id,
            path.split('/')[1]!,
            path.endsWith('/bilingual') ? 'bilingual' : 'monolingual',
          ),
          bytes: file.length,
          sha256: corrupt ? '0'.repeat(64) : digest,
        },
      })
    }
    return r.fulfill({ status: 404, json: { code: 'NOT_FOUND' } })
  })
  await page.clock.install()
  await page.setViewportSize({ width: 320, height: 740 })
  await openPaper(page)
  const versions = page.getByLabel('选择译稿版本'),
    area = page.locator('.ready-translations'),
    open = area.getByRole('button', { name: '译文 PDF' })
  await expect(versions).toHaveValue(full.id)
  await expect(versions.locator('option')).toHaveCount(4)
  const stamp = area.locator('.edition-choice time')
  await expect(stamp).toHaveAttribute('datetime', full.created_at)
  const displayed = await stamp.innerText()
  await versions.selectOption(earlier.id)
  await expect(stamp).toHaveAttribute('datetime', earlier.created_at)
  await expect(stamp).not.toHaveText(displayed)
  await versions.selectOption(full.id)
  await expect(versions.locator('option').last()).toContainText('局部重译')
  await open.click()
  await expect(page.locator('.toast')).toBeVisible()
  await expect(page.locator('.pdf-reader')).toHaveCount(0)
  corrupt = false
  await page.route(blob, (r) => r.abort('internetdisconnected'), { times: 1 })
  await open.click()
  await expect(page.locator('.toast').filter({ hasText: '文件下载中断' })).toBeVisible()
  await expect(page.locator('.pdf-reader')).toHaveCount(0)
  await versions.selectOption(preprint.id)
  await expect(area.locator('.edition-choice span')).toContainText('预印本 arXiv 2401.12345v2')
  await expect(stamp).toHaveCount(0)
  await open.click()
  const reader = page.locator('.pdf-reader')
  await button(page, '重新加载').click({ timeout: 12000 })
  if (browserName === 'chromium') expect(chunkRequests).toBe(2)
  await expect(reader.locator('canvas[aria-label]')).toBeVisible()
  await expect(reader.locator('.pdf-context')).toContainText('2401.12345v2')
  await expect(reader.locator('.pdf-context')).toContainText('配置 v2')
  const transfers = fetched.length
  await expect(button(page, '译稿核对')).toHaveAttribute('aria-description', '本页有核对提示')
  await button(page, '译稿核对').click()
  const quality = page.getByRole('dialog', { name: '译稿核对' })
  await expect(quality).toContainText('未能自动确认')
  await expect(quality).toContainText('3.2%')
  await expect(quality).toContainText('术语表未完整生成')
  await expect(quality).toContainText('原文页码')
  await expect(quality).toContainText('数学符号可能缺失')
  await expect(quality.locator('.review-counts dd')).toHaveText(['2 / 2', '43 / 45', '8'])
  await expect(quality).toContainText('自动检查未评估语义准确性')
  const symbols = quality.getByRole('button', { name: /原文第 2 页.*译文 PDF.*1/ })
  await expect(symbols).toHaveAttribute('aria-current', 'page')
  await expect(quality.locator('.review-jump')).toHaveText(['2', '3'])
  await quality.getByRole('button', { name: /原文第 3 页.*译文 PDF.*2/ }).click()
  await expect(reader.locator('canvas[aria-label]')).toHaveAttribute('aria-label', '译文 PDF · 2')
  await button(page, '译稿核对').click()
  await expect(quality.locator('.review-jump')).toHaveText(['3', '2'])
  await expect(quality.locator('.review-jump[aria-current=page]')).toHaveText('3')
  await expect(symbols).not.toHaveAttribute('aria-current', 'page')
  await page.keyboard.press('Escape')
  await button(page, '返回跳转前的位置').click()
  await expect(reader.locator('canvas[aria-label]')).toHaveAttribute('aria-label', '译文 PDF · 1')
  expect(fetched).toHaveLength(transfers)
  await page.keyboard.press('Control+f')
  const field = reader.getByRole('searchbox', { name: '在 PDF 中查找' })
  await expect(field).toBeFocused()
  await field.fill('figure')
  const counter = reader.locator('.pdf-find [role=status]')
  await expect(counter).toHaveText('1 / 2')
  const picker = reader.getByRole('button', { name: '匹配列表' })
  const choices = reader.getByRole('region', { name: '匹配结果' })
  const passages = choices.getByRole('listitem').getByRole('button')
  await field.press('ArrowDown')
  await expect(passages.first()).toBeFocused()
  await expect(passages.first()).toHaveAttribute('aria-current', 'true')
  await expect(passages.first()).toContainText('原文第 2 页')
  await expect(passages.last()).toContainText('原文第 3 页')
  await page.keyboard.press('ArrowDown')
  await expect(passages.last()).toBeFocused()
  // Moving through the list must not move the PDF until a result is selected.
  await expect(page.getByLabel('PDF 页码')).toHaveValue('1')
  await page.keyboard.press('Enter')
  await expect(picker).toBeFocused()
  await expect(choices).toHaveCount(0)
  await expect(page.getByLabel('PDF 页码')).toHaveValue('2')
  await picker.click()
  await expect(passages.last()).toBeFocused()
  await passages.first().click()
  await expect(page.getByLabel('PDF 页码')).toHaveValue('1')
  await field.press('Enter')
  await expect(counter).toHaveText('2 / 2')
  await expect(reader.locator('canvas[aria-label]')).toHaveAttribute('aria-label', '译文 PDF · 2')
  await expect.poll(() => page.evaluate(() => CSS.highlights?.get('paper-active')?.size)).toBe(1)
  await field.press('Shift+Enter')
  await expect(counter).toHaveText('1 / 2')
  await expect(page.getByLabel('PDF 页码')).toHaveValue('1')
  await field.fill('other')
  await field.fill('interpretability with PMI-based')
  await expect(counter).toHaveText('1 / 1')
  await picker.click()
  await expect(choices.locator('mark')).toHaveText('interpretability with PMI-based')
  expect(await choices.locator('bdi').textContent()).toContain(
    'Robust interpretability with PMI-based metrics',
  )
  await page.keyboard.press('Escape')
  await expect(choices).toHaveCount(0)
  await expect(field).toBeVisible()
  // Highlight only the printed runs, including both original hyphens.
  await expect
    .poll(() =>
      page.evaluate(() =>
        Array.from(CSS.highlights.get('paper-active') ?? [], (range) => range.toString()).join(''),
      ),
    )
    .toBe('inter-pretability with PMI-based')
  const largeType = await page.addStyleTag({ content: 'html { font-size: 150% !important }' })
  await field.fill('obust')
  await expect(counter).toHaveText('1 / 1')
  await picker.click()
  await expect(choices.locator('mark')).toHaveText('obust')
  expect(await choices.locator('bdi').textContent()).toContain('Robust')
  expect(
    await field.evaluate((el) => el.clientWidth / parseFloat(getComputedStyle(el).fontSize)),
  ).toBeGreaterThanOrEqual(4)
  await page.keyboard.press('Escape')
  await largeType.evaluate((style) => {
    style.parentNode?.removeChild(style)
  })
  expect(await largeType.evaluate((style) => style.isConnected)).toBe(false)
  await field.fill('missing anchor')
  await expect(counter).toHaveText('无匹配')
  expect(await page.evaluate(() => CSS.highlights.has('paper-active'))).toBe(false)
  await field.press('Escape')
  await expect(field).toHaveCount(0)
  await expect(reader.getByRole('button', { name: '在 PDF 中查找' })).toBeFocused()
  await expect(reader).toBeVisible()
  const [saved] = await Promise.all([page.waitForEvent('download'), button(page, '下载 PDF').click()])
  expect(saved.suggestedFilename()).toContain(
    '-arXiv-2401.12345v2-2-3-v2-19700101T000000Z-monolingual.pdf',
  )
  await saved.delete()
  await expect(reader.locator('.pdf-links a')).toHaveAttribute('href', 'https://example.org/paper')
  await expect(reader.locator('.pdf-links a')).toHaveAttribute('rel', /noreferrer/)
  await reader.locator('.pdf-links button').click()
  await expect(reader.locator('canvas[aria-label]')).toHaveAttribute('aria-label', '译文 PDF · 2')
  await expect(reader.locator('.pdf-context')).toContainText('原文第 3 页')
  await button(page, '返回跳转前的位置').click()
  await expect(reader.locator('canvas[aria-label]')).toHaveAttribute('aria-label', '译文 PDF · 1')
  await button(page, '文档目录').click()
  const outline = page.getByRole('dialog', { name: '文档目录' })
  await expect(outline.getByRole('button', { name: '章节' })).toHaveAttribute('aria-pressed', 'true')
  await expect(outline.getByRole('button', { name: 'Results' })).toBeVisible()
  await outline.getByRole('button', { name: '图表' }).click()
  await expect(outline.getByRole('button', { name: /Table 2: Timing/ })).toBeVisible()
  await outline.getByRole('button', { name: '公式' }).click()
  const equation = outline.getByRole('button', { name: /公式 \(3\)/ })
  await expect(equation).toContainText('原文 3')
  await equation.click()
  await expect(page.getByLabel('PDF 页码')).toHaveValue('2')
  await button(page, '返回跳转前的位置').click()
  await expect(page.getByLabel('PDF 页码')).toHaveValue('1')
  await button(page, '文档目录').click()
  await outline.getByRole('button', { name: 'Results' }).click()
  await expect(page.getByLabel('PDF 页码')).toHaveValue('2')
  await expect(reader.locator('canvas[aria-label]')).toHaveAttribute('aria-label', '译文 PDF · 2')
  await reader
    .locator('.pdf-selection span')
    .filter({ hasText: 'Figure 1' })
    .first()
    .evaluate((el) => {
      const range = document.createRange()
      range.selectNodeContents(el)
      const selection = window.getSelection()!
      selection.removeAllRanges()
      selection.addRange(range)
    })
  await button(page, '摘录到笔记').click()
  const notes = page.getByRole('dialog', { name: '论文笔记' })
  const noteField = notes.getByRole('textbox')
  await expect(noteField).not.toBeEditable()
  await expect(noteField).toHaveValue(/机器译文[^#]*2401\.12345v2 · 原文第 3 页】\s*“Figure 1”/)
  await notes.getByRole('button', { name: '编辑笔记', exact: true }).click()
  await expect(noteField).toBeEditable()
  await expect(noteField).toHaveValue(
    /机器译文.*2401\.12345v2.*#T[0-9a-f]{24} · 原文第 3 页】\s*“Figure 1”/,
  )
  const original = await noteField.inputValue()
  await noteField.fill(original + '\n复核图注')
  await notes.getByRole('button', { name: '预览', exact: true }).click()
  await expect(noteField).not.toBeEditable()
  await expect(noteField).toHaveValue(/^[^#]+“Figure 1”\s*复核图注$/u)
  await expect
    .poll(
      async () =>
        (
          await sql`select value->>'note' note from library where owner=${identity.id} and collection='papers'`
        )[0]?.note,
    )
    .toBe(original + '\n复核图注')
  await expect(notes.getByText('已同步', { exact: true })).toBeVisible()
  await notes.getByRole('button', { name: '关闭', exact: true }).click()
  await button(page, '返回跳转前的位置').click()
  await expect(page.getByLabel('PDF 页码')).toHaveValue('1')
  await button(page, '论文笔记').click()
  await expect(noteField).toHaveValue(/^[^#]+“Figure 1”\s*复核图注$/u)
  await notes.locator('summary').filter({ hasText: '回到摘录原页' }).click()
  await notes.getByRole('button', { name: /原文第 3 页.*Figure 1/ }).click()
  await expect(page.getByLabel('PDF 页码')).toHaveValue('2')
  await expect
    .poll(() =>
      page.evaluate(() =>
        Array.from(CSS.highlights.get('paper-quote') ?? [], (r) => r.toString()).join(''),
      ),
    )
    .toBe('Figure 1')
  await expect(button(page, '返回跳转前的位置')).toBeEnabled()
  const paints = await reader.evaluateHandle((el) => {
    const state = { empty: false }
    const observer = new MutationObserver(() => {
      if (!el.isConnected || !el.querySelector('canvas[aria-label]')) state.empty = true
    })
    observer.observe(el.parentElement!, { childList: true, subtree: true })
    return { state, observer }
  })
  const verified = downloads
  // Reading a section can take longer than the idle window. The visible
  // copy still has its verified bytes, even if the next grant is denied.
  await page.clock.fastForward(125000)
  // Lose GetPage for the incoming edition without a PDF.js reply.
  // Retry must release the swap lock and retain the visible edition.
  const switchPDF = button(page, '切换到双语 PDF')
  await page.evaluate(() => window.dispatchEvent(new Event('interrupt-next-page')))
  await switchPDF.click()
  await expect(button(page, '重新加载')).toBeVisible()
  await expect(reader.locator('canvas')).toHaveAttribute('aria-label', '译文 PDF · 2')
  await button(page, '重新加载').click()
  await expect(switchPDF).toBeEnabled()
  await expect(reader.locator('.pdf-viewport')).toHaveAttribute('aria-busy', 'false')
  await button(page, '切换到双语 PDF').click()
  await expect(reader.locator('canvas[aria-label]')).toHaveAttribute('aria-label', '双语 PDF · 2')
  await expect(reader.getByRole('button', { name: '译文', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  expect(await reader.evaluate((e) => e.scrollWidth <= e.clientWidth)).toBeTruthy()
  // Page one of this fixture has links only on the source side.
  // Tab must stay on the chosen side. Search may intentionally reveal
  // text from the opposite side without changing its PDF.js offsets.
  await button(page, '上一页').click()
  await expect(reader.locator('canvas')).toHaveAttribute('aria-label', '双语 PDF · 1')
  const sourceJump = reader.locator('.pdf-links button').first()
  await expect(sourceJump).toBeAttached()
  await expect(sourceJump).toBeHidden()
  const pageView = reader.locator('.pdf-viewport')
  const beforeTab = await pageView.evaluate((v) => v.scrollLeft)
  expect(beforeTab).toBeGreaterThan(0)
  await pageView.focus()
  await page.keyboard.press('Tab')
  await expect(sourceJump).not.toBeFocused()
  expect(await pageView.evaluate((v) => v.scrollLeft)).toBe(beforeTab)
  await button(page, '在 PDF 中查找').click()
  await field.fill('See Figure')
  await expect(button(page, '原文')).toHaveAttribute('aria-pressed', 'true')
  await expect(sourceJump).toBeVisible()
  await field.press('Escape')
  await button(page, '译文').click()
  await expect(sourceJump).toBeHidden()
  await button(page, '下一页').click()
  await expect(reader.locator('canvas')).toHaveAttribute('aria-label', '双语 PDF · 2')
  // This fixture serves the same verified bytes for both formats.
  // A denied grant must leave the active edition usable even on a cache hit.
  deny = true
  await button(page, '切换到译文 PDF').click()
  await expect.poll(() => fetched.length).toBe(transfers + 3)
  await expect(reader.locator('canvas')).toHaveAttribute('aria-label', '双语 PDF · 2')
  unblock()
  await expect(reader.getByRole('alert')).toContainText('文件已删除')
  await expect(reader.locator('canvas')).toHaveAttribute('aria-label', '双语 PDF · 2')
  expect(downloads).toBe(verified)
  deny = false
  await button(page, '切换到译文 PDF').click()
  await expect(reader.locator('canvas')).toHaveAttribute('aria-label', '译文 PDF · 2')
  expect(
    await paints.evaluate(({ state, observer }) => {
      observer.disconnect()
      return state.empty
    }),
  ).toBe(false)
  expect(downloads).toBe(verified)
  await expect(reader.getByRole('alert')).toHaveCount(0)
  await button(page, '关闭译稿').click()
  await expect(page.locator('#paper-notes')).toHaveValue(/机器译文.*原文第 3 页/)
  await expect(page.locator('#paper-notes')).toHaveValue(/^[^#]+“Figure 1”\s*复核图注$/u)
  await page.clock.fastForward(125000)
  await versions.selectOption(full.id)
  await open.click()
  await expect(page.getByLabel('PDF 页码')).toHaveValue('1')
  expect(fetched).toEqual([
    full.id,
    full.id,
    preprint.id,
    preprint.id,
    preprint.id,
    preprint.id,
    preprint.id,
    full.id,
  ])
  expect(downloads).toBe(verified + 1)
  await expect(reader.locator('.pdf-context time')).toHaveAttribute('datetime', full.created_at)
  expect(await reader.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBeTruthy()
  await button(page, '下一页').click()
  await expect(reader.locator('canvas')).toHaveAttribute('aria-label', '译文 PDF · 2')
  await button(page, '关闭译稿').click()
  await page.goto('/#/')
  const resume = page.locator('.resume-file button').first()
  await expect(resume).toContainText('会议论文集')
  await expect(resume).toContainText('原文第 2 页')
  await resume.click()
  await expect(reader.locator('canvas')).toHaveAttribute('aria-label', '译文 PDF · 2')
  expect(fetched.at(-1)).toBe(full.id)
  const scrollBox = reader.locator('.pdf-viewport')
  await page.setViewportSize({ width: 390, height: 940 })
  await button(page, '适应宽度').click()
  await expect(button(page, '整页')).toHaveAttribute('aria-pressed', 'true')
  // A 1.4x page just fits when a vertical scrollbar is present but
  // overflows as soon as it disappears. The old two-width loop would
  // replace the canvas and erase the text layer every animation frame.
  const chrome = await scrollBox.evaluate((v) => innerHeight - v.clientHeight)
  await page.setViewportSize({
    width: 390,
    height: chrome + 12 + Math.ceil(((390 - 12) * 1.4 * 480) / 310),
  })
  await button(page, '放大').click()
  await expect.poll(() => reader.locator('canvas').evaluate((c) => c.clientWidth)).toBeGreaterThan(440)
  await expect(scrollBox).toHaveAttribute('aria-busy', 'false')
  expect(
    await scrollBox.evaluate(async (v) => {
      const canvas = v.querySelector('canvas')
      for (let i = 0; i < 12; i++) await new Promise(requestAnimationFrame)
      return (
        canvas === v.querySelector('canvas') &&
        v.getAttribute('aria-busy') === 'false' &&
        !!v.querySelector('.pdf-selection span')
      )
    }),
  ).toBe(true)
  await button(page, '适应宽度').click()
  await expect(button(page, '整页')).toHaveAttribute('aria-pressed', 'true')

  // A late worker failure keeps the page visible. Retry needs no
  // second grant or transfer and restores the same page and scale.
  const grants = fetched.length
  await page.evaluate(() => window.dispatchEvent(new Event('lose-renderer')))
  await expect(reader.locator('canvas')).toHaveAttribute('aria-label', '译文 PDF · 2')
  await button(page, '重新加载').click()
  await expect(scrollBox).toHaveAttribute('aria-busy', 'false')
  await expect(reader.getByRole('alert')).toHaveCount(0)
  await expect(page.getByLabel('PDF 页码')).toHaveValue('2')
  expect(fetched.length).toBe(grants)

  await page.setViewportSize({ width: 1370, height: 900 })
  await expect(reader.locator('h2')).toBeVisible()
  const surface = reader.locator('.pdf-surface')
  await expect.poll(async () => (await surface.boundingBox())?.width).toBeGreaterThan(960)
  const part = reader.locator('.pdf-selection span').filter({ hasText: 'Figure 1' }).first()
  await part.dblclick()
  await expect(reader.getByRole('button', { name: '摘录到笔记' })).toBeVisible()
  await expect(reader.getByRole('button', { name: '缩小', exact: true })).toBeDisabled()

  // The proceedings file has left the recent window. A different job
  // for the same source must not displace the preprint we actually read.
  await button(page, '关闭译稿').click()
  listFull = false
  await page.reload()
  await expect(resume).toContainText('2401.12345v2')
  await expect(resume).toContainText('原文第 3 页')
  await resume.click()
  // Reloading also reinstates both worker faults. The browser handoff
  // must already point to page 2 of the excerpt before PDF.js recovers.
  await expect(reader.getByRole('alert')).toContainText('本页无法显示')
  await expect(reader.getByRole('link', { name: '在浏览器中打开' })).toHaveAttribute('href', /#page=2$/)
  await expect(page.getByLabel('PDF 页码')).toHaveValue('2')
  await expect(page.getByLabel('PDF 页码')).toBeDisabled()
  const reopened = fetched.length
  await button(page, '重新加载').click()
  await expect(reader.locator('canvas')).toHaveAttribute('aria-label', '译文 PDF · 2')
  await expect(page.getByLabel('PDF 页码')).toBeEnabled()
  expect(fetched).toHaveLength(reopened)
  expect(fetched.at(-1)).toBe(preprint.id)
})

test('a whole original and a translated range keep independent places and link source passages', async ({
  page,
  person,
  sql,
}) => {
  const source = paperPdf(false, true),
    part = paperPdf()
  const checksum = (data: Buffer) => createHash('sha256').update(data).digest('hex')
  const id = randomUUID()
  const job = {
    ...initial(
      id,
      {
        kind: 'pdf',
        source: { type: 'paper', paper_id: 'icml-2025-x5RQnF7Vw9', snapshot: features.snapshot },
        pages: { first: 2, last: 3 },
        model: 'sample',
        provider_id: 'personal',
        outputs: ['monolingual', 'bilingual'],
        limits: features.limits,
        rights_confirmed: true,
        target_language: 'zh-CN',
      },
      100,
    ),
    source_sha256: checksum(source),
    source_pages: 4,
    source_version: 'proceedings',
    status: 'succeeded',
    artifact_state: 'available',
    available_outputs: ['monolingual', 'bilingual'],
  }
  let mismatch = false
  let wrongRange = true
  const calls: string[] = []
  await page.addInitScript((id) => localStorage.setItem('papers.account-id', id), person.id)
  await page.route(privateStore + '**', (r) =>
    r.fulfill({
      contentType: 'application/pdf',
      headers: { 'Access-Control-Allow-Origin': '*' },
      body: wrongRange || new URL(r.request().url()).pathname.endsWith('/original.pdf') ? source : part,
    }),
  )
  await page.route('**/api/**', async (r) => {
    const req = r.request(),
      url = new URL(req.url()),
      path = url.searchParams.get('path')!
    if (url.pathname === '/api/account')
      return r.fulfill({ json: path === 'library' ? await sync(person.id, req.postDataJSON()) : person })
    if (path === 'session')
      return r.fulfill({
        json: { features, client_id: person.id, models: [], active: [], recent: [job], uploads: [] },
      })
    const kind = path.split('/').at(-1)
    if (
      path.startsWith('translations/' + id + '/artifacts/') &&
      (kind === 'original' || kind === 'monolingual' || kind === 'bilingual')
    ) {
      calls.push(kind)
      const file = wrongRange || kind === 'original' ? source : part
      return r.fulfill({
        json: {
          url: grantUrl(person.id, id, kind),
          bytes: file.length,
          sha256: mismatch ? checksum(part) : checksum(file),
          position: kind === 'original' ? { sha256: job.source_sha256, page: 3, at: 500 } : undefined,
        },
      })
    }
    return r.fulfill({ status: 404, json: { code: 'NOT_FOUND' } })
  })
  await openPaper(page)
  const reader = page.locator('.pdf-reader')
  const visible = (label: string) =>
    expect(reader.locator('canvas')).toHaveAttribute('aria-label', label)
  await page.locator('.ready-translations').getByRole('button', { name: '原文 PDF' }).click()
  await visible('原文 PDF · 3')
  await expect(page.getByLabel('PDF 页码')).toHaveAttribute('max', '4')
  await expect(reader.locator('.pdf-context')).not.toContainText('sample')
  await reader
    .locator('.pdf-selection span')
    .filter({ hasText: 'Figure 1' })
    .first()
    .evaluate((el) => {
      const range = document.createRange()
      range.selectNodeContents(el)
      const selection = window.getSelection()!
      selection.removeAllRanges()
      selection.addRange(range)
    })
  await button(page, '摘录到笔记').click()
  const notes = page.getByRole('dialog', { name: '论文笔记' })
  await notes.getByRole('button', { name: '编辑笔记', exact: true }).click()
  await expect(notes.getByRole('textbox')).toHaveValue(
    /#S[0-9a-f]{24}(?:\/[0-9]+)? · 原文第 3 页】\s*“Figure 1”/,
  )
  await expect(notes.getByText('已同步', { exact: true })).toBeVisible()
  await notes.getByRole('button', { name: '关闭', exact: true }).click()
  // Valid bytes and checksum still cannot prove the page mapping.
  await button(page, '切换到双语 PDF').click()
  await expect(reader.getByRole('alert')).toContainText('仍在阅读当前版本')
  await visible('原文 PDF · 3')
  wrongRange = false
  await page.setViewportSize({ width: 320, height: 740 })
  await button(page, '切换到双语 PDF').click()
  await visible('双语 PDF · 2')
  await expect(button(page, '原文')).toHaveAttribute('aria-pressed', 'true')
  await button(page, '上一页').click()
  await visible('双语 PDF · 1')
  await button(page, '论文笔记').click()
  await notes.locator('summary').filter({ hasText: '回到摘录原页' }).click()
  await notes.getByRole('button', { name: /原文第 3 页.*Figure 1/ }).click()
  await visible('双语 PDF · 2')
  await button(page, '切换到译文 PDF').click()
  await visible('译文 PDF · 2')
  await button(page, '论文笔记').click()
  await expect(notes.locator('summary').filter({ hasText: '回到摘录原页' })).toHaveCount(0)
  await notes.getByRole('button', { name: '关闭', exact: true }).click()
  mismatch = true
  await button(page, '切换到原文 PDF').click()
  await expect(reader.getByRole('alert')).toBeVisible()
  await visible('译文 PDF · 2')
  mismatch = false
  await button(page, '切换到原文 PDF').click()
  await visible('原文 PDF · 3')
  await button(page, '下一页').click()
  await visible('原文 PDF · 4')
  const outside = reader.locator('.pdf-context span')
  await expect(outside).toContainText('此页无译稿，切换至原文第 3 页')
  expect(
    await outside.evaluate(
      (el) => el.scrollHeight <= el.clientHeight && el.scrollWidth <= el.clientWidth,
    ),
  ).toBe(true)
  const change = button(page, '切换到译文 PDF · 原文第 3 页')
  await change.focus()
  await page.keyboard.press('Enter')
  await visible('译文 PDF · 2')
  await expect(button(page, '切换到原文 PDF')).toBeFocused()
  await expect(page.getByLabel('PDF 页码')).toHaveAttribute('max', '2')
  await button(page, '返回跳转前的位置').click()
  await visible('译文 PDF · 1')
  await button(page, '切换到原文 PDF').click()
  await visible('原文 PDF · 2')
  await button(page, '返回跳转前的位置').click()
  await visible('原文 PDF · 4')
  await button(page, '关闭原文').click()
  const history = async () =>
    (
      await sql`select value->'pdfPosition' as place from library
    where owner=${person.id} and collection='papers' and key='icml-2025-x5RQnF7Vw9'`
    )[0]?.place
  await expect.poll(history).toMatchObject({
    sha256: job.source_sha256,
    page: 4,
    others: [{ first: 2, last: 3, page: 2, copy: { kind: 'monolingual', id } }],
  })
  expect(await history()).not.toHaveProperty('copy')
  await page.goto('/#/')
  const resume = page.locator('.resume-file button').first()
  await expect(resume).toContainText('原文 PDF')
  await resume.click()
  await visible('原文 PDF · 4')
  expect(calls).toEqual([
    'original',
    'bilingual',
    'bilingual',
    'monolingual',
    'original',
    'original',
    'monolingual',
    'original',
    'original',
  ])
})

test('the PDF library reads across the recent window, requires a fresh grant, and drops removed files', async ({
  page,
  person,
}) => {
  const file = paperPdf(true)
  const hash = createHash('sha256').update(file).digest('hex')
  const make = (at: number) => ({
    ...initial(
      randomUUID(),
      {
        kind: 'pdf',
        source: { type: 'paper', paper_id: 'icml-2025-x5RQnF7Vw9', snapshot: features.snapshot },
        pages: 'all',
        model: 'sample',
        provider_id: 'personal',
        outputs: ['monolingual'],
        rights_confirmed: true,
        limits: features.limits,
        target_language: 'zh-CN',
      },
      at,
    ),
    source_sha256: hash,
    source_pages: 2,
    status: 'succeeded',
    available_outputs: ['monolingual'],
    artifact_state: 'available',
    source_version: 'proceedings',
    profile_version: 1,
    expires_at: null,
  })
  const old = {
    ...make(110),
    model: 'reference-model',
    expires_at: new Date(Date.now() + 86400000).toISOString(),
  }
  const newer = make(205)
  const separate = { ...make(210), model: 'unlinked-model', source_match: 'unconfirmed' }
  const expired = Array.from({ length: 39 }, (_, i) => ({
    ...make(300 + i),
    artifact_state: 'expired',
    available_outputs: [],
  }))
  let histories = 0
  let reads = 0,
    grants = 0,
    denied = false,
    removed = false,
    filtered = false
  await page.addInitScript((id) => localStorage.setItem('papers.account-id', id), person.id)
  await page.route(privateStore + '**', (r) => {
    reads++
    return r.fulfill({
      contentType: 'application/pdf',
      headers: { 'Access-Control-Allow-Origin': '*' },
      body: file,
    })
  })
  await page.route('**/api/**', async (r) => {
    const req = r.request(),
      u = new URL(req.url()),
      path = u.searchParams.get('path')
    if (u.pathname === '/api/account') {
      if (path !== 'library') return r.fulfill({ json: person })
      expect(req.headers()['x-acp-account']).toBe(person.id)
      return r.fulfill({ json: await sync(person.id, req.postDataJSON()) })
    }
    if (path === 'session')
      return r.fulfill({
        json: {
          features,
          client_id: person.id,
          models: [],
          active: [],
          recent: [...expired, newer],
          uploads: [],
          removed: removed ? [old.id] : [],
        },
      })
    if (path === 'translations') {
      if (u.searchParams.get('paper_id') === old.source.paper_id) histories++
      filtered = u.searchParams.get('ready') === 'pdf'
      return r.fulfill({ json: { items: [separate, newer, old], next_cursor: null } })
    }
    if (path === 'translations/' + separate.id + '/artifacts/monolingual')
      return r.fulfill({
        json: {
          url: grantUrl(person.id, separate.id, 'monolingual'),
          bytes: file.length,
          sha256: hash,
          position: {
            sha256: hash,
            page: 2,
            at: Date.now(),
            copy: { id: separate.id, kind: 'monolingual' },
          },
        },
      })
    if (path === 'translations/' + old.id + '/artifacts/monolingual') {
      grants++
      return denied
        ? r.fulfill({ status: 410, json: { code: 'ARTIFACT_UNAVAILABLE' } })
        : r.fulfill({
            json: {
              url: grantUrl(person.id, grants === 3 ? newer.id : old.id, 'monolingual'),
              bytes: file.length,
              sha256: hash,
              // The other device turned a page since our last foreground sync.
              position:
                grants === 2
                  ? { sha256: hash, page: 2, at: Date.now(), copy: { id: old.id, kind: 'monolingual' } }
                  : undefined,
            },
          })
    }
    if (path === 'translations/' + old.id + '/keep')
      return r.fulfill({ json: { ...old, updated_at: new Date().toISOString(), expires_at: null } })
    return r.fulfill({ status: 404, json: { code: 'NOT_FOUND' } })
  })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/#/search?s=' + features.snapshot + '&q=' + old.source.paper_id)
  const editions = page.getByLabel('选择译稿版本')
  await expect(editions.locator('option')).toHaveCount(2)
  expect(histories).toBe(1)
  await editions.selectOption(old.id)
  await page.locator('[data-open]').first().click()
  await expect(page.locator('.reader-page .edition-choice select')).toHaveValue(old.id)
  expect(histories).toBe(1)
  expect(grants).toBe(0)
  await page.goto('/#/library')
  await button(page, '译稿').click()
  const entries = page.locator('.pdf-entry')
  await expect(entries).toHaveCount(3)
  await expect(entries.first().locator('.pdf-stamp time').first()).toHaveText(/\d{2}:\d{2}/)
  expect(filtered).toBe(true)
  await page.getByLabel('查找 PDF 译稿').fill('reference-model')
  await expect(entries).toHaveCount(1)
  await button(page, '长期保存').click()
  await expect(entries.locator('.kept')).toHaveText('已长期保存')
  const open = entries.getByRole('button', { name: '译文 PDF' })
  for (let i = 0; i < 2; i++) {
    await open.click()
    await expect(page.locator('.pdf-reader canvas[aria-label]')).toBeVisible()
    await expect(page.getByLabel('PDF 页码')).toHaveValue(String(i + 1))
    if (i === 0) {
      const spans = page.locator('.pdf-selection span')
      // Every long line wraps, including the second half, which can
      // start within half a display pixel of the first half's edge.
      await expect.poll(() => spans.count()).toBeGreaterThanOrEqual(18)
      const rows = await spans.evaluateAll((nodes) =>
        nodes
          .filter((e) => e.textContent?.trim())
          .map((e) => {
            const r = e.getBoundingClientRect()
            return { left: r.left, right: r.right, text: e.textContent }
          }),
      )
      expect(rows.every((r) => r.left >= -1 && r.right <= 391)).toBeTruthy()
      expect(rows.map((r) => r.text).join('')).toContain('trace for a second observation')
      await button(page, '在 PDF 中查找').click()
      await page.getByRole('searchbox', { name: '在 PDF 中查找' }).fill('second observation')
      await expect(page.locator('.pdf-find [role=status]')).toHaveText('1 / 8')
      await page.keyboard.press('Escape')
    }
    await button(page, '关闭译稿').click()
    await expect(open).toBeFocused()
  }
  expect(grants).toBe(2)
  expect(reads).toBe(1)
  // Same account and the same cached bytes, but a different job's grant.
  await open.click()
  await expect(page.locator('.toast')).toContainText('未通过完整性校验')
  await expect(page.locator('.pdf-reader')).toHaveCount(0)
  expect(grants).toBe(3)
  expect(reads).toBe(1)
  denied = true
  await open.click()
  await expect.poll(() => grants).toBe(4)
  expect(reads).toBe(1)
  await expect(page.locator('.pdf-reader')).toHaveCount(0)
  removed = true
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(entries).toHaveCount(0)
  await expect(page.getByText('没有匹配的译稿')).toBeVisible()
  // The job is readable on its own, even if an old grant erroneously
  // supplies a bookmark. It must not inherit the catalog card or its page.
  await page.getByLabel('查找 PDF 译稿').fill('unlinked-model')
  await expect(entries).toHaveCount(1)
  await expect(entries).toContainText('论文关联未确认')
  await expect(entries.locator('.pdf-details b')).toHaveCount(0)
  await open.click()
  await expect(page.locator('.pdf-reader canvas[aria-label]')).toBeVisible()
  await expect(page.getByLabel('PDF 页码')).toHaveValue('1')
  await button(page, '关闭译稿').click()
})

test('retention shows the pending choice and restores the last confirmed setting on failure', async ({
  page,
}) => {
  const user = {
    id: randomUUID(),
    email: 'reader@example.org',
    name: '',
    preferences: { retain: false },
    preference_revision: 0,
  }
  await page.addInitScript((id) => localStorage.setItem('papers.account-id', id), user.id)
  let fail = false
  await page.route('**/api/**', async (route) => {
    const u = new URL(route.request().url()),
      path = u.searchParams.get('path')
    if (u.pathname === '/api/translation')
      return route.fulfill({
        json: {
          client_id: user.id,
          features,
          models: [],
          uploads: [],
          active: [],
          recent: [],
          account: user,
        },
      })
    if (path === 'library')
      return route.fulfill({
        json: { cursor: 0, accepted: [], conflicts: [], changes: [], more: false },
      })
    if (path === 'preferences') {
      await new Promise((resolve) => setTimeout(resolve, 180))
      if (fail) return route.fulfill({ status: 503, json: { code: 'DATABASE_UNAVAILABLE' } })
      const data = route.request().postDataJSON()
      expect(data.revision).toBe(user.preference_revision)
      user.preferences.retain = data.retain
      user.preference_revision++
    }
    await route.fulfill({ json: user })
  })
  await page.goto('/')
  await button(page, '我的账号').click()
  const field = page.getByLabel('默认长期保存新 PDF 译稿')
  await field.check()
  await expect(field).toBeChecked()
  await expect(page.getByText('译稿保存偏好已更新')).toBeVisible()
  fail = true
  await field.uncheck()
  await expect(page.getByText(/未完成，请检查网络/)).toBeVisible()
  await expect(field).toBeChecked()
})

test('account erasure protects an unsaved peer, offline edits and a new remote revision', async ({
  page,
  context,
  person,
  sql,
}) => {
  let offline = false,
    requests = 0,
    revoked = 0
  const owner = person.id
  const note = async () =>
    (
      await sql`select value->>'note' note from library where owner=${owner}
    and collection='papers'`
    )[0]?.note
  await context.route('**/api/**', async (route) => {
    const req = route.request(),
      url = new URL(req.url()),
      path = url.searchParams.get('path')
    if (url.pathname === '/api/translation')
      return route.fulfill({
        json: {
          client_id: owner,
          features,
          account: person,
          models: [],
          uploads: [],
          active: [],
          recent: [],
        },
      })
    if (path === 'library') {
      if (offline) return route.abort()
      return route.fulfill({ json: await sync(owner, req.postDataJSON()) })
    }
    if (path === 'code') return route.fulfill({ status: 204 })
    if (path === 'erase') {
      requests++
      expect(req.headers()['x-acp-account']).toBe(owner)
      const { revision } = req.postDataJSON()
      expect(Number.isSafeInteger(revision)).toBe(true)
      if (requests === 1) {
        // A device commits after the browser's final read, before the
        // server obtains the account lock. Use the real sync transaction.
        const [row] = await sql`select key,revision,value from library
          where owner=${owner} and collection='papers'`
        const result = await sync(owner, {
          cursor: revision,
          edits: [
            {
              table: 'papers',
              key: row!.key,
              base: Number(row!.revision),
              mutation: randomUUID(),
              value: {
                ...row!.value,
                note: 'new on device',
                version: row!.value.version + 1,
                modified: Date.now(),
              },
            },
          ],
        })
        expect(result.accepted).toHaveLength(1)
      }
      try {
        await eraseRecords(owner, revision, async () => {
          revoked++
        })
        return route.fulfill({ status: 204 })
      } catch (e) {
        if (!(e instanceof Error && e.message === 'LIBRARY_CHANGED')) throw e
        return route.fulfill({ status: 409, json: { code: e.message } })
      }
    }
    return route.fulfill({ json: person })
  })
  await openPaper(page)
  await page.locator('#paper-notes').fill('guest stays on this device')
  await expect(page.getByText('已保存在本机', { exact: true })).toBeVisible()
  await page.goto('/')
  await button(page, '登录').first().click()
  await page.getByLabel('邮箱地址').fill(person.email)
  await button(page, '发送验证码').click()
  await page.locator('[autocomplete=one-time-code]').fill('123456')
  await button(page, '验证并登录').click()
  await expect(page.locator('input[autocomplete=nickname]')).toBeEnabled()
  const peer = await context.newPage()
  await openPaper(peer)
  const editor = peer.locator('#paper-notes')
  await expect(editor).toHaveValue('')
  await editor.fill('original')
  await expect.poll(note).toBe('original')
  await page.getByText('导出资料与账号管理').click()
  const ask = async () => {
    await button(page, '获取验证码并删除账号数据').click()
    await page.locator('[autocomplete=one-time-code]').fill('123456')
  }
  const confirm = button(page, '永久删除账号数据')
  await ask()
  // Quota trouble leaves a real draft in the peer, before the IDB outbox.
  await peer.evaluate(() => {
    const put = IDBObjectStore.prototype.put
    IDBObjectStore.prototype.put = function (...args) {
      if (this.name === 'outbox' && args[0]?.value?.note === 'uncommitted')
        throw new DOMException('storage full', 'QuotaExceededError')
      return put.apply(this, args)
    }
  })
  await editor.fill('uncommitted')
  await expect(peer.getByText('保存失败', { exact: true })).toBeVisible()
  await confirm.click()
  await expect(page.getByText(/其他窗口可能还有未保存/)).toBeVisible()
  await expect(editor).toHaveValue('uncommitted')
  expect(requests).toBe(0)
  offline = true
  await editor.fill('saved offline')
  await expect(peer.getByText('已存本机，同步失败')).toBeVisible()
  await confirm.click()
  await expect(page.getByText('请先同步待提交的更改并处理冲突。')).toBeVisible()
  expect(requests).toBe(0)
  offline = false
  await confirm.click()
  const changed = page.getByText(/书库已更新，账号未删除/)
  await expect(changed).toBeVisible()
  expect(await note()).toBe('saved offline')
  expect(requests).toBe(0)
  await ask()
  await confirm.click()
  await expect(changed).toBeVisible()
  expect(requests).toBe(1)
  expect(revoked).toBe(0)
  await ask()
  await expect(editor).toHaveValue('new on device')
  await confirm.click()
  await expect(button(page, '登录').first()).toBeVisible()
  await expect(button(peer, '登录').first()).toBeVisible()
  expect(requests).toBe(2)
  expect(revoked).toBe(1)
  expect((await sql`select 1 from accounts where id=${owner}`).length).toBe(0)
  const databaseNames = () =>
    page.evaluate(async () => (await indexedDB.databases()).map((db) => db.name))
  await expect.poll(databaseNames).not.toContain('conference-papers:' + owner)
  expect(await databaseNames()).toContain('conference-papers')
  await expect(editor).toHaveValue('guest stays on this device')
  await peer.close()
})
