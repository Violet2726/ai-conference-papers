import { test, expect, type BrowserContext, type Page } from '@playwright/test'
import { randomBytes, randomUUID } from 'node:crypto'
import { database } from '../server/db.ts'
import { sync } from '../server/library.ts'
import { listModels, updateModel } from '../server/models.ts'
import { features } from '../server/policy.ts'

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
