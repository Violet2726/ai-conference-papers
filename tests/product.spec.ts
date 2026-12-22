import { test, expect } from '@playwright/test'
import type { Page, Locator } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { AxeBuilder } from '@axe-core/playwright'
import { review } from '../src/data/exchange.ts'
import { queryFrom } from '../src/data/query.ts'
const pin = JSON.parse(readFileSync('dist/catalog.json', 'utf8'))
const example = pin.snapshot === JSON.parse(readFileSync('tests/sample/pin.json', 'utf8')).snapshot
const full = pin.release === 'data-2026.12.22-rc1'
const q = 'retrieval augmented generation'
const title = (p: Page) => p.locator('[data-open]')
const modal = (p: Page) => p.getByRole('dialog')
const btn = (root: Page | Locator, name: string) => root.getByRole('button', { name, exact: true })
async function lookup(page: Page, term = q) {
  await page.goto('/')
  const input = page.getByRole('searchbox', { name: '论文检索' })
  await input.fill(term)
  await input.press('Enter')
  await expect(title(page).first()).toBeVisible()
}
async function verifyAccessibility(page: Page) {
  const errors = (
    await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
      .analyze()
  ).violations
  expect(
    errors.map((v) => [v.id, v.impact, v.nodes.slice(0, 3).map((n) => [n.target, n.failureSummary])]),
  ).toEqual([])
}
async function downloadText(page: Page, target: Locator) {
  const [file] = await Promise.all([page.waitForEvent('download'), target.click()])
  return readFileSync(await file.path(), 'utf8')
}
test.beforeEach(({ page }) => {
  page.on('pageerror', (e) => {
    throw e
  })
})
test('find, move between titles, preview, save, take a note and return', async ({ page }) => {
  const network: string[] = []
  page.on('request', (r) => {
    if (
      r.url().startsWith('http') &&
      !r.url().startsWith(new URL(page.url() === 'about:blank' ? r.url() : page.url()).origin)
    )
      network.push(r.url())
  })
  await lookup(page)
  const rows = title(page)
  const first = await rows.first().innerText(),
    second = await rows.nth(1).innerText()
  await rows.first().focus()
  await page.keyboard.press('j')
  await expect(rows.nth(1)).toBeFocused()
  await page.keyboard.press('k')
  await page.keyboard.press('Space')
  await expect(page.locator('#reader-title')).toHaveText(first)
  await expect(page).not.toHaveURL(/paper=/)
  await page.keyboard.press('Escape')
  await expect(page.locator('#reader-title')).toHaveCount(0)
  await rows.first().click()
  await expect(page.locator('#reader-title')).toHaveText(first)
  await btn(page.locator('.reader-tools'), '收藏').click()
  await expect(btn(page.locator('.reader-tools'), '已收藏')).toBeVisible()
  await page.locator('#paper-notes').fill('private work — 张三 <b>not HTML</b>')
  await btn(page.locator('.stepper'), '下一篇').click()
  await expect(page.locator('#reader-title')).toHaveText(second)
  await expect(page.locator('#paper-notes')).toHaveValue('')
  await btn(page.locator('.stepper'), '上一篇').click()
  await expect(page.locator('#paper-notes')).toHaveValue(/private work/)
  await btn(page.locator('.reader-top'), '返回列表').click()
  await expect(page.locator('.reader')).toHaveCount(0)
  await expect(rows.first()).toBeFocused()
  await page.locator('.utilities button').filter({ hasText: '阅读清单' }).click()
  await expect(rows.first()).toHaveText(first)
  await page.reload()
  await expect(rows.first()).toHaveText(first)
  await rows.first().click()
  await expect(page.locator('#paper-notes')).toHaveValue(/private work/)
  expect(network).toEqual([])
})
test('cite, compare and export public results without personal data', async ({ page }) => {
  await lookup(page)
  await title(page).first().click()
  await page.locator('#paper-notes').fill('DO NOT SHARE')
  await btn(page.locator('.paper-actions'), '引用').click()
  await expect(modal(page).locator('textarea')).toHaveValue(/^@inproceedings/)
  const bib = await downloadText(page, btn(modal(page), '下载'))
  expect(bib).toContain('@inproceedings')
  expect(bib).not.toContain('DO NOT SHARE')
  await page.keyboard.press('Escape')
  await btn(page.locator('.reader-top'), '返回列表').click()
  await expect(page.locator('.reader')).toHaveCount(0)
  const cards = page.locator('.paper-row')
  for (const i of [0, 1]) await btn(cards.nth(i), '比较').click()
  await page.locator('.comparison-link').click()
  await expect(modal(page).locator('.compare-title')).toHaveCount(2)
  const first = await modal(page).locator('.compare-title').first().textContent()
  await page.setViewportSize({ width: 360, height: 800 })
  const phone = modal(page).locator('.comparison-mobile')
  await expect(phone.locator('article')).toHaveCount(2)
  await phone.getByRole('combobox').selectOption({ label: '作者' })
  await expect(phone.locator('.comparison-value')).toHaveCount(2)
  await phone.locator('article').nth(1).getByRole('button', { name: /^上移/ }).click()
  await expect(phone.locator('.compare-title').nth(1)).toHaveText(first!)
  await phone.getByRole('combobox').selectOption({ label: '摘要' })
  expect(await phone.evaluate((e) => e.scrollWidth <= e.clientWidth + 2)).toBe(true)
  await page.setViewportSize({ width: 1440, height: 900 })
  await expect(modal(page).getByRole('table')).toBeVisible()
  await page.keyboard.press('Escape')
  await page.reload()
  await expect(page.locator('.comparison-link')).toContainText('2')
  await btn(page, '导出结果').click()
  await modal(page).getByRole('combobox', { name: '文件格式' }).selectOption('jsonl')
  const file = await downloadText(page, modal(page).locator('.dialog-foot .primary'))
  expect(file).not.toContain('DO NOT SHARE')
  const ids = file
    .trim()
    .split('\n')
    .map((x) => JSON.parse(x).id)
  expect(ids).toEqual(await title(page).evaluateAll((ns) => ns.map((n) => n.getAttribute('data-open'))))
  await btn(page, '分享检索').click()
  const json = await downloadText(page, modal(page).getByRole('button', { name: /当前页/ }))
  expect(json).not.toContain('DO NOT SHARE')
  expect(JSON.parse(json).ids).toEqual(ids)
})
test('private backup restores into a new context, keeps existing notes and rejects edits', async ({
  page,
  browser,
}) => {
  await lookup(page)
  await title(page).first().click()
  await page.locator('#paper-notes').fill('Keep in backup')
  await page.locator('#paper-notes').blur()
  await expect(page.locator('.notes-area small')).toHaveText('已保存在本机')
  await btn(page, '设置').click()
  const data = await downloadText(page, btn(modal(page), '导出私人备份'))
  expect(data).toContain('Keep in backup')
  const second = await browser.newPage({ locale: 'zh-CN' })
  try {
    await second.goto('/')
    await btn(second, '设置').click()
    const upload = async (s: string) =>
      modal(second)
        .locator('input[type=file]')
        .setInputFiles({ name: 'library.json', mimeType: 'application/json', buffer: Buffer.from(s) })
    await upload(data.replace('Keep in backup', 'Edited'))
    await expect(modal(second).getByRole('alert')).toContainText('校验失败')
    await upload(data)
    await btn(modal(second), '确认恢复').click()
    await expect(modal(second).getByRole('status')).toContainText('已恢复')
    await upload(data)
    await btn(modal(second), '确认恢复').click()
    await expect(modal(second).getByRole('status')).toContainText('已恢复 0 项')
    await second.keyboard.press('Escape')
    await second.locator('a[href="#/library"]').click()
    await btn(second, '有笔记').click()
    await expect(second.locator('.row-note')).toHaveText('Keep in backup')
  } finally {
    await second.close()
  }
})
test('review reports duplicates, unknown and outside items without saving', async ({ page }) => {
  const selected = example ? 'iclr-2025-a' : full ? 'acl-2025-long.873' : ''
  test.skip(!selected, 'fixed example or full edition')
  const outside = example ? 'iclr-2025-c' : 'iclr-2023-r90KYcuB7JS'
  const doc = review(pin.snapshot, queryFrom({ q: example ? 'C++' : 'C#' }), [
    selected,
    selected,
    'iclr-2025-does_not_exist',
    outside,
  ])
  await page.goto('/')
  await btn(page, '更多').click()
  await btn(modal(page), '打开复核文件').click()
  const upload = async (data: unknown) =>
    modal(page)
      .locator('input')
      .setInputFiles({
        name: 'papers.json',
        mimeType: 'application/json',
        buffer: Buffer.from(JSON.stringify(data)),
      })
  await upload({ ...doc, note: 'must not import' })
  await expect(modal(page).getByRole('alert')).toContainText('复核文件')
  await upload({ ...doc, snapshot: '1'.repeat(64) })
  await expect(modal(page).locator('.notice')).toContainText('版本')
  await upload(doc)
  await expect(modal(page).locator('.facts dd')).toHaveText(['1', '1', '1', '1'])
  await btn(modal(page), '打开结果').click()
  await expect(title(page)).toHaveCount(1)
  await expect(title(page)).toHaveAttribute('data-open', selected)
  await expect(page.locator('.bookmark')).toHaveAttribute('aria-pressed', 'false')
  expect(page.url()).not.toContain(selected)
})
test('keyboard, logical order, contrast and names', async ({ page, browserName }) => {
  test.skip(browserName !== 'chromium', 'axe scan once')
  await page.goto('/')
  await expect(page.locator('#query')).toBeVisible()
  await verifyAccessibility(page)
  await page.keyboard.press('Control+k')
  await expect(page.locator('#query')).toBeFocused()
  await page.locator('#query').fill(q)
  await page.keyboard.press('Enter')
  await expect(page.locator('.source-action').first()).toBeVisible()
  await verifyAccessibility(page)
  await title(page).first().click()
  await expect(page.locator('#reader-title')).toBeVisible()
  await verifyAccessibility(page)
})
test('reading a published abstract and printing its bibliographic details', async ({
  page,
  browserName,
}) => {
  test.skip(!full, 'A published abstract with stable author order')
  await page.goto('/#/search?s=' + pin.snapshot + '&q=acl-2025-long.1106&paper=acl-2025-long.1106')
  const heading = page.locator('#reader-title')
  await expect(heading).toContainText('Visual Program Generation')
  await expect(page.locator('.author-list')).toContainText('Deokhyung Kang, Jeonghun Cho, Yejin Jeon')
  const body = page.locator('.abstract-block .abstract')
  const size = () => body.evaluate((el) => parseFloat(getComputedStyle(el).fontSize))
  const initial = await size()
  await btn(page, 'A+ 放大正文').click()
  await expect.poll(size).toBeGreaterThan(initial)
  await btn(page, 'A− 缩小正文').click()
  await expect.poll(size).toEqual(initial)
  if (browserName === 'chromium') await verifyAccessibility(page)
  await page.locator('#paper-notes').fill('Do not print this private note')
  await page.locator('#paper-notes').blur()
  await expect(page.locator('.notes-area small')).toHaveText('已保存在本机')
  await page.emulateMedia({ media: 'print' })
  await expect(heading).toBeVisible()
  await expect(body).toBeVisible()
  await expect(page.locator('.print-source')).toContainText('10.18653/v1/2025.acl-long.1106')
  await expect(page.locator('.print-source')).toBeVisible()
  await expect(page.locator('.notes-area')).toBeHidden()
  await expect(page.locator('.search-work')).toBeHidden()
  await page.emulateMedia({ media: 'screen' })
  await expect(page.locator('#paper-notes')).toHaveValue('Do not print this private note')
})
test('narrow screen filters, reader and focus restoration', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await lookup(page)
  await btn(page, '筛选').click()
  await expect(modal(page)).toBeVisible()
  await modal(page).getByLabel('只看未读').check()
  await expect(modal(page).getByRole('button', { name: /查看/ })).toBeEnabled()
  await page.keyboard.press('Escape')
  await expect(page.locator('.criteria')).toHaveCount(0)
  await title(page).first().click()
  await expect(page.locator('#reader-title')).toBeVisible()
  await expect(page.locator('.search-work')).not.toBeVisible()
  await btn(page.locator('.reader-top'), '返回列表').click()
  await expect(title(page).first()).toBeFocused()
  await page.setViewportSize({ width: 320, height: 680 })
  await expect
    .poll(() => page.locator('.results-scroll').evaluate((e) => e.scrollWidth - e.clientWidth))
    .toBeLessThanOrEqual(1)
})
