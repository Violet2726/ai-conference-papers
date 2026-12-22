import { test, expect } from '@playwright/test'
import { readFileSync } from 'node:fs'
const release = JSON.parse(readFileSync('dist/catalog.json', 'utf8'))
const example = JSON.parse(readFileSync('tests/sample/pin.json', 'utf8')).snapshot === release.snapshot
test.use({ trace: 'off' })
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
    await page.locator('[data-open]').first().click()
    await expect(page.locator('#reader-title')).toBeVisible()
  }
  await page.goto('/')
  await search('C++')
  await page.locator('#paper-notes').fill('Offline test')
  await page.locator('#paper-notes').blur()
  await expect(page.locator('.notes-area small')).toHaveText('已保存在本机')
  await page.locator('.reader-top').getByRole('button', { name: '返回列表', exact: true }).click()
  await expect(page.locator('.reader')).toHaveCount(0)
  await btn('设置').click()
  const started = Date.now()
  await btn('下载离线目录').click()
  if (!example) {
    await expect(dialog.locator('progress')).toBeVisible()
    await expect
      .poll(() => dialog.locator('progress').getAttribute('value'), { timeout: 30000 })
      .not.toBe('0')
    await btn('暂停').click()
    await btn('继续下载').click()
  }
  const complete = dialog.getByRole('status').filter({ hasText: '离线目录已就绪' })
  await expect(complete.or(dialog.getByRole('alert')).first()).toBeVisible({ timeout: 360000 })
  expect(await dialog.getByRole('alert').allInnerTexts()).toEqual([])
  await expect(complete).toBeVisible()
  await expect.poll(() => page.evaluate(() => Boolean(navigator.serviceWorker.controller))).toBe(true)
  console.log('installation ms', Date.now() - started)
  await context.setOffline(true)
  await page.reload()
  await expect(page.locator('#query')).toBeVisible()
  await search('C#')
  if (!example) {
    await expect(page.locator('.abstract')).toContainText('C#')
    await expect(page.locator('.abstract mark').first()).toHaveText('C#')
  }
  await context.setOffline(false)
  await btn('设置').click()
  await btn('移除离线目录').click()
  await btn('确认移除').click()
  await expect(btn('下载离线目录')).toBeVisible({ timeout: 30000 })
  await page.reload()
  await search('C++')
  await expect(page.locator('#paper-notes')).toHaveValue('Offline test')
  expect(errors).toEqual([])
})
