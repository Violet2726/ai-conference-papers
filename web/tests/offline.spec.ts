import { test, expect } from '@playwright/test'
import { readFileSync } from 'node:fs'
const release = JSON.parse(readFileSync('dist/catalog.json', 'utf8'))
const example = JSON.parse(readFileSync('../.checks/example.json', 'utf8')).snapshot === release.snapshot
test.use({ trace: 'off' })
test('the server returns precisely the requested bytes of an immutable data pack', async ({
  request,
}) => {
  const offline = JSON.parse(readFileSync('dist/offline.json', 'utf8'))
  expect(offline.packs).toBe(release.packs)
  const file = offline.files.find(([name]: [string]) => name.endsWith('.bin'))
  expect(file).toBeTruthy()
  const url = '/' + file[0]
  const full = await request.get(url)
  const bytes = await full.body()
  expect(full.status()).toBe(200)
  expect(bytes.byteLength).toBe(file[2])
  expect(full.headers()['content-encoding']).toBeUndefined()
  const match = await request.get(url, { headers: { Range: 'bytes=11-25' } })
  expect(match.status()).toBe(206)
  expect(match.headers()['content-range']).toBe('bytes 11-25/' + bytes.length)
  expect(await match.body()).toEqual(bytes.subarray(11, 26))
  const over = await request.get(url, {
    headers: { Range: 'bytes=' + bytes.length + '-' + bytes.length },
  })
  expect(over.status()).toBe(416)
})

test('offline installation, disconnected reload, previously unopened paper and safe removal', async ({
  page,
  context,
  browserName,
}) => {
  test.setTimeout(480000)
  test.skip(
    !example && browserName !== 'chromium' && process.env.ACP_OFFLINE_ALL !== '1',
    'Full download runs once unless requested',
  )
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  const btn = (name: string) => page.getByRole('button', { name, exact: true })
  const dialog = page.getByRole('dialog')
  const search = async (q: string) => {
    await page.locator('#query').fill(q)
    await page.locator('#query').press('Enter')
    await expect.poll(() => new URLSearchParams(page.url().split('?')[1]).get('q')).toBe(q)
    const first = page.locator('[data-open]').first()
    if (example)
      await expect(first).toHaveAttribute('data-open', q === 'C++' ? 'iclr-2025-a' : 'iclr-2025-b')
    const target = await first.getAttribute('data-open')
    await first.click()
    await expect(page.locator('#reader-title')).toBeVisible()
    expect(new URLSearchParams(page.url().split('?')[1]).get('paper')).toBe(target)
  }
  await page.goto('/')
  await search('C++')
  await page.locator('#paper-notes').fill('Offline test')
  await page.locator('#paper-notes').blur()
  await expect(page.locator('.notes-area small')).toHaveText('已保存在本机')
  await page.locator('.reader-top').getByRole('button', { name: '返回列表', exact: true }).click()
  await expect(page.locator('.reader')).toHaveCount(0)
  await btn('设置').click()
  await page.getByRole('tab', { name: '离线与服务' }).click()
  const started = Date.now()
  await btn('下载离线目录').click()
  if (!example) {
    await expect(dialog.locator('progress')).toBeVisible()
    await expect
      .poll(() => dialog.locator('progress').getAttribute('value').then(Number), { timeout: 30000 })
      .toBeGreaterThan(0)
    await btn('暂停').click()
    await btn('继续下载').click()
  }
  const complete = dialog.getByRole('status').filter({ hasText: '离线目录已就绪' })
  await expect(complete.or(dialog.getByRole('alert')).first()).toBeVisible({ timeout: 360000 })
  expect(await dialog.getByRole('alert').allInnerTexts()).toEqual([])
  await expect(complete).toBeVisible()
  await expect.poll(() => page.evaluate(() => Boolean(navigator.serviceWorker.controller))).toBe(true)
  console.log('installation ms', Date.now() - started)
  const version = dialog.locator('.version-result')
  await btn('核对站点版本').click()
  await expect(version).toContainText('版本一致')
  await context.setOffline(true)
  await page.reload()
  await expect(page.locator('#query')).toBeVisible()
  await search('C#')
  if (!example) {
    await expect(page.locator('.abstract')).toContainText('C#')
    await expect(page.locator('.abstract mark').first()).toHaveText('C#')
  }
  await btn('设置').click()
  await page.getByRole('tab', { name: '离线与服务' }).click()
  await btn('核对站点版本').click()
  await expect(version).toContainText('现有离线副本已保留')
  await context.setOffline(false)
  await btn('核对站点版本').click()
  await expect(version).toContainText('版本一致')
  await btn('移除离线目录').click()
  await btn('确认移除').click()
  await expect(btn('下载离线目录')).toBeVisible({ timeout: 30000 })
  await page.reload()
  await search('C++')
  await expect(page.locator('#paper-notes')).toHaveValue('Offline test')
  expect(errors).toEqual([])
})

test('a late storage check cannot hide an active download or its pause button', async ({ page }) => {
  await page.addInitScript(() => {
    const keys = CacheStorage.prototype.keys
    CacheStorage.prototype.keys = async function () {
      CacheStorage.prototype.keys = keys
      const names = await keys.call(this)
      await new Promise<void>((resume) => {
        addEventListener('resume-check', () => resume(), { once: true })
        document.documentElement.dataset.check = 'pending'
      })
      return names
    }
  })
  await page.goto('/')
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  await button('设置').click()
  await page.getByRole('tab', { name: '离线与服务' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-check', 'pending')
  let release!: () => void
  const pending = new Promise<void>((resolve) => (release = resolve))
  await page.route('**/offline.json', async (r) => {
    await pending
    await r.abort()
  })
  try {
    const started = page.waitForRequest('**/offline.json')
    await button('下载离线目录').click()
    await started
    await page.keyboard.press('Escape')
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await expect(button('设置')).toHaveAttribute('aria-description', /离线下载/)
    await button('设置').click()
    await expect(page.getByRole('tab', { name: '离线与服务' })).toHaveAttribute('aria-selected', 'true')
    await page.evaluate(() => {
      dispatchEvent(new Event('resume-check'))
      return new Promise<void>((resolve) => requestAnimationFrame(() => resolve()))
    })
    await expect(page.getByRole('dialog').locator('progress')).toBeVisible()
    await expect(page.getByRole('dialog')).toContainText('正在读取离线文件清单')
    await button('暂停').click()
  } finally {
    release()
  }
  await expect(button('下载离线目录')).toBeVisible()
  await expect(page.getByRole('dialog').getByRole('alert')).toHaveCount(0)
})
