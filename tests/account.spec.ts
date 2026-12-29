import { test, expect, type BrowserContext, type Page } from '@playwright/test'
import { randomBytes, randomUUID } from 'node:crypto'
import { database } from '../server/db.ts'
import { sync } from '../server/library.ts'
import { listModels, updateModel } from '../server/models.ts'
import { features, initial, orderFor } from '../server/policy.ts'

test.use({ trace: 'off', screenshot: 'off', video: 'off' })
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
  baseURL,
}) => {
  process.env.DATABASE_URL = process.env.ACP_TEST_DATABASE_URL
  process.env.ACP_KEY_VERSION = '1'
  process.env.ACP_KEY_V1 = randomBytes(32).toString('base64')
  const sql = database()
  const [person] =
    await sql`insert into accounts(subject,email) values(${randomUUID()},'reader@example.org') returning id,email,name`
  const owner = person!.id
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
    const phone = await device(390)
    await openPaper(phone)
    await expect(phone.locator('#paper-notes')).toHaveValue('desktop')
    await expect(button(phone, '移除标签 review')).toBeAttached()
    await phone.context().route('**/api/account?path=library', (r) => r.abort())
    await phone.locator('#paper-notes').fill('phone offline')
    await expect(phone.getByText('已存本机，等待同步')).toBeVisible()
    await desktop.locator('#paper-notes').fill('desktop edited')
    await expect.poll(note).toBe('desktop edited')
    await phone.context().unroute('**/api/account?path=library')
    await phone.evaluate(() => window.dispatchEvent(new Event('online')))
    await phone.goto('/')
    await button(phone, '我的').click()
    await expect(phone.getByText('同时编辑了同一条记录', { exact: false })).toBeVisible()
    await button(phone, '使用本机版本').click()
    await expect.poll(note).toBe('phone offline')
    await desktop.evaluate(() => window.dispatchEvent(new Event('focus')))
    await expect(desktop.locator('#paper-notes')).toHaveValue('phone offline')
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
    await button(phone, '在线链接').click()
    await phone.locator('input[type=url]').fill('https://arxiv.org/pdf/1706.03762')
    await expect(phone.getByText(/账号密钥/)).toBeVisible()
    await expect(phone.locator('input[type=password]')).toHaveCount(0)
    expect(await phone.evaluate(() => document.body.scrollWidth <= innerWidth)).toBeTruthy()
  } finally {
    for (const context of contexts) await context.close()
    await sql`delete from accounts where id=${owner}`
    await sql.end()
  }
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
  // Confirm the new revision has reached this tab before opening a detail.
  await expect
    .poll(async () => {
      await refresh()
      return readKept
    })
    .toBeTruthy()
  await shortcut.click()
  await expect(page.getByText(/已保存到账号，删除前/)).toBeVisible()
  await expect(button(page, '长期保存')).toHaveCount(0)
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
