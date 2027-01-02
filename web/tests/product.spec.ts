import { test, expect } from '@playwright/test'
import type { Page, Locator } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { AxeBuilder } from '@axe-core/playwright'
import { review } from '../src/data/exchange.ts'
import { queryFrom } from '../../contracts/query.ts'
const pin = JSON.parse(readFileSync('dist/catalog.json', 'utf8'))
const example = pin.snapshot === JSON.parse(readFileSync('../.checks/example.json', 'utf8')).snapshot
import { full, expectedPage } from './production.ts'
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
  await page
    .getByRole('navigation', { name: '主导航' })
    .getByRole('link', { name: /阅读清单/ })
    .click()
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
  await modal(page).getByRole('combobox', { name: '比较内容' }).selectOption({ label: '作者' })
  await expect(phone.locator('.comparison-value')).toHaveCount(2)
  await phone.locator('article').nth(1).getByRole('button', { name: /^上移/ }).click()
  await expect(phone.locator('.compare-title').nth(1)).toHaveText(first!)
  await modal(page).getByRole('combobox', { name: '比较内容' }).selectOption({ label: '摘要' })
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
  await modal(page).getByRole('tab', { name: '资料与备份' }).click()
  const data = await downloadText(page, btn(modal(page), '导出私人备份'))
  expect(data).toContain('Keep in backup')
  const second = await browser.newPage({ locale: 'zh-CN' })
  try {
    await second.goto('/')
    await btn(second, '设置').click()
    await modal(second).getByRole('tab', { name: '资料与备份' }).click()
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
  await upload({ ...doc, ids: ['Not-a-paper'] })
  await expect(modal(page).getByRole('alert')).toContainText('复核文件')
  await upload({ ...doc, snapshot: '1'.repeat(64) })
  await expect(modal(page).locator('.notice')).toContainText('版本')
  const mixed = selected.replace(/^[^-]+/, (s) => s.toUpperCase())
  await upload({ ...doc, ids: [mixed, ...doc.ids!.slice(1)] })
  await expect(modal(page).locator('.facts dd')).toHaveText(['1', '1', '1', '1'])
  await btn(modal(page), '打开结果').click()
  await expect(title(page)).toHaveCount(1)
  await expect(title(page)).toHaveAttribute('data-open', selected)
  await expect(page.locator('.bookmark')).toHaveAttribute('aria-pressed', 'false')
  expect(page.url()).not.toContain(selected)
  await page.goto('/#/search?s=' + pin.snapshot + '&paper=' + mixed)
  await expect(page.locator('#reader-title')).toBeVisible()
  await expect(page).toHaveURL(
    (url) => new URLSearchParams(url.hash.split('?')[1]).get('paper') === selected,
  )
})
test('keyboard, logical order, contrast and names', async ({ page }) => {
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
test('reading a published abstract and printing its bibliographic details', async ({ page }) => {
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
  await verifyAccessibility(page)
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

test('finding a topic is local, selected topics survive preview and only the choices are shared', async ({
  page,
}) => {
  test.skip(!full, 'long topic lists in the pinned catalog')
  await page.setViewportSize({ width: 390, height: 844 })
  const q = 'large language models'
  await lookup(page, q)
  const start = page.url()
  const all = expectedPage({ q })
  await expect(page.locator('#view-title')).toHaveText(all.total.toLocaleString('en-US') + ' 篇论文')
  await btn(page, '筛选').click()
  const d = modal(page)
  const section = d.locator('details').filter({ hasText: '研究方向' })
  await section.locator('summary').click()
  const find = d.getByRole('searchbox', { name: '查找研究方向' })
  const apply = d.locator('.apply-filter .primary')
  await expect
    .poll(
      async () =>
        (await find.boundingBox())!.y + (await find.boundingBox())!.height <
        (await apply.boundingBox())!.y,
    )
    .toBe(true)
  await find.fill('NaTuraL language')
  const choices = section.getByRole('checkbox')
  await expect(choices).toHaveCount(3)
  await choices.first().check()
  await expect(apply).toHaveText('查看 768 篇')
  await expect(choices.first()).toBeInViewport()
  await choices.nth(1).check()
  await expect(apply).toHaveText('查看 809 篇')
  await find.fill('unknown-local-key')
  await expect(section.getByRole('status')).toHaveText('没有匹配的选项')
  await find.press('Escape')
  await expect(find).toBeFocused()
  await expect(find).toHaveValue('')
  await expect(section.locator('input:checked')).toHaveCount(2)
  await find.fill('local-only')
  expect(page.url()).toBe(start)
  await apply.click()
  const heading = page.locator('#view-title')
  await expect(heading).toHaveText('809 篇论文')
  const params = new URLSearchParams(page.url().split('?')[1])
  expect(params.getAll('topic').sort()).toEqual([
    'Natural Language Processing',
    'Speech & Natural Language Processing',
  ])
  expect(page.url()).not.toContain('local-only')
  await page.goBack()
  await expect(title(page).first()).toHaveAttribute('data-open', all.ids[0]!)
  await page.setViewportSize({ width: 1366, height: 768 })
  const rail = page.locator('.rail')
  await rail.locator('summary').filter({ hasText: '研究方向' }).click()
  const search = rail.getByLabel('查找研究方向')
  await search.fill('natural language')
  await btn(rail, '清空').click()
  await expect(search).toBeFocused()
  await expect(search).toHaveValue('')
  const expanded = rail.locator('details').filter({ hasText: '研究方向' })
  await expanded.locator('.more').press('Enter')
  await expect(expanded.getByRole('checkbox').nth(6)).toBeFocused()
})

test('an immediate Enter in the author field submits the name while the preview is pending', async ({
  page,
}) => {
  test.skip(!full, 'known author in the pinned catalog')
  await page.setViewportSize({ width: 390, height: 844 })
  await lookup(page, 'optimal transport')
  await btn(page, '筛选').click()
  const author = modal(page).getByRole('searchbox', { name: '作者' })
  await author.fill('Pankaj Agarwal')
  await author.press('Enter')
  await expect(modal(page)).toHaveCount(0)
  await expect(page.locator('#view-title')).toHaveText('3 篇论文')
  await expect(title(page).first()).toHaveAttribute('data-open', 'neurips-2025-iehVIoSDzu')
})

async function pasteTitle(input: Locator, value: string) {
  await input.evaluate((el, text) => {
    const event = new Event('paste', { cancelable: true, bubbles: true })
    Object.defineProperty(event, 'clipboardData', { value: { getData: () => text } })
    el.dispatchEvent(event)
  }, value)
}
test('a compact typeset name can be read, shared and recovered in the private list', async ({
  page,
}) => {
  test.skip(!full, 'Typeset names in the published catalog')
  await page.setViewportSize({ width: 390, height: 844 })
  const math: string[] = []
  page.on('request', (r) => {
    if (/\/(?:katex|typeset)[_-]/i.test(r.url())) math.push(r.url())
  })
  await lookup(page, 'K2VAE')
  const id = 'icml-2025-71Mm8GDGYd'
  await expect(title(page)).toHaveAttribute('data-open', id)
  const search = page.locator('#query')
  await expect(search).toHaveValue('K²VAE')
  await expect(title(page).locator('sup')).toHaveText('2')
  expect(await copyRange(title(page).locator('.rich'))).toMatch(/^\$K\^2\$VAE:/)
  expect(math).toEqual([])
  const found = page.url()
  expect(new URLSearchParams(found.split('?')[1]).get('q')).toBe('title:"$K^2$VAE"')
  await page.reload()
  await expect(title(page)).toHaveAttribute('data-open', id)
  await expect(search).toHaveValue('K²VAE')
  await search.press('Enter')
  await expect(search).toHaveValue('K²VAE')
  await expect(page).toHaveURL(found)
  await title(page).click()
  await btn(page.locator('.reader-tools'), '收藏').click()
  await expect(btn(page.locator('.reader-tools'), '已收藏')).toBeVisible()
  await page.goto('/#/library')
  const input = page.getByLabel('清单内查找')
  await input.fill('K²VAE')
  await expect(title(page)).toHaveAttribute('data-open', id)
  await input.fill('K₂VAE')
  await expect(title(page)).toHaveCount(0)
  await page.goto(found.split('?')[0] + '?s=' + pin.snapshot + '&q=K2VAE')
  await expect(page.locator('#query')).toHaveValue('K2VAE')
  await expect(title(page)).toHaveCount(0)
  await page.locator('#query').press('Enter')
  await expect(title(page)).toHaveAttribute('data-open', id)
})
test('pasted title, scoped phrase, advanced query and an author pivot on a phone', async ({ page }) => {
  test.skip(!full, 'Real titles and counts in the pinned catalog')
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  const input = page.locator('#query')
  const field = page.getByLabel('检索字段')
  const literal =
    'RAGTruth: A Hallucination Corpus for Developing Trustworthy Retrieval-Augmented Language Models'
  await pasteTitle(input, literal.replace(' for ', '\r\nfor '))
  await expect(input).toHaveValue(literal)
  await input.press('Enter')
  await expect(title(page)).toHaveCount(1)
  await expect(field).toHaveValue('title')
  await expect(title(page)).toHaveAttribute('data-open', 'acl-2024-long.585')
  const params = () => new URLSearchParams(page.url().split('?')[1])
  expect(params().get('q')).toBe('title:"' + literal + '"')
  await title(page).click()
  const paper = page.url()
  const author = page.locator('.author-list').getByRole('link', { name: 'Cheng Niu' })
  await expect(author).toHaveAttribute('href', '#/search?s=' + pin.snapshot + '&author=Cheng+Niu')
  await author.click()
  await expect(title(page)).toHaveCount(6)
  await expect(page.locator('.reader')).toHaveCount(0)
  expect(params().get('author')).toBe('Cheng Niu')
  expect(params().has('q')).toBe(false)
  await page.goBack()
  await expect(page).toHaveURL(paper)
  await expect(page.locator('#reader-title')).toHaveText(literal)
  await btn(page.locator('.stepper'), '返回列表').click()
  await field.selectOption('title')
  await input.fill('Learning Noisy OR Bayesian Networks with Max-Product Belief Propagation')
  await input.press('Enter')
  await expect(title(page).first()).toHaveAttribute('data-open', 'icml-2023-25126')
  await btn(page, '清空输入').click()
  const query = 'title:hallucination RAG'
  await input.fill(query)
  await input.press('Enter')
  await expect(title(page)).toHaveCount(expectedPage({ q: query }).ids.length)
  expect(params().get('q')).toBe(query)
  await expect(field).toHaveValue('')
  await input.fill('title:"unclosed field')
  await input.press('Enter')
  await expect(page.getByRole('alert')).toContainText('检查检索式')
  await expect(btn(page, '重试')).toHaveCount(0)
  await expect(title(page)).toHaveCount(0)
  await btn(page, '修改检索词').click()
  await expect(input).toBeFocused()
  await input.fill('检索增强生成 幻觉评估')
  await input.press('Enter')
  await expect(page.locator('.blank')).toContainText('英文术语')
  await expect(btn(page, '结果操作')).toHaveCount(0)
})

test('reading a comparison keeps order, returns to the source list and exports only public IDs', async ({
  page,
}) => {
  await lookup(page)
  const rows = page.locator('.paper-row')
  const titles = title(page)
  const ids = await titles.evaluateAll((ns) => ns.slice(0, 2).map((n) => n.getAttribute('data-open')))
  const source = page.url()
  const first = await titles.first().innerText()
  const second = await titles.nth(1).innerText()
  for (const n of [0, 1]) await btn(rows.nth(n), '比较').click()
  await page.locator('.comparison-link').click()
  const choices = modal(page).locator('.compare-title')
  const pads = modal(page).getByRole('textbox')
  await btn(modal(page), '显示本机笔记').click()
  await expect(pads).toHaveCount(2)
  await expect(pads.last()).toHaveAccessibleName('笔记 · ' + second)
  await pads.last().fill('private comparison 2')
  await btn(modal(page), '摘要').click()
  await expect(pads).toHaveCount(0)
  await choices.first().click()
  await expect(page.locator('#reader-title')).toHaveText(first)
  expect(page.url().endsWith('#/compare')).toBe(true)
  await page.locator('#paper-notes').fill('private comparison 3')
  await page.locator('#paper-notes').blur()
  await expect(page.locator('.notes-area small')).toHaveText('已保存在本机')
  await btn(page.locator('.stepper'), '下一篇').click()
  await expect(page.locator('#reader-title')).toHaveText(second)
  await expect(page.locator('#paper-notes')).toHaveValue('private comparison 2')
  await btn(page.locator('.stepper'), '返回比较').click()
  await expect(choices).toHaveCount(2)
  await expect(page).toHaveURL(source)
  await expect(pads).toHaveCount(0)
  await btn(modal(page), '显示本机笔记').click()
  await expect(pads.first()).toHaveValue('private comparison 3')
  await expect(pads.last()).toHaveValue('private comparison 2')
  await btn(modal(page), '导出').click()
  await expect(modal(page).getByLabel('导出范围')).toHaveValue('compare')
  const doc = await downloadText(page, btn(modal(page), '下载这些论文的复核文件'))
  expect(JSON.parse(doc).ids).toEqual(ids)
  expect(doc).not.toContain('private comparison')
  await btn(modal(page), '取消').click()
  await expect(pads).toHaveCount(0)
  await choices.last().click()
  await expect(page.locator('#reader-title')).toHaveText(second)
  await page.goBack()
  await expect(choices).toHaveCount(2)
  await page.keyboard.press('Escape')
  await expect(page).toHaveURL(source)
  await expect(titles.first()).toBeVisible()
})

test('reading queue distinguishes visits from deliberate marks and retains them when history is cleared', async ({
  page,
}) => {
  await lookup(page)
  const papers = page.locator('.paper-row')
  const back = btn(page.locator('.stepper'), '返回列表')
  for (const i of [0, 1]) await papers.nth(i).locator('.bookmark').click()
  await title(page).first().click()
  await expect(page.locator('#reader-title')).toBeVisible()
  await back.click()
  await expect(page.locator('.read-tag')).toHaveCount(0)
  await papers
    .first()
    .getByRole('button', { name: /^更多操作/ })
    .click()
  await btn(modal(page), '标为已读').click()
  await expect(page.locator('.read-tag')).toHaveCount(1)
  await page
    .getByRole('navigation', { name: '主导航' })
    .getByRole('link', { name: /阅读清单/ })
    .click()
  await expect(papers).toHaveCount(2)
  await btn(page, '只看未读').click()
  await expect(papers).toHaveCount(1)
  await title(page).click()
  await btn(page.locator('.reader-end'), '标为已读').click()
  await expect(btn(page.locator('.reader-end'), '标为未读')).toBeVisible()
  await back.click()
  await btn(page, '查看全部收藏').click()
  await expect(page.locator('.read-tag')).toHaveCount(2)
  await btn(page, '备份与恢复').click()
  await expect(modal(page).getByRole('tab', { name: '资料与备份' })).toHaveAttribute(
    'aria-selected',
    'true',
  )
  await btn(modal(page), '清除历史记录').click()
  await btn(modal(page), '确认清除').click()
  await expect(modal(page)).toContainText('已清除所选记录')
  await page.keyboard.press('Escape')
  await page.reload()
  await expect(page.locator('.read-tag')).toHaveCount(2)
  await btn(page, '最近阅读').click()
  await expect(papers).toHaveCount(0)
})

test('notebook links, local note search and the public export are separate', async ({ page }) => {
  await lookup(page)
  const titles = title(page)
  const id = await titles.first().getAttribute('data-open')
  const last = await titles.nth(1).getAttribute('data-open')
  await titles.first().click()
  const note = page.locator('#paper-notes')
  const saved = page.locator('.notes-area small')
  const privateText =
    'Review '.repeat(75) +
    'group meeting 候选\n📐 $\\sum_{i=1}^{n} x_i$ <b>标签</b> **A** \\url{https://example.org}'
  await note.fill(privateText)
  await note.blur()
  await expect(saved).toHaveText('已保存在本机')
  await btn(page.locator('.notes-area'), '预览').click()
  const reading = page.locator('.note-reading')
  await expect(reading.locator('.katex-mathml math')).toHaveCount(1)
  await expect(reading.locator('b, a, .tex-prose')).toHaveCount(0)
  await reading.focus()
  expect(await copyRange(reading.locator('.rich'))).toBe(privateText)
  await page.keyboard.press('ControlOrMeta+c')
  await expectClipboard(page, privateText)
  const one = await downloadText(page, btn(page, '下载笔记'))
  expect(one).toContain('group meeting')
  expect(one).toContain(id)
  expect(one).toContain(pin.snapshot)
  expect(one).toContain('https://')
  await btn(page.locator('.stepper'), '下一篇').click()
  await expect(note).toHaveValue('')
  await note.fill('second private study')
  await note.blur()
  await expect(saved).toHaveText('已保存在本机')
  await btn(page.locator('.stepper'), '返回列表').click()
  await page
    .getByRole('navigation', { name: '主导航' })
    .getByRole('link', { name: /阅读清单/ })
    .click()
  await btn(page, '有笔记').click()
  await expect(page.locator('.row-note')).toHaveCount(2)
  const local = page.getByLabel('清单内查找')
  await local.fill('group meeting')
  await expect(page.locator('.row-note mark')).toHaveText('group meeting')
  const part = await downloadText(page, page.locator('.download-notes'))
  expect(part).toBe(one)
  expect(page.url()).not.toContain('group')
  await page.locator('.row-note').click()
  await expect(note).toBeFocused()
  await expect(note).toHaveValue(privateText)
  await expect(note).toBeEditable()
  expect(
    await note.evaluate((el: HTMLTextAreaElement) => el.value.slice(el.selectionStart, el.selectionEnd)),
  ).toBe('group meeting')
  await btn(page.locator('.stepper'), '返回列表').click()
  await expect(local).toHaveValue('group meeting')
  await btn(page, '清空').click()
  await expect(titles.first()).toHaveAttribute('data-open', last!)
  const both = await downloadText(page, page.locator('.download-notes'))
  expect(both).toContain('second private study')
  expect(both).toContain('group meeting')
  await btn(page, '导出文献').click()
  const bib = await downloadText(page, modal(page).locator('.dialog-foot .primary'))
  expect(bib).not.toMatch(/second private study|group meeting/)
  await page.reload()
  await expect(btn(page, '有笔记')).toHaveAttribute('aria-pressed', 'true')
  await expect(page.locator('.row-note')).toHaveCount(2)
})

test('plain references follow the selected paper and do not change the SDK export', async ({ page }) => {
  await lookup(page)
  const cards = page.locator('.paper-row')
  const first = await title(page).first().innerText()
  await btn(cards.first(), '引用').click()
  const d = modal(page)
  await d.getByLabel('引用格式').selectOption('plain')
  const plain = await downloadText(page, btn(d, '下载'))
  expect(plain).toContain(first)
  expect(plain).toMatch(/https?:\/\//)
  await page.keyboard.press('Escape')
  await btn(cards.nth(1), '引用').click()
  await expect(d.getByLabel('引用格式')).toHaveValue('plain')
  const second = await title(page).nth(1).innerText()
  expect((await d.locator('textarea').inputValue()).split('\n')[0]).toBe(second)
  await page.keyboard.press('Escape')
  await btn(page, '导出结果').click()
  await expect(d.getByLabel('文件格式')).toHaveValue('bibtex')
})

test('replacing an entire title with a DOI clears the inherited field and keeps intentional edits scoped', async ({
  page,
}) => {
  test.skip(!full, 'Pinned article identifiers')
  await lookup(
    page,
    'RAGTruth: A Hallucination Corpus for Developing Trustworthy Retrieval-Augmented Language Models',
  )
  const field = page.getByLabel('检索字段')
  await expect(field).toHaveValue('title')
  await page.keyboard.press('Control+k')
  await page.keyboard.insertText('10.18653/v1/2025.acl-long.1106')
  await page.keyboard.press('Enter')
  await expect(title(page).first()).toHaveAttribute('data-open', 'acl-2025-long.1106')
  await expect(field).toHaveValue('')
  await field.selectOption('title')
  await page.locator('#query').fill('RAGTruth')
  await page.locator('#query').press('Enter')
  await expect(title(page).first()).toHaveAttribute('data-open', 'acl-2024-long.585')
  await expect(field).toHaveValue('title')
})

test('the recent list keeps reading order but updates live when filtered in split view', async ({
  page,
}) => {
  await lookup(page)
  const back = btn(page.locator('.stepper'), '返回列表')
  const first = await title(page).first().getAttribute('data-open')
  for (const i of [0, 1]) {
    await title(page).nth(i).click()
    await expect(page.locator('#reader-title')).toBeVisible()
    await back.click()
    await expect(page.locator('.reader')).toHaveCount(0)
  }
  await page
    .getByRole('navigation', { name: '主导航' })
    .getByRole('link', { name: /阅读清单/ })
    .click()
  await btn(page, '最近阅读').click()
  await expect(title(page)).toHaveCount(2)
  await title(page).first().click()
  await expect(page.locator('#reader-title')).toBeVisible()
  const term = page.getByLabel('清单内查找')
  await term.fill('zzz-no-record-for-this-filter')
  await expect(title(page)).toHaveCount(0)
  await expect(page.locator('.library-content .blank')).toBeVisible()
  await term.fill('')
  await expect(title(page)).toHaveCount(2)
  await expect(title(page).last()).toHaveAttribute('data-open', first!)
  await btn(page.locator('.stepper'), '下一篇').click()
  await expect(title(page).last()).toHaveAttribute('aria-current', 'true')
})

async function compareFive(page: Page) {
  test.skip(!full, 'Five comparable abstracts in the pinned catalog')
  await page.setViewportSize({ width: 1120, height: 740 })
  await lookup(page, 'title:hallucination RAG')
  for (let i = 0; i < 5; i++) await btn(page.locator('.paper-row').nth(i), '比较').click()
  await btn(page, '比较 5').click()
  return modal(page)
}

test('the fifth comparison returns to the same field and scroll position', async ({ page }) => {
  const d = await compareFive(page)
  const link = d.locator('.compare-title').last()
  await expect(link).toHaveAttribute('href', /paper=acl-/)
  const table = d.locator('.compare-scroll')
  await table.evaluate((el) => {
    el.scrollLeft = el.scrollWidth
  })
  const x = await table.evaluate((el) => el.scrollLeft)
  expect(x).toBeGreaterThan(0)
  await link.click()
  await expect(page.locator('#reader-title')).toBeVisible()
  await btn(page.locator('.stepper'), '返回比较').click()
  await expect(link).toBeFocused()
  await expect.poll(() => table.evaluate((el) => el.scrollLeft)).toBeGreaterThan(x - 4)
  const field = d.getByRole('combobox', { name: '单项比较' })
  const abstracts = btn(d, '摘要')
  await abstracts.click()
  await expect(d.locator('tbody tr')).toHaveCount(1)
  const bar = (await field.boundingBox())!.y
  await field.selectOption('doi')
  await expect(d.locator('tbody th')).toHaveText('DOI')
  expect(Math.abs((await field.boundingBox())!.y - bar)).toBeLessThan(2)
  await abstracts.click()
  await page.setViewportSize({ width: 1190, height: 740 })
  await expect
    .poll(() =>
      table.evaluate((el) => {
        const [label, ...papers] = Array.from(el.querySelectorAll('thead th'), (th) =>
          th.getBoundingClientRect(),
        )
        const edge = el.getBoundingClientRect().left + el.clientWidth
        return papers.every(
          (r) =>
            r.right <= label!.right + 2 ||
            r.left >= edge - 2 ||
            (r.left >= label!.right - 2 && r.right <= edge + 2),
        )
      }),
    )
    .toBe(true)
  const [left, top] = await table.evaluate((el) => {
    el.scrollLeft = el.scrollWidth
    el.scrollTop = el.scrollHeight / 3
    return [el.scrollLeft, el.scrollTop] as const
  })
  expect(top).toBeGreaterThan(0)
  await btn(d, '导出').click()
  await btn(d, '取消').click()
  await expect(btn(d, '导出')).toBeFocused()
  await expect(abstracts).toHaveAttribute('aria-pressed', 'true')
  await expect.poll(() => table.evaluate((el) => el.scrollLeft)).toBeGreaterThan(left - 4)
  await expect.poll(() => table.evaluate((el, y) => Math.abs(el.scrollTop - y), top)).toBeLessThan(4)
  await page.setViewportSize({ width: 390, height: 844 })
  const compact = d.getByRole('combobox', { name: '比较内容' })
  await expect(compact).toHaveValue('abstract')
  await link.scrollIntoViewIfNeeded()
  const body = d.locator('.dialog-inner')
  const y = await body.evaluate((el) => el.scrollTop)
  expect(y).toBeGreaterThan(0)
  await link.click()
  await expect(page.locator('#reader-title')).toBeVisible()
  await page.goBack()
  await expect(compact).toHaveValue('abstract')
  await expect(link).toBeInViewport()
  await expect.poll(() => body.evaluate((el) => el.scrollTop)).toBeGreaterThan(y - 4)
})

test('a reference paper stays beside the chosen candidate through reading and keyboard navigation', async ({
  page,
}) => {
  const d = await compareFive(page)
  const titles = d.locator('.compare-title')
  const next = btn(d, '查看后一列')
  await btn(d, '固定首篇').click()
  await btn(d, '摘要').click()
  for (const i of [3, 4, 5]) {
    await next.press('Enter')
    await expect(d.locator('.column-range')).toHaveText('1、' + i + ' / 5')
  }
  await expect(next).toBeDisabled()
  await verifyAccessibility(page)
  await expect(next).toBeFocused()
  await titles.first().click()
  await btn(page.locator('.stepper'), '返回比较').click()
  await expect(titles.first()).toBeFocused()
  await expect(titles.last()).toBeInViewport({ ratio: 0.98 })
  // The second column must move out from underneath the frozen first one.
  await page.keyboard.press('Tab')
  await expect(d.locator('thead th').nth(2).locator(':focus')).toHaveCount(1)
  await expect
    .poll(() =>
      d.locator('thead :focus').evaluate((el) => {
        const r = el.getBoundingClientRect()
        return el.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2))
      }),
    )
    .toBe(true)
  await page.setViewportSize({ width: 390, height: 844 })
  await d.getByRole('combobox').selectOption('overview')
  await btn(d.locator('article').nth(2), '摘要').press('Enter')
  await expect(titles.nth(2)).toBeFocused()
  await expect(titles.nth(2)).toBeInViewport({ ratio: 0.98 })
})

test('a pasted title beats a popular topic and still allows broadening to every keyword result', async ({
  page,
  context,
}) => {
  test.skip(!full, 'Pinned conference edition and article rank')
  await page.goto('/')
  const input = page.locator('#query')
  await context.route('**/lookup/keys/*.bin', (r) => r.fulfill({ status: 404 }), { times: 1 })
  await pasteTitle(input, 'Large Language\nDiffusion Models')
  await input.press('Enter')
  await expect(page.getByRole('alert')).toContainText('文件读取失败')
  await btn(page, '重试').click()
  const field = page.getByLabel('检索字段')
  await expect(field).toHaveValue('title')
  await expect(page.locator('[data-open="neurips-2025-KnqiC0znVF"]')).toBeVisible()
  await field.selectOption('')
  await input.press('Enter')
  await expect(page.locator('#view-title')).toHaveText(
    expectedPage({ q: 'Large Language Diffusion Models' }).total.toLocaleString('en-US') + ' 篇论文',
  )
  expect(new URLSearchParams(page.url().split('?')[1]).get('q')).toBe('Large Language Diffusion Models')
  await page.goBack()
  await expect(field).toHaveValue('title')
  await expect(page.locator('[data-open="neurips-2025-KnqiC0znVF"]')).toBeVisible()
})

test('matched title text remains visible on the list, in the split view and on phones', async ({
  page,
}) => {
  test.skip(!example && !full, 'fixed paper titles required')
  const phrase = example ? 'retrieval augmented generation' : 'Retrieval-Augmented Generation'
  await lookup(page, phrase)
  const heads = title(page)
  const first = heads.first()
  const marked = async (row: Locator, terms: string[]) => {
    const matches = row.locator('mark')
    await expect(matches).toHaveText(terms)
    for (const m of await matches.all()) {
      await expect(m).toBeVisible()
      await expect(m).not.toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
    }
  }
  if (full) {
    const expected = expectedPage({ q: phrase })
    await expect(page.locator('#view-title')).toHaveText(
      expected.total.toLocaleString('en-US') + ' 篇论文',
    )
    await expect(first).toHaveAttribute('data-open', expected.ids[0]!)
    // Select concrete spellings independently of the global relevance order.
    const select = async (id: string, author: string) => {
      const edition = id.split('-').slice(0, 2).join('/')
      const params = new URLSearchParams({ s: pin.snapshot, q: phrase, edition, author })
      await page.goto('/#/search?' + params)
      await expect(first).toHaveAttribute('data-open', id)
    }
    await select('sigir-2024-3626772.3657853', 'Shuai Wang')
    await marked(first, ['Retrieval Augmented Generation'])
    await select('sigir-2023-3539618.3591687', 'Sebastian Hofstätter')
    await marked(first, ['Retrieval-Augmented', 'Generation'])
    await select('sigir-2024-3626772.3657760', 'Diji Yang')
  }
  await marked(first, [phrase])
  const original = await first.textContent()
  await first.click()
  await marked(page.locator('#reader-title'), [phrase])
  await expect(page.locator('#reader-title')).toHaveText(original!)
  await marked(first, [phrase])
  await page.emulateMedia({ media: 'print' })
  await expect(page.locator('#reader-title mark').first()).toHaveCSS(
    'background-color',
    'rgba(0, 0, 0, 0)',
  )
  await page.emulateMedia({ media: 'screen' })
  await page.setViewportSize({ width: 390, height: 844 })
  await marked(page.locator('#reader-title'), [phrase])
  await btn(page.locator('.stepper'), '返回列表').click()
  await marked(first, [phrase])
  await page.locator('#query').fill('abstract:retrieval')
  await page.locator('#query').press('Enter')
  await expect(page).toHaveURL(/q=abstract%3Aretrieval/)
  await expect(page.locator('h2 [data-open] mark')).toHaveCount(0)
  if (full) await expect(page.locator('.snippet mark').first()).toBeVisible()
})

test('previews and readers distinguish real formulas from amounts without losing prose', async ({
  page,
}) => {
  test.skip(!full, 'published abstracts with prices and inline math')
  await lookup(page, 'icml-2025-h3EEUJaMLu')
  await title(page).first().click()
  const text = page.locator('.reader-paper p.abstract')
  await expect(text.locator('.tex')).toHaveCount(1)
  await expect(text.locator('.tex')).toHaveAttribute('title', '$<$')
  await expect(text).toContainText('$8 trillion annually to the global economy')
  await page.goto('/#/search?q=kdd-2024-3637528.3671628')
  await expect(title(page)).toHaveAttribute('data-open', 'kdd-2024-3637528.3671628')
  await title(page).click()
  await expect(text).toContainText(
    '$15 billion in unnecessary overdraft fees a year, often in $35 increments',
  )
  await expect(text.locator('.tex')).toHaveCount(0)
  await page.goto('/#/search?q=iclr-2026-RPQKJxrEPs')
  const abstract = page.locator('.overview .overview-text')
  await expect(abstract.locator('.tex').first()).toHaveAttribute('title', '$(X,d)$')
  const formulas = await abstract
    .locator('.tex')
    .evaluateAll((xs) => xs.map((el) => el.getAttribute('title')))
  expect(formulas.length).toBeGreaterThan(1)
  await btn(page.locator('.row-actions'), '阅读与笔记').click()
  const reader = page.locator('.reader')
  await expect(reader.locator('.abstract .tex')).toHaveCount(formulas.length)
  expect(
    await reader.locator('.abstract .tex').evaluateAll((xs) => xs.map((el) => el.getAttribute('title'))),
  ).toEqual(formulas)
  await expect(page.locator('.results-scroll')).toBeHidden()
  await expect(page.locator('#query')).toBeVisible()
  await expect(btn(reader, '下一篇')).toHaveCount(0)
  await btn(reader.locator('.stepper'), '返回列表').click()
  await expect(abstract).toBeVisible()
})

test('conference, PDF and OpenReview addresses identify the same ICLR paper', async ({ page }) => {
  test.skip(!full, 'requires the published ICLR catalog')
  const urls = [
    'https://proceedings.iclr.cc/paper_files/paper/2024/hash/b47d93c99fa22ac0b377578af0a1f63a-Abstract-Conference.html',
    'https://proceedings.iclr.cc/paper_files/paper/2024/file/b47d93c99fa22ac0b377578af0a1f63a-Paper-Conference.pdf',
    'https://openreview.net/forum?id=02f3mUtqnM',
    'https://openreview.net/pdf?id=02f3mUtqnM',
  ]
  await page.goto('/')
  for (const url of urls) {
    const field = page.locator('#query')
    await field.fill(url)
    await field.press('Enter')
    await expect.poll(() => new URLSearchParams(page.url().split('?')[1]).get('q')).toBe(url)
    await expect(title(page)).toHaveCount(1)
    await expect(title(page)).toHaveAttribute('data-open', 'iclr-2024-02f3mUtqnM')
    await expect(title(page).locator('mark')).toHaveCount(0)
  }
  const discussion = 'https://openreview.net/forum?id=02f3mUtqnM'
  const field = page.locator('#query')
  await field.fill(discussion + '&noteId=abcdefghij&referrer=%5BAuthor%20Console%5D')
  await field.press('Enter')
  await expect(field).toHaveValue(discussion)
  await expect.poll(() => new URLSearchParams(page.url().split('?')[1]).get('q')).toBe(discussion)
  await expect(title(page)).toHaveAttribute('data-open', 'iclr-2024-02f3mUtqnM')
  await title(page).first().click()
  await expect(page.locator('#reader-title')).toContainText('Hybrid LLM')
})

test('results show why a paper matched and a reader can traverse every occurrence', async ({ page }) => {
  test.skip(!full, 'fixed ACL and NeurIPS records')
  const outside: string[] = []
  page.on('request', (req) => {
    if (/^https:\/\//.test(req.url())) outside.push(req.url())
  })
  await lookup(page, 'long-term dialog memory')
  const rows = page.locator('.paper-row')
  const result = expectedPage({ q: 'long-term dialog memory' })
  await expect(rows).toHaveCount(result.ids.length)
  const topic = result.ids.indexOf('neurips-2026-NCIPC3ZEFB')
  expect(topic).toBeGreaterThan(0)
  await expect(rows.nth(topic).locator('.matched-topic mark')).toHaveText('Dialog')
  await btn(page, '紧凑列表').click()
  await expect(rows.first().locator('.snippet')).toHaveCount(0)
  await btn(rows.first(), '摘要命中').click()
  await expect(rows.first().locator('.snippet mark')).toHaveCount(9)
  await btn(rows.first(), '收起摘要').click()
  await expect(rows.first().locator('[data-open]')).toBeInViewport()
  await btn(page, '紧凑列表').click()
  for (const i of [0, 1]) await btn(rows.nth(i), '比较').click()
  await page.locator('.comparison-link').click()
  const columns = modal(page).locator('thead th:not(:first-child)')
  await expect(columns).toHaveCount(2)
  const widths = await columns.evaluateAll((ns) => ns.map((n) => n.getBoundingClientRect().width))
  expect(Math.abs(widths[0]! - widths[1]!)).toBeLessThan(1)
  await page.keyboard.press('Escape')
  await title(page).first().click()
  const r = page.locator('.reader')
  const hits = r.locator('p.abstract mark')
  await expect(hits).toHaveCount(9)
  await expect(r.locator('p.abstract a')).toHaveAttribute(
    'href',
    'https://github.com/AvatarMemory/UnifiedMem',
  )
  await expect(r.locator('.locate [role=status]')).toContainText('9 处')
  const all = btn(r, '高亮全部命中')
  await expect(all).toHaveAttribute('aria-pressed', 'true')
  const text = await r.locator('p.abstract').textContent()
  await all.press('Space')
  await expect(all).toHaveAttribute('aria-pressed', 'false')
  await expect(hits.first()).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
  await expect(r.locator('p.abstract')).toHaveText(text!)
  await btn(r, '上一处命中').click()
  await expect(hits.last()).not.toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
  await expect(hits.last()).toHaveAttribute('data-current', '')
  await expect(hits.last()).toBeInViewport()
  await expect(r.locator('.locate [role=status]')).toHaveText('9 / 9')
  await page.setViewportSize({ width: 320, height: 660 })
  await btn(r, '下一处命中').click()
  await expect(hits.first()).toHaveAttribute('data-current', '')
  await expect(hits.first()).toBeInViewport()
  await expect(r.locator('.locate [role=status]')).toHaveText('1 / 9')
  await expect(hits.last()).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
  await all.click()
  await expect(hits.last()).not.toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
  await btn(r.locator('.stepper'), '下一篇').click()
  await expect(r.locator('#reader-title')).toHaveText(await title(page).nth(1).innerText())
  await btn(r.locator('.stepper'), '返回列表').click()
  await title(page).nth(topic).click()
  await expect(r.locator('.matched-topic mark')).toHaveText('Dialog')
  await expect(r.locator('.locate')).toBeVisible()
  await expect(r.locator('.source-list')).toContainText('已录用')
  expect(outside).toEqual([])
})

test('private list matches stay findable and cannot change an imported review', async ({ page }) => {
  test.skip(!full, 'published authors and metadata')
  const cards = page.locator('.paper-row')
  // The note and the byline check need distinct papers. Select by public
  // identity so changing the ranking cannot change the private library.
  for (const id of ['iclr-2026-i2yIvZARnG', 'acl-2026-long.1232']) {
    await page.goto('/#/search?q=' + id)
    await expect(title(page)).toHaveAttribute('data-open', id)
    await cards.locator('.bookmark').click()
    await expect(cards.locator('.bookmark')).toHaveAttribute('aria-pressed', 'true')
  }
  await title(page).first().click()
  const note = page.locator('#paper-notes')
  const key = '检索预算'
  await note.fill('待验证的对照条件。'.repeat(150) + '核对实验是否使用相同的' + key + '。')
  await note.blur()
  await expect(page.locator('.notes-area small')).toHaveText('已保存在本机')
  await btn(page.locator('.reader-top'), '返回列表').click()
  await page
    .getByRole('navigation', { name: '主导航' })
    .getByRole('link', { name: /阅读清单/ })
    .click()
  const field = page.getByLabel('清单内查找')
  await field.fill('Zhao')
  await expect(cards).toHaveCount(1)
  await expect(cards.locator('.author-names mark')).toHaveText('Zhao')
  await title(page).first().click()
  await expect(page.locator('.reader .author-list mark')).toHaveText('Zhao')
  await page.goBack()
  await expect(title(page).first()).toBeFocused()
  await field.fill('memory')
  await expect(title(page).first().locator('mark').first()).toHaveText(/memory/i)
  await field.fill(key)
  await expect(cards).toHaveCount(1)
  await expect(cards).not.toContainText(key)
  await cards.locator('.has-note button').click()
  await expect(note).toBeFocused()
  expect(
    await note.evaluate((el: HTMLTextAreaElement) => el.value.slice(el.selectionStart, el.selectionEnd)),
  ).toBe(key)
  await expect.poll(() => note.evaluate((el) => el.scrollTop)).toBeGreaterThan(100)
  await btn(page.locator('.reader-top'), '返回列表').click()
  await expect(field).toHaveValue(key)
  expect(decodeURIComponent(page.url())).not.toContain(key)
  expect(await page.evaluate(() => JSON.stringify(history.state))).not.toContain(key)
  await btn(page, '导出文献').click()
  const file = await downloadText(page, btn(modal(page), '下载这些论文的复核文件'))
  expect(file).not.toContain(key)
  expect(JSON.parse(file).ids).toEqual(['acl-2026-long.1232'])
  await page.keyboard.press('Escape')
  await btn(page, '打开复核文件').click()
  await modal(page)
    .locator('input')
    .setInputFiles({ name: 'check.json', mimeType: 'application/json', buffer: Buffer.from(file) })
  await btn(modal(page), '打开结果').click()
  await expect(page.locator('#view-title')).toHaveText('论文复核')
  await expect(field).toHaveValue('')
  await expect(cards).toHaveCount(1)
  await expect(cards.locator('.has-note')).toHaveCount(0)
  await field.fill(key)
  await expect(cards).toHaveCount(0)
  await field.fill('memory')
  await expect(cards).toHaveCount(1)
  await expect(title(page).locator('mark')).toHaveCount(2)
})

test('all papers opens a clean, shareable catalog from either discovery page', async ({
  page,
  context,
}) => {
  const requests: string[] = []
  context.on('request', (request) => requests.push(request.url()))
  const all = page.getByRole('link', { name: /^全部 [\d,]+ 篇论文/ })
  const hash = '#/search?s=' + pin.snapshot
  await page.goto('/')
  await page.getByRole('searchbox', { name: '论文检索', exact: true }).fill('draft')
  await expect(all).toHaveAttribute('href', hash)
  await all.focus()
  await page.keyboard.press('Enter')
  await expect(title(page).first()).toBeVisible()
  await expect(page.getByRole('searchbox', { name: '论文检索', exact: true })).toHaveValue('')
  expect(new URL(page.url()).hash).toBe(hash)
  const first = await title(page).first().getAttribute('data-open')
  const total = await page.locator('#view-title').textContent()
  expect(requests.some((url) => url.endsWith('/search/lexicon.json.gz'))).toBe(false)
  expect(requests.some((url) => url.endsWith('/search/cards.json.gz'))).toBe(false)
  const sort = page.getByLabel('结果排序')
  await expect(sort).toHaveValue('year')
  await expect(sort.locator('option')).toHaveText(
    example ? ['目录顺序', '题名 A–Z'] : ['最新优先', '最早优先', '题名 A–Z'],
  )
  await expect(page.locator('.scope-info')).not.toContainText(total!.replace('论文', ''))
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/#/venues')
  const metric = page.getByLabel('统计内容')
  await metric.selectOption('abstract')
  await expect(all).toBeInViewport()
  await all.click()
  await expect(title(page).first()).toHaveAttribute('data-open', first!)
  expect(new URL(page.url()).hash).toBe(hash)
  await expect(page.locator('#view-title')).toHaveText(total!)
  await page.goBack()
  await expect(metric).toHaveValue('abstract')
})

test('ranking choices follow the actual matches and preserve explicit sort choices', async ({
  page,
}) => {
  test.skip(!full, 'Requires a multi-year catalog')
  const url = '/#/search?s=' + pin.snapshot
  const sort = page.getByLabel('结果排序')
  await page.goto(url + '&q=-diffusion&venue=aaai')
  await expect(sort).toHaveValue('year')
  await expect(sort.locator('option')).toHaveText(['最新优先', '最早优先', '题名 A–Z'])
  await page.goto(url + '&year=2024&q=diffusion')
  await expect(sort.locator('option')).toHaveText(['相关度', '目录顺序', '题名 A–Z'])
  await expect(sort).toHaveValue('relevance')
  await page.goto(url + '&author=Yann%20LeCun')
  await expect(sort.locator('option')).toHaveText(['相关度', '最新优先', '最早优先', '题名 A–Z'])
  await sort.selectOption('oldest')
  await expect(page).toHaveURL(/sort=oldest/)
  await page.locator('#query').fill('learning')
  await page.locator('#query').press('Enter')
  await expect(page).toHaveURL(/q=learning/)
  await expect(sort).toHaveValue('oldest')
})

test('combine specific editions without adding the other years and pass the scope to a review', async ({
  page,
}) => {
  test.skip(!full, 'Full catalog with ACL and ICML')
  await page.goto('/#/venues')
  await btn(page, '多选届次').click()
  const grid = page.getByRole('grid')
  const acl = grid.getByRole('button', { name: /^ACL 2024 / })
  const icml = grid.getByRole('button', { name: /^ICML 2025 / })
  await acl.focus()
  await page.keyboard.press('Space')
  await expect(acl).toHaveAttribute('aria-pressed', 'true')
  await expect(
    grid
      .locator('tbody tr')
      .filter({ hasText: 'ACL' })
      .getByRole('button', { name: 'ACL', exact: true }),
  ).toHaveAttribute('aria-pressed', 'mixed')
  for (const key of ['ArrowDown', 'ArrowDown', 'ArrowDown', 'ArrowDown', 'ArrowDown', 'ArrowLeft'])
    await page.keyboard.press(key)
  await expect(icml).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(icml).toHaveAttribute('aria-pressed', 'true')
  await page.keyboard.press('Tab')
  const run = btn(page, '查看论文')
  await expect(run).toBeFocused()
  await run.click()
  const catalog = JSON.parse(readFileSync('dist/snapshots/' + pin.snapshot + '/manifest.json', 'utf8'))
  const keys = ['acl/2024', 'icml/2025']
  const total = catalog.editions
    .filter((e: { key: string }) => keys.includes(e.key))
    .reduce((n: number, e: { records: number; inactive: number }) => n + e.records - e.inactive, 0)
  await expect(page.locator('#view-title')).toHaveText(total.toLocaleString('en-US') + ' 篇论文')
  await page.goBack()
  await expect(acl).toHaveAttribute('aria-pressed', 'true')
  await expect(icml).toHaveAttribute('aria-pressed', 'true')
  await run.click()
  await expect(title(page).first()).toBeVisible()
  await page.locator('#query').fill(q)
  await page.locator('#query').press('Enter')
  await expect(page).toHaveURL(/q=retrieval/)
  const publicQuery = new URLSearchParams(page.url().split('?')[1])
  expect(publicQuery.getAll('edition')).toEqual(keys)
  expect(publicQuery.has('year') || publicQuery.has('venue')).toBe(false)
  const ids = await title(page).evaluateAll((nodes) =>
    nodes.map((node) => node.getAttribute('data-open')),
  )
  expect(ids.length).toBeGreaterThan(0)
  for (const id of ids) expect(id).toMatch(/^(acl-2024-|icml-2025-)/)
  await btn(page, '分享检索').click()
  const doc = JSON.parse(await downloadText(page, modal(page).getByRole('button', { name: /当前页/ })))
  expect(doc.query.editions).toEqual(keys)
  expect(doc.ids).toEqual(ids)
})

test('editing an edition set in phone filters is reversible and stays within the dialog', async ({
  page,
}) => {
  test.skip(!full, 'Several years of conferences')
  await page.addInitScript(() => localStorage.setItem('papers.scale', 'larger'))
  await page.setViewportSize({ width: 320, height: 710 })
  await page.goto('/#/search?venue=acl&year=2024&q=retrieval')
  await page.locator('[data-action=filters]').click()
  const filters = page.getByRole('dialog', { name: '筛选', exact: true })
  const choose = btn(filters, '选择届次')
  await choose.click()
  const editor = page.getByRole('dialog', { name: '选择届次' })
  const table = editor.getByRole('grid')
  await expect(table.getByRole('button', { name: /^ACL 2024 / })).toHaveAttribute('aria-pressed', 'true')
  const next = table.getByRole('button', { name: /^ICML 2025 / })
  await next.click()
  await page.keyboard.press('Escape')
  await expect(editor).toHaveCount(0)
  await expect(filters).toBeVisible()
  await choose.click()
  await expect(next).toHaveAttribute('aria-pressed', 'false')
  await next.click()
  await expect(editor.locator('.matrix-box')).toBeVisible()
  expect(
    await editor.locator('.matrix-box').evaluate((el) => el.scrollWidth <= el.clientWidth + 1),
  ).toBe(true)
  await btn(editor, '确定').click()
  await expect(page).not.toHaveURL(/edition=/)
  await filters.locator('.apply-filter .primary').click()
  await expect(page).toHaveURL(/edition=icml/)
  const query = new URLSearchParams(page.url().split('?')[1])
  expect(query.getAll('edition')).toEqual(['acl/2024', 'icml/2025'])
  expect(query.get('q')).toBe('retrieval')
  expect(query.has('venue') || query.has('year')).toBe(false)
})

test('a pending conference lookup can be cancelled without leaving the catalog', async ({
  page,
  context,
}) => {
  await page.goto('/#/venues')
  const matrix = page.getByRole('grid')
  await expect(matrix).toBeVisible()
  let release!: () => void
  const held = new Promise<void>((resolve) => {
    release = resolve
  })
  await context.route(
    '**/search/facets.json.gz',
    async (route) => {
      await held
      await route.continue()
    },
    { times: 1 },
  )
  try {
    await matrix.locator('.year-item').first().click()
    const cancel = btn(page, '取消检索')
    await expect(cancel).toBeVisible()
    await cancel.click()
    await expect(cancel).toBeHidden()
    await expect(page).toHaveURL(/#\/venues$/)
  } finally {
    release()
  }
  await matrix.locator('.year-item').first().click()
  await expect(title(page).first()).toBeVisible()
})

test('conference coverage and scoped abstract search agree with the SDK', async ({ page }) => {
  test.skip(!full, 'published edition required')
  const catalog = JSON.parse(readFileSync('dist/snapshots/' + pin.snapshot + '/manifest.json', 'utf8'))
  const edition = catalog.editions.find((e: { key: string }) => e.key === 'iclr/2026')
  await page.goto('/#/venues')
  const metric = page.getByLabel('统计内容')
  await metric.selectOption('abstract')
  const cell = page.locator('.matrix tbody tr').filter({ hasText: 'ICLR' }).locator('td').first()
  await expect(cell).toHaveText(edition.coverage.abstract.toLocaleString('en-US'))
  await cell.getByRole('button').click()
  await expect(page).toHaveURL(/with_abstract=1/)
  await expect(page.locator('#view-title')).toHaveText(
    edition.coverage.abstract.toLocaleString('en-US') + ' 篇论文',
  )
  await expect(title(page).first()).toBeVisible()
  await page.goBack()
  await expect(metric).toHaveValue('abstract')
  for (const q of ['abstract:graph', 'abstract:"graph network"']) {
    const expected = expectedPage({ q, editions: ['iclr/2026'] })
    await page.goto('/#/search?edition=iclr%2F2026&q=' + encodeURIComponent(q))
    await expect(page.locator('#view-title')).toHaveText(
      expected.total.toLocaleString('en-US') + ' 篇论文',
    )
    await expect(title(page).first()).toHaveAttribute('data-open', expected.ids[0]!)
    await expect(page.locator('.snippet mark').first()).toBeVisible()
  }
})

test('crossing a result page keeps focus mode and retries the same read after a disconnect', async ({
  page,
  context,
}) => {
  test.skip(!full, 'requires ranked papers across multiple catalog blocks')
  await page.setViewportSize({ width: 1440, height: 900 })
  await lookup(page)
  await title(page).nth(19).click()
  const reader = page.locator('.reader')
  const focus = btn(reader, '专注阅读')
  const stepper = reader.locator('.stepper')
  await focus.click()
  await expect(focus).toHaveAttribute('aria-pressed', 'true')
  const heading = page.locator('#reader-title')
  const original = await heading.innerText()
  const before = page.url()
  await context.setOffline(true)
  try {
    await btn(stepper, '下一篇').click()
    await expect(reader.getByRole('alert')).toBeInViewport()
    await expect(heading).toHaveText(original)
    await expect(page).toHaveURL(before)
    await expect(reader.locator('.paper-actions')).toBeVisible()
  } finally {
    await context.setOffline(false)
  }
  await btn(reader, '重试').click()
  await expect(page).toHaveURL(/page=2/)
  await expect(reader.locator('.ordinal')).toContainText('21')
  await expect(focus).toHaveAttribute('aria-pressed', 'true')
  await expect(heading).not.toHaveText(original)
  await btn(stepper, '上一篇').click()
  await expect(heading).toHaveText(original)
  await expect(page).toHaveURL(before)
  await expect(focus).toHaveAttribute('aria-pressed', 'true')
})

test('native back and page length changes keep a researcher on the relevant paper', async ({ page }) => {
  test.skip(!full, 'many pages of results')
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/#/search?edition=acl%2F2026&q=memory')
  const heads = title(page)
  await heads.nth(12).click()
  await expect(page.locator('#reader-title')).toBeVisible()
  await page.goBack()
  await expect(heads.nth(12)).toBeFocused()
  await expect(heads.nth(12)).toBeInViewport()
  await page.keyboard.press('Tab')
  await expect(page.locator('.paper-row').nth(12).locator(':focus')).toHaveCount(1)
  await btn(page, '下一页').click()
  await expect(page).toHaveURL(/page=2/)
  const id = await heads.first().getAttribute('data-open')
  const length = page.getByLabel('每页数量')
  await length.selectOption('50')
  await expect(heads).toHaveCount(50)
  await expect(heads.nth(20)).toHaveAttribute('data-open', id!)
  await expect(heads.nth(20)).toBeFocused()
  await btn(page, '下一页').click()
  await expect(page).toHaveURL(/page=2/)
  const next = await heads.first().getAttribute('data-open')
  await page.reload()
  await expect(heads.first()).toHaveAttribute('data-open', next!)
  await expect(heads).toHaveCount(50)
  await expect(length).toHaveValue('50')
})

test('similar saved searches are distinguishable and history can stay off the home page', async ({
  page,
}) => {
  test.skip(!full, 'two conferences')
  for (const venue of ['acl', 'icml']) {
    await page.goto('/#/search?q=memory&edition=' + venue + '%2F2026&sort=oldest')
    await expect(page.locator('.criteria')).toContainText(venue.toUpperCase() + ' 2026')
    const save = btn(page, '保存检索')
    await save.click()
    await expect(save).toHaveAttribute('aria-pressed', 'true')
  }
  await page.locator('.brand').click()
  const recent = page.locator('.recent-query')
  await expect(recent).toContainText('ACL 2026')
  await expect(recent).toContainText('ICML 2026')
  await expect(recent).toContainText('最早优先')
  await btn(page, '设置').click()
  await modal(page).getByRole('tab', { name: '资料与备份' }).click()
  await modal(page).getByLabel('记录最近的检索和阅读').uncheck()
  await page.keyboard.press('Escape')
  await expect(page.locator('.continue')).toHaveCount(0)
  await page.locator('a[href="#/library"]').click()
  await btn(page, '已存检索').click()
  await expect(page.locator('.open-query')).toHaveCount(2)
  await page.locator('.open-query').filter({ hasText: 'ACL 2026' }).click()
  await expect(page.locator('.criteria')).toContainText('ACL 2026')
  await expect(page.getByLabel('结果排序')).toHaveValue('oldest')
})

test('small math shares the text baseline and only oversized formulas scroll', async ({ page }) => {
  test.skip(!full, 'real title with a KaTeX text subscript and a wide bound')
  await lookup(page, 'icml-2024-35005')
  async function checkSubscript(root: Locator) {
    const equation = root.locator('.tex')
    await expect(equation).toHaveCount(1)
    await expect(equation).toHaveAttribute('title', '$\\bf{Φ}_\\textrm{Flow}$')
    await expect(equation.locator('.katex-html')).toContainText('Flow')
    // Headless browsers can hide both scrollbars even on broken layouts.
    // Check the scrolling boxes and the subscript itself.
    expect(
      await equation.evaluate((el) => {
        const label = el.querySelector('.katex-html .text')!
        return {
          overflow: [el, el.querySelector('.katex')!].map((node) => getComputedStyle(node).overflow),
          padding: getComputedStyle(label).paddingInlineStart,
          display: getComputedStyle(label).display,
        }
      }),
    ).toEqual({ overflow: ['visible', 'visible'], padding: '0px', display: 'inline' })
  }
  await checkSubscript(title(page).first())
  await title(page).first().click()
  await checkSubscript(page.locator('#reader-title'))
  await page.setViewportSize({ width: 390, height: 844 })
  await checkSubscript(page.locator('#reader-title'))
  await lookup(page, 'iclr-2025-h6ktwCPYxE')
  // Match touch devices where an idle native scrollbar is invisible.
  await page.addStyleTag({ content: '.tex { scrollbar-width: none }' })
  await title(page).first().click()
  const paragraph = page.locator('.reader p.abstract')
  const wide = paragraph.locator('.tex.wide').first()
  await expect(wide).toBeVisible()
  await expect(wide).toHaveCSS('overflow-x', 'auto')
  await expect(wide).toHaveAccessibleName('公式，可横向滚动')
  await expect(wide.locator('.katex-mathml math')).toHaveCount(1)
  const source = await wide.getAttribute('title')
  const indicator = () =>
    wide.evaluate((el) => {
      const css = getComputedStyle(el)
      return [
        css.backgroundImage.includes('gradient'),
        parseFloat(css.backgroundPositionX),
        parseFloat(css.backgroundSize),
        el.clientWidth / el.scrollWidth,
      ]
    })
  const [visible, start, size, fraction] = await indicator()
  expect(visible).toBe(true)
  expect(start).toBe(0)
  expect(size).toBeCloseTo(Number(fraction) * 100, 1)
  expect(await paragraph.evaluate((p) => p.scrollWidth - p.clientWidth)).toBeLessThanOrEqual(2)
  await wide.focus()
  await page.keyboard.press('ArrowRight')
  await expect.poll(() => wide.evaluate((x) => x.scrollLeft)).toBeGreaterThan(0)
  await expect.poll(async () => (await indicator())[1]).toBeGreaterThan(0)
  await wide.evaluate((el) => (el.scrollLeft = el.scrollWidth))
  await expect.poll(async () => (await indicator())[1]).toBeCloseTo(100, 0)
  expect(await copyRange(wide)).toBe(source)
  await page.evaluate(() => window.getSelection()?.removeAllRanges())
  await btn(page, 'A+ 放大正文').click()
  await expect.poll(async () => (await indicator())[2]).toBeLessThan(Number(size))
  await expect(wide).toHaveAttribute('title', source!)
  await verifyAccessibility(page)
  await btn(page, 'A− 缩小正文').click()
  await page.setViewportSize({ width: 1600, height: 920 })
  await expect(paragraph.locator('.tex.wide')).toHaveCount(0)
  await expect(paragraph.getByRole('group', { name: '公式，可横向滚动' })).toHaveCount(0)
  await expect(paragraph.locator('.tex')).toHaveCount(11)
})

async function copyRange(area: Locator) {
  return area.evaluate((el) => {
    const selection = window.getSelection()!
    selection.removeAllRanges()
    const r = document.createRange()
    r.selectNodeContents(el)
    selection.addRange(r)
    const data = new DataTransfer()
    const event = new ClipboardEvent('copy', { clipboardData: data, bubbles: true, cancelable: true })
    el.dispatchEvent(event)
    return event.clipboardData?.getData('text/plain') || data.getData('text/plain')
  })
}

test('inline operator escapes display the notation while copying the catalog source', async ({
  page,
}) => {
  test.skip(!full, 'ICLR and ACL abstracts with inline notation')
  await lookup(page, 'iclr-2025-oCdIo9757e')
  await title(page).first().click()
  const area = page.locator('.reader p.abstract .rich')
  const math = area.locator('.tex')
  await expect(math.locator('.katex-html')).toContainText('∑')
  await expect(math.locator('.katex-html')).toContainText('∀')
  await expect(math.locator('.katex-newline')).toHaveCount(0)
  const raw = await math.getAttribute('title')
  expect(raw).toContain(String.raw`\\sum`)
  const copied = await copyRange(area)
  expect(Array.from(copied)).toHaveLength(1315)
  expect(copied).toContain(raw)
  await lookup(page, 'acl-2025-long.1167')
  await title(page).first().click()
  await expect(area).toContainText('an efficient tree search framework')
  await expect(math.locator('.katex-html')).toHaveText('λ')
  const source = await copyRange(area)
  expect(source).toContain(String.raw`e{\bf f}fici{\bf e}nt`)
  expect(source).toContain(String.raw`\(\lambda\)-returns`)
  await lookup(page, 'iclr-2025-4iFSBgxvIO')
  await title(page).first().click()
  const percentage = area.locator('.tex[title="$11.25%$"]')
  await expect(percentage.locator('.katex-html')).toContainText('11.25%')
  expect(await copyRange(area)).toContain('$11.25%$')
  await lookup(page, 'acl-2026-long.2122')
  await title(page).first().click()
  await expect(area).toContainText('below 10% across all tested datasets')
  await expect(math).toHaveCount(0)
})

test('the verified worker keeps serving papers when module sharing and local compilation fail', async ({
  page,
}) => {
  test.skip(!full, 'published paper with inline math')
  await page.context().route('**/assets/worker-*.js', async (route) => {
    const response = await route.fetch()
    const guard = [
      'const deliver = self.postMessage.bind(self);',
      'self.postMessage = (data) => {',
      '  if (data.module) throw new DOMException("Cannot clone module", "DataCloneError");',
      '  deliver(data);',
      '};',
    ].join('\n')
    await route.fulfill({ response, body: guard + '\n' + (await response.text()) })
  })
  await page.addInitScript(() => {
    WebAssembly.compile = async () => {
      document.documentElement.setAttribute('data-compilation-blocked', 'yes')
      throw new WebAssembly.CompileError('Unavailable in the window')
    }
  })
  await lookup(page, 'iclr-2025-4iFSBgxvIO')
  await expect(page.locator('html')).toHaveAttribute('data-compilation-blocked', 'yes')
  await title(page).first().click()
  const area = page.locator('.reader p.abstract .rich')
  await expect(area).toContainText('$11.25%$')
  // There is no rendered span to intercept. Exercise the browser's default
  // copy and paste, which dispatching a synthetic clipboard event cannot do.
  const original = await area.evaluate((el) => {
    const selection = getSelection()!
    selection.selectAllChildren(el)
    return selection.toString()
  })
  expect(original).toContain('$11.25%$')
  await page.keyboard.press('ControlOrMeta+c')
  await expectClipboard(page, original)
})

async function expectClipboard(page: Page, original: string) {
  const destination = await page.context().newPage()
  await destination.setContent('<textarea></textarea>')
  const field = destination.getByRole('textbox')
  await field.focus()
  await destination.keyboard.press('ControlOrMeta+v')
  await expect(field).toHaveValue(original)
  await destination.close()
}

test('styled sentences reflow and a partial excerpt does not acquire unselected words', async ({
  page,
}) => {
  test.skip(!full, 'long and nested prose emphasis in real papers')
  await page.setViewportSize({ width: 390, height: 844 })
  await lookup(page, 'iclr-2026-5GimteSrgW')
  await title(page).first().click()
  const area = page.locator('.reader p.abstract .rich')
  const sentence = area.locator('.tex-prose').filter({ hasText: 'This method yields' })
  await expect(sentence).toBeVisible()
  expect(await sentence.evaluate((e) => e.getClientRects().length)).toBeGreaterThan(1)
  await expect(area.locator('.tex.wide')).toHaveCount(0)
  await expect(area.locator('.tex-prose span').filter({ hasText: '(ii)' })).toHaveCSS(
    'font-style',
    'italic',
  )
  const copied = await copyRange(area)
  expect(Array.from(copied)).toHaveLength(2277)
  expect(copied).toContain(
    String.raw`$\textbf{\textit{(i)} compression-aware and \textit{(ii)} temporally robust}$`,
  )
  await sentence.scrollIntoViewIfNeeded()
  await sentence.evaluate((el) => {
    const range = document.createRange(),
      node = el.querySelector('span')!.firstChild!
    const start = node.textContent!.indexOf('unified adapter')
    range.setStart(node, start)
    range.setEnd(node, start + 'unified adapter'.length)
    const selection = getSelection()!
    selection.removeAllRanges()
    selection.addRange(range)
  })
  await btn(page, '摘录到笔记').click()
  await expect(page.locator('#paper-notes')).toHaveValue('“unified adapter”\n')
})

test('long typographic groups keep the last word, source and partial selection in narrow columns', async ({
  page,
}) => {
  test.skip(!full, 'styled initials and a parenthesized method name in released abstracts')
  for (const [id, tail] of [
    ['icml-2026-jntRRU4zcb', 'exogenous'],
    ['neurips-2025-jR1lvwexLt', '(SERS)'],
  ] as const) {
    await page.setViewportSize({ width: 375, height: 812 })
    await lookup(page, id)
    await title(page).first().click()
    const group = page.locator('.reader .abstract .tex-prose').filter({ hasText: tail })
    await expect(group).toHaveCount(1)
    const literal = await group.getAttribute('title')
    expect(literal).toMatch(/^\$\\text/)
    expect(await copyRange(group)).toBe(literal)
    await page.evaluate(() => getSelection()?.removeAllRanges())
    await btn(page, 'A+ 放大正文').click()
    for (const print of [false, true]) {
      if (print) {
        await page.setViewportSize({ width: 657, height: 985 })
        await page.emulateMedia({ media: 'print' })
      }
      expect(
        await group.evaluate((el) => {
          const column = el.closest('p')!.getBoundingClientRect()
          const lines = Array.from(el.getClientRects())
          return (
            lines.length > 1 &&
            lines.every((r) => r.left >= column.left - 1 && r.right <= column.right + 1)
          )
        }),
      ).toBe(true)
    }
    await page.emulateMedia({ media: 'screen' })
  }
})

test('printed display math fits the page without a scroll gesture or a lost right operand', async ({
  page,
}) => {
  test.skip(!full, 'published regret bound with nested sums')
  await lookup(page, 'neurips-2025-phC2nmJywQ')
  await title(page).first().click()
  const display = page.locator('.reader .abstract .tex:has(.katex-display)').first()
  await expect(display.locator('.katex-html')).toContainText('log')
  const source = await display.getAttribute('title')
  await page.evaluate(() => document.fonts.ready)
  await page.emulateMedia({ media: 'print' })
  for (const width of [657, 423, 260]) {
    await page.setViewportSize({ width, height: 920 })
    await expect
      .poll(() =>
        display.evaluate((el) => {
          const column = el.closest('p')!.getBoundingClientRect()
          const bounds = el.querySelector('.katex-html')!.getBoundingClientRect()
          return (
            bounds.width > 0 &&
            bounds.left >= column.left - 1 &&
            bounds.right <= column.right + 1 &&
            el.scrollWidth <= el.clientWidth + 1
          )
        }),
      )
      .toBe(true)
  }
  await page.emulateMedia({ media: 'screen' })
  await expect(display).toHaveClass(/wide/)
  expect(await copyRange(display)).toBe(source)
})

test('a late math renderer preserves a partial source selection until the excerpt is saved', async ({
  page,
}) => {
  test.skip(!full, 'published abstract with nine formulas')
  let release!: () => void
  const held = new Promise<void>((resolve) => {
    release = resolve
  })
  await page.route('**/assets/katex-*.js', async (route) => {
    await held
    await route.continue()
  })
  const area = page.locator('.reader p.abstract .rich')
  const excerpt = btn(page, '摘录到笔记')
  try {
    await lookup(page, 'icml-2025-fPOkujQBVb')
    await title(page).first().click()
    const formula = area.locator('span[title]').filter({ hasText: 'epsilon_n^2' }).first()
    await formula.scrollIntoViewIfNeeded()
    await formula.evaluate((el) => {
      const text = el.firstChild!
      const start = text.textContent!.indexOf('epsilon')
      window.getSelection()!.setBaseAndExtent(text, start + 7, text, start)
    })
    await expect(excerpt).toBeVisible()
  } finally {
    release()
  }
  await expect(area.locator('.katex')).toHaveCount(8)
  expect(await page.evaluate(() => window.getSelection()?.toString())).toBe('epsilon')
  await page.keyboard.press('ControlOrMeta+c')
  await excerpt.click()
  await expect(page.locator('#paper-notes')).toHaveValue('“epsilon”\n')
  await expect(area.locator('.katex')).toHaveCount(9)
  await expectClipboard(page, 'epsilon')
})

test('a formula opens at its occurrence, copies the original and returns to the same line', async ({
  page,
}) => {
  test.skip(!full, 'scrollable expressions with repeated notation')
  await page.setViewportSize({ width: 390, height: 844 })
  await lookup(page, 'iclr-2025-h6ktwCPYxE')
  await title(page).first().click()
  const paragraph = page.locator('.reader p.abstract')
  const wide = paragraph.locator('.tex.wide').first()
  await expect(wide).toBeVisible()
  const browse = btn(page, '浏览摘要公式')
  const dialog = modal(page)
  const code = dialog.locator('code')
  await browse.press('Enter')
  await expect(code).toHaveText('$\\mathcal{F}$')
  await expect(btn(dialog, '上一个公式')).toBeDisabled()
  await btn(dialog, '下一个公式').click()
  await expect(dialog.getByRole('status')).toHaveText('2 / 11')
  await page.keyboard.press('Escape')
  await expect(browse).toBeFocused()

  await wide.evaluate((el) => el.scrollIntoView({ block: 'center' }))
  const y = (await wide.boundingBox())!.y
  const tex = (await wide.getAttribute('title'))!
  await wide.click()
  await expect(dialog).toHaveAccessibleName('原文公式')
  await expect(code).toHaveText(tex)
  await expect(dialog.locator('.tex math')).toHaveCount(1)
  await verifyAccessibility(page)
  await btn(dialog, '复制 TeX').click()
  const manual = dialog.getByText('请复制选中的公式原文。')
  await expect(btn(dialog, '已复制').or(manual)).toBeVisible()
  if (await manual.isVisible()) {
    expect(await page.evaluate(() => getSelection()?.toString())).toBe(tex)
    await page.keyboard.press('ControlOrMeta+c')
  }
  await expectClipboard(page, tex)
  await btn(dialog, '关闭').click()
  expect(Math.abs((await wide.boundingBox())!.y - y)).toBeLessThan(2)
  await wide.press('Enter')
  await expect(code).toHaveText(tex)
  // Late math fonts can wrap an earlier line while the dialog is open.
  // Exercise the same reflow without relying on a slow network or a particular font.
  await page.setViewportSize({ width: 340, height: 844 })
  await page.keyboard.press('Escape')
  await expect(wide).toBeFocused()
  expect(Math.abs((await wide.boundingBox())!.y - y)).toBeLessThan(2)
  await wide.press('Enter')
  await btn(dialog, '摘录到笔记').click()
  const editor = page.locator('#paper-notes')
  await expect(editor).toBeFocused()
  await expect(editor).toHaveValue('“' + tex + '”\n')
})

test('copy and excerpt respect paragraph and formula boundaries in either direction', async ({
  page,
}) => {
  test.skip(!full, 'published mathematical abstract')
  await lookup(page, 'icml-2025-fPOkujQBVb')
  await title(page).first().click()
  const paragraph = page.locator('.reader p.abstract')
  const area = paragraph.locator('.rich')
  await expect(area.locator('.katex')).toHaveCount(9)
  const original = await copyRange(area)
  // Selecting the paragraph makes it the range container. The native
  // copy event may arrive there or on the first word inside it.
  await paragraph.evaluate((p) => getSelection()!.selectAllChildren(p))
  await page.keyboard.press('ControlOrMeta+c')
  await expectClipboard(page, original)

  const equation = area.locator('.tex').first()
  await equation.evaluate((el) => {
    const before = el.previousSibling!
    const offset = before.textContent!.indexOf('nonparametric regression risk of')
    getSelection()!.setBaseAndExtent(el, 0, before, offset)
  })
  await page.keyboard.press('ControlOrMeta+c')
  await btn(page, '摘录到笔记').click()
  const editor = page.locator('#paper-notes')
  const saved = '“nonparametric regression risk of”\n'
  await expect(editor).toHaveValue(saved)
  await editor.blur()
  await expect(page.locator('.notes-area small')).toHaveText('已保存在本机')
  await expectClipboard(page, 'nonparametric regression risk of ')

  await equation.evaluate((el) => {
    getSelection()!.setBaseAndExtent(el, el.childNodes.length, el.nextSibling!, 14)
  })
  await page.keyboard.press('ControlOrMeta+c')
  await expectClipboard(page, ', which is the')
  await page.reload()
  await expect(editor).toHaveValue(saved)
})

test('copying or excerpting a typeset abstract preserves original TeX and the visible caret', async ({
  page,
}) => {
  test.skip(!full, 'long mathematical abstract')
  await lookup(page, 'icml-2025-fPOkujQBVb')
  await title(page).first().click()
  const area = page.locator('.reader p.abstract .rich')
  await expect(area.locator('.katex')).toHaveCount(9)
  const copied = await copyRange(area)
  expect(Array.from(copied)).toHaveLength(2599)
  expect(copied).toContain('$\\mathcal O(\\epsilon_n^2)$')
  expect(copied).not.toContain('\u200b')
  const editor = page.locator('#paper-notes')
  const excerpt = btn(page, '摘录到笔记')
  await excerpt.click()
  await expect(editor).toHaveValue('“' + copied + '”\n')
  await expect(editor).toBeFocused()
  await expect
    .poll(() => editor.evaluate((e) => e.scrollHeight - e.scrollTop - e.clientHeight))
    .toBeLessThan(4)
  await editor.fill('x'.repeat(63997))
  await editor.blur()
  await expect(page.locator('.notes-area small')).toHaveText('已保存在本机')
  await area.scrollIntoViewIfNeeded()
  await copyRange(area)
  await excerpt.click()
  await expect(page.locator('.toast')).toContainText('超过笔记长度上限')
  expect((await editor.inputValue()).length).toBe(63997)
})

test('long bylines keep publication order, accent spelling and the reading position', async ({
  page,
}) => {
  test.skip(!full, '337 authors on the published Global PIQA record')
  await page.setViewportSize({ width: 390, height: 844 })
  await lookup(page, 'neurips-2026-TGSeFxFoPi')
  await title(page).first().click()
  const show = page.locator('.author-list .by-more')
  await show.focus()
  const top = await page.locator('.reader-body').evaluate((el) => el.scrollTop)
  await show.press('Enter')
  const dialog = modal(page)
  const find = dialog.getByRole('searchbox', { name: '在署名中查找' })
  const names = dialog.getByRole('listitem')
  await expect(names).toHaveCount(337)
  const y = (await find.boundingBox())!.y
  await names.last().scrollIntoViewIfNeeded()
  await find.fill('a')
  await expect.poll(() => dialog.locator('.dialog-inner').evaluate((el) => el.scrollTop)).toBeLessThan(2)
  await find.fill('simplicio')
  await expect(names).toHaveCount(1)
  await expect(names).toHaveAttribute('value', '14')
  await expect(names).toHaveText('Afonso Simplício')
  expect(Math.abs((await find.boundingBox())!.y - y)).toBeLessThan(2)
  await find.fill('David David')
  await expect(names).toHaveCount(0)
  await expect(dialog.getByRole('status')).toHaveText('没有匹配的署名')
  await find.fill('Li Li')
  await expect(names).toHaveCount(0)
  await find.fill('simplicio, Afo')
  await expect(names).toHaveText(['Afonso Simplício'])
  await find.press('Escape')
  await expect(names).toHaveCount(337)
  await find.press('Escape')
  await expect(show).toBeFocused()
  expect(await page.locator('.reader-body').evaluate((el) => el.scrollTop)).toBe(top)
  await show.click()
  await find.fill('adelani David')
  await expect(names).toHaveCount(1)
  await expect(names).toHaveAttribute('value', '337')
  const link = names.getByRole('link', { name: 'David Adelani' })
  await expect(link).toHaveAttribute('href', '#/search?s=' + pin.snapshot + '&author=David+Adelani')
  await link.click()
  await expect(dialog).toHaveCount(0)
  await expect(page).toHaveURL(/author=David\+Adelani/)
  expect(page.url()).not.toContain('adelani+David')
  await page.goBack()
  await expect(page.locator('#reader-title')).toContainText('Global PIQA')
})

test('a large comparison keeps paper order, context and focus while moving between columns', async ({
  page,
}) => {
  test.skip(!full, 'full byline with 337 authors')
  await page.setViewportSize({ width: 1040, height: 710 })
  await page.goto('/')
  for (const id of [
    'neurips-2026-TGSeFxFoPi',
    'aaai-2026-41290',
    'acl-2026-long.1232',
    'icml-2025-fPOkujQBVb',
    'acl-2026-long.2172',
  ]) {
    const box = page.locator('#query')
    await box.fill(id)
    await box.press('Enter')
    await expect(title(page).first()).toHaveAttribute('data-open', id)
    await btn(page.locator('.paper-row'), '比较').click()
  }
  await btn(page, '比较 5').click()
  const d = modal(page),
    table = d.locator('.compare-scroll')
  const byline = d.locator('tbody tr').filter({ hasText: '337 人' })
  await expect(byline).toBeVisible()
  expect((await byline.boundingBox())!.height).toBeLessThan(230)
  const authors = btn(byline, '等 337 人')
  await authors.press('Enter')
  const names = page.getByRole('dialog', { name: '全部署名 · 337' })
  await expect(names.getByRole('listitem')).toHaveCount(337)
  await page.keyboard.press('Escape')
  await expect(authors).toBeFocused()
  await btn(d, '查看后一列').click()
  await expect.poll(() => table.evaluate((e) => e.scrollLeft)).toBeGreaterThan(0)
  await table.evaluate((e) => {
    e.scrollLeft = e.scrollWidth
    e.scrollTop = e.scrollHeight
  })
  const link = d.locator('.compare-title')
  const name = await link.last().textContent()
  const move = d.locator('thead th').last().getByRole('button', { name: /^左移/ })
  await move.focus()
  await move.press('Enter')
  await expect(link.nth(3)).toHaveText(name!)
  await expect(link.nth(3)).toBeInViewport()
  await expect.poll(() => table.evaluate((e) => e.scrollLeft)).toBeGreaterThan(0)
  await expect.poll(() => table.evaluate((e) => e.scrollTop)).toBeGreaterThan(0)
  await expect(d.locator('thead :focus')).toHaveCount(1)
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(d.locator('.comparison-mobile article').first()).toContainText('337 人')
  await d.getByRole('combobox').selectOption('abstract')
  const last = await link.last().textContent()
  const up = d.locator('article').last().getByRole('button', { name: /^上移/ })
  await up.focus()
  await up.press('Enter')
  await expect(link.nth(3)).toHaveText(last!)
  await expect(d.locator('article').nth(3).locator(':focus')).toBeInViewport()
  expect(await d.locator('.dialog-inner').evaluate((el) => el.scrollTop)).toBeGreaterThan(0)
})

test('a large review loads visible cards and never exports or filters a partial list', async ({
  page,
}) => {
  test.skip(!full, 'uses SDK results across editions')
  const last = 'acl-2026-long.1232'
  const choices = ['retrieval augmented generation', 'C++', 'RAG']
  const source = new Set(choices.flatMap((q) => expectedPage({ q }).ids))
  source.delete(last)
  const ids = [...source].slice(0, 59).concat(last)
  expect(ids.length).toBeGreaterThan(35)
  let reads = 0
  let interrupted = false
  await page.route('**/search/cards/*.bin', (route) => {
    reads++
    return interrupted ? route.fulfill({ status: 503 }) : route.continue()
  })
  await page.setViewportSize({ width: 393, height: 852 })
  await page.goto('/#/library')
  await btn(page, '更多').click()
  await btn(modal(page), '打开复核文件').click()
  await modal(page)
    .locator('input[type=file]')
    .setInputFiles({
      name: 'selection.json',
      mimeType: 'application/json',
      buffer: Buffer.from(JSON.stringify(review(pin.snapshot, queryFrom({}), ids))),
    })
  await btn(modal(page), '打开结果').click()
  const rows = title(page)
  await expect(rows).toHaveCount(30)
  expect(reads).toBeGreaterThan(0)
  expect(reads).toBeLessThanOrEqual(30)
  const visible = () => rows.evaluateAll((ns) => ns.map((n) => n.dataset.open))
  expect(await visible()).toEqual(ids.slice(0, 30))
  await btn(page, '导出').click()
  const file = await downloadText(page, btn(modal(page), '下载这些论文的复核文件'))
  expect(JSON.parse(file).ids).toEqual(ids)
  await page.keyboard.press('Escape')
  interrupted = true
  await page.locator('.show-more').click()
  const failure = page.locator('.library-entries [role=alert]')
  await expect(failure).toBeVisible()
  expect(await visible()).toEqual(ids.slice(0, 30))
  const filter = page.getByLabel('清单内查找')
  await filter.fill('Does Memory')
  await expect(failure).toBeVisible()
  await expect(page.getByText('没有匹配的记录')).toHaveCount(0)
  await expect(btn(page, '导出')).toHaveCount(0)
  interrupted = false
  await btn(page, '重试').click()
  await expect(rows).toHaveCount(1)
  expect(await visible()).toEqual([last])
  await filter.fill('')
  await expect(rows).toHaveCount(30)
  await rows.last().click()
  const stepper = page.locator('.stepper')
  await expect(stepper.locator('.ordinal')).toContainText(String(ids.length))
  await btn(stepper, '下一篇').click()
  await expect(stepper.locator('.ordinal')).toContainText('31')
  await expect(page.locator('#reader-title')).toBeVisible()
  await btn(stepper, '返回列表').click()
  await expect(rows).toHaveCount(ids.length)
  expect(await visible()).toEqual(ids)
  await expect(rows.nth(30)).toBeInViewport()
})

test('a review from an agent keeps source matches, submitted filters and the selected order', async ({
  page,
}) => {
  test.skip(!full, 'verified NeurIPS and ACL pair')
  const query = queryFrom({ q: 'long-term dialog memory', years: [2026] })
  const ids = ['neurips-2026-NCIPC3ZEFB', 'acl-2026-long.1232']
  const fromAgent = { ...review(pin.snapshot, query, ids), reason: 'CHECK THE TWO METHODS' }
  await page.goto('/#/library')
  await btn(page, '打开复核文件').click()
  await modal(page)
    .locator('input[type=file]')
    .setInputFiles({
      name: 'agent.review.json',
      mimeType: 'application/json',
      buffer: Buffer.from(JSON.stringify(fromAgent)),
    })
  await btn(modal(page), '打开结果').click()
  const rows = title(page)
  await expect(rows).toHaveCount(2)
  expect(await rows.evaluateAll((ns) => ns.map((n) => n.dataset.open))).toEqual(ids)
  await expect(page.locator('.source-query')).toContainText(query.q)
  await expect(page.locator('.source-query')).toContainText('2026')
  await expect(rows.locator('mark')).toHaveCount(4)
  await expect(page.locator('.matched-topic mark')).toHaveText('Dialog')
  await rows.last().click()
  await expect(page.locator('#reader-title mark')).toHaveCount(2)
  await expect(page.locator('.reader p.abstract mark')).toHaveCount(9)
  await btn(page.locator('.stepper'), '返回列表').click()
  const filter = page.getByLabel('清单内查找')
  await filter.fill('does memory')
  await expect(rows).toHaveCount(1)
  await expect(rows.locator('mark')).toHaveText('Does Memory')
  await btn(page, '导出').click()
  const file = await downloadText(page, btn(modal(page), '下载这些论文的复核文件'))
  const back = JSON.parse(file)
  expect(back.ids).toEqual(ids.slice(1))
  expect(back.query).toEqual(fromAgent.query)
  expect(back.snapshot).toBe(pin.snapshot)
  expect(file).not.toMatch(/does memory|CHECK THE TWO METHODS/)
  await page.keyboard.press('Escape')
  await filter.fill('')
  await expect(rows.locator('mark')).toHaveCount(4)
  await page.locator('.review-notice button').click()
  await expect(rows).toHaveCount(expectedPage({ q: query.q, years: [2026] }).ids.length)
  await page.goBack()
  await expect(rows).toHaveCount(2)
})

test('repository and translation setup links work in both languages at phone and desktop widths', async ({
  page,
}) => {
  const root = 'https://github.com/Violet2726/ai-conference-papers'
  await page.goto('/')
  for (const size of [1440, 390, 320]) {
    await page.setViewportSize({ width: size, height: 800 })
    const repo = page.getByRole('banner').getByRole('link', { name: 'GitHub 仓库' })
    await expect(repo).toBeVisible()
    await expect(repo).toHaveAttribute('href', root)
    await expect(repo).toHaveAttribute('target', '_blank')
    await expect(repo).toHaveAttribute('rel', /noreferrer/)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  }
  await lookup(page)
  await expect(page.locator('.repo-link')).toBeHidden()
  for (const en of [false, true]) {
    const menu = btn(page, en ? 'More' : '更多')
    await menu.click()
    await expect(
      modal(page).getByRole('link', { name: en ? 'GitHub repository' : 'GitHub 仓库' }),
    ).toHaveAttribute('href', root)
    await btn(modal(page), en ? 'Translation and jobs' : '翻译与任务').click()
    const self = btn(modal(page), en ? 'Self-hosted' : '自托管')
    const address = modal(page).getByLabel(en ? 'Service address' : '服务地址')
    await expect(self.or(address).first()).toBeVisible()
    if (!(await address.isVisible())) await self.click()
    const guide = modal(page).getByRole('link', { name: en ? 'Setup guide' : '查看配置教程' })
    await expect(guide).toBeVisible()
    const source = process.env.VERCEL_GIT_COMMIT_SHA || process.env.GITHUB_SHA || 'dev/monorepo'
    const file = en ? 'README.en.md' : 'README.md'
    const heading = en ? 'Connect a translation service' : '连接翻译服务'
    expect(readFileSync(file, 'utf8').split(/\r?\n/)).toContain('## ' + heading)
    const expected = file + '#' + heading.toLowerCase().replaceAll(' ', '-')
    expect(decodeURI(await guide.evaluate((a) => (a as HTMLAnchorElement).href))).toBe(
      root + '/blob/' + source + '/web/' + expected,
    )
    await expect(guide).toHaveAttribute('target', '_blank')
    await expect(guide).toHaveAttribute('rel', /noreferrer/)
    expect(await guide.evaluate((a) => a.getBoundingClientRect().right <= innerWidth)).toBe(true)
    await page.keyboard.press('Escape')
    if (!en) {
      await menu.click()
      await btn(modal(page), 'English').click()
      await expect(modal(page)).toHaveCount(0)
      await expect(btn(page, 'More')).toBeVisible()
    }
  }
})

test('reader uses available width and keeps a note through live layout changes', async ({ page }) => {
  await page.setViewportSize({ width: 2048, height: 1000 })
  await page.goto('/')
  const frame = page.locator('.discovery-content')
  const directory = page.locator('.venue-index')
  await expect(directory).toBeVisible()
  const size = (loc: Locator) => loc.evaluate((e) => e.getBoundingClientRect().width)
  expect(await size(directory)).toBeGreaterThan(2048 * 0.8)
  const columns = () =>
    directory.evaluate((e) => getComputedStyle(e).gridTemplateColumns.split(' ').length)
  expect(await columns()).toBe(2)
  const input = page.locator('#query')
  await input.fill(q)
  await page.setViewportSize({ width: 960, height: 800 })
  expect(await columns()).toBe(1)
  await expect(input).toHaveValue(q)
  await expect(input).toBeFocused()
  for (const [width, height] of [
    [2560, 1280],
    [3840, 2160],
  ] as const) {
    await page.setViewportSize({ width, height })
    expect(await columns()).toBe(2)
    await expect(input).toBeFocused()
    await expect(input).toHaveValue(q)
    expect(await frame.evaluate((e) => e.scrollWidth <= e.clientWidth + 1)).toBe(true)
    const tops = await directory
      .locator('.venue-content strong')
      .evaluateAll((items) => items.map((el) => el.getBoundingClientRect().top))
    for (let i = 1; i < tops.length; i += 2) expect(Math.abs(tops[i]! - tops[i - 1]!)).toBeLessThan(1)
  }
  await page.setViewportSize({ width: 2048, height: 960 })
  await input.press('Enter')
  await expect(title(page).first()).toBeVisible()
  expect(await size(page.locator('.paper-row').first())).toBeGreaterThan(1200)
  await title(page).first().click()
  const notes = page.locator('#paper-notes')
  await expect(notes).toBeVisible()
  const beside = () =>
    page.locator('.reader-paper').evaluate((p) => {
      const text = p.getBoundingClientRect()
      const note = document.querySelector('.notes-area')!.getBoundingClientRect()
      return note.left >= text.right && note.top < text.bottom
    })
  expect(await beside()).toBe(true)
  await notes.fill('Keep the setup and evaluation separate.')
  await page.setViewportSize({ width: 1366, height: 768 })
  await expect.poll(beside).toBe(false)
  await expect(notes).toHaveValue('Keep the setup and evaluation separate.')
  await expect(notes).toBeFocused()
  await expect(notes).toBeInViewport()
  await page.setViewportSize({ width: 2048, height: 960 })
  await expect.poll(beside).toBe(true)
  await expect(notes).toHaveValue('Keep the setup and evaluation separate.')
  await notes.blur()
  await expect(page.locator('.notes-area small')).toHaveText('已保存在本机')
})
test('conference details and library tabs reflow with window width and text scale', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1000 })
  await page.goto('/#/venues')
  await expect(page.locator('.matrix')).toBeVisible()
  const beside = () =>
    page
      .locator('.editions')
      .evaluate(
        (el) =>
          el.getBoundingClientRect().left >=
          document.querySelector('.matrix-box')!.getBoundingClientRect().right,
      )
  expect(await beside()).toBe(true)
  const picker = page.locator('.editions select')
  const year = await picker.inputValue()
  await page.setViewportSize({ width: 980, height: 760 })
  expect(await beside()).toBe(false)
  await expect(picker).toHaveValue(year)
  await page.goto('/#/library')
  await expect(page.locator('.library-content .tabs')).toHaveCSS('flex-direction', 'row')
  await page.setViewportSize({ width: 1440, height: 900 })
  await expect(page.locator('.library-content .tabs')).toHaveCSS('flex-direction', 'column')
  await page.evaluate(() => {
    localStorage.setItem('papers.scale', 'larger')
    localStorage.setItem('papers.language', 'en')
  })
  await page.reload()
  await page.setViewportSize({ width: 1105, height: 740 })
  await expect(page.locator('.library-content .tabs')).toHaveCSS('flex-direction', 'row')
  await expect(page.locator('.main-more')).toBeInViewport()
  expect(await page.locator('.bar-width').evaluate((e) => e.scrollWidth <= e.clientWidth + 1)).toBe(true)
})

test('preprint identity and unresolved identifiers stay distinct from the conference record', async ({
  page,
}) => {
  test.skip(!full, 'Requires the reviewed bibliography')
  const search = async (q: string, id: string) => {
    const query = new URLSearchParams({ s: pin.snapshot, q, paper: id })
    await page.goto('/#/search?' + query)
    await expect(page.locator('#reader-title')).toBeVisible()
  }
  await search('arXiv:2302.02091', 'aaai-2023-25071')
  const details = page.locator('.reader .source-list')
  await expect(page.locator('.reader .attribution')).toContainText('AAAI 2023')
  await details.locator('summary').click()
  await expect(details.getByRole('link', { name: /2302.02091v1/ })).toHaveAttribute(
    'href',
    'https://arxiv.org/abs/2302.02091v1',
  )
  await search('10.1145/3774904.3792600', 'www-2026-3774904.3792600')
  const reader = page.locator('.reader')
  await expect(reader.getByRole('link', { name: /DBLP/ })).toHaveAttribute(
    'href',
    'https://dblp.org/rec/conf/www/ZhaoLPYX26',
  )
  await expect(reader.locator('.attribution')).toContainText('摘要可能与出版稿不同')
  if (!(await details.evaluate((el) => (el as HTMLDetailsElement).open)))
    await details.locator('summary').click()
  await expect(reader.locator('.source-list')).toContainText('DOI 未解析')
  await expect(reader.locator('a[href="https://doi.org/10.1145/3774904.3792600"]')).toHaveCount(0)
  await search('10.1145/3774904.3792603', 'www-2026-3774904.3792603')
  await expect(reader.locator('.missing')).toContainText('无法确认这份摘要是否属于该论文')
  await expect(reader).toContainText('Yang Chang')
  await expect(reader).not.toContainText('Lin Jiang')
  await expect(reader.getByRole('link', { name: /书目核对/ })).toHaveAttribute(
    'href',
    'https://publications.hse.ru/pubs/share/direct/1152301113.pdf#page=81',
  )
  await expect(reader.locator('a[href*="2510.14641"]')).toHaveCount(0)
  await search('iclr-2026-Bp3I456do5', 'iclr-2026-Bp3I456do5')
  await expect(reader.locator('.abstract-block')).toContainText('DDR-IMVC')
  await expect(reader.locator('.abstract-block')).not.toContainText('LLM-DAMVC')
  await expect(reader.locator('.attribution')).toContainText('出版稿首页')
  await search('10.1145/3637528.3671703', 'kdd-2024-3637528.3671703')
  await expect(reader.locator('.attribution')).toContainText('KDD 2024')
  if (!(await details.evaluate((el) => (el as HTMLDetailsElement).open)))
    await details.locator('summary').click()
  await expect(reader.locator('.source-list a[href="https://arxiv.org/abs/2406.12501"]')).toBeVisible()
  await expect(reader.locator('.source-list')).toContainText('已发表')
})

test('exploring a question keeps its scope, evidence and mode through history and reading', async ({
  page,
}) => {
  const question = 'How does retrieval improve generation?'
  await page.goto('/')
  const field = page.getByLabel('检索字段'),
    input = page.locator('#query')
  await btn(page, '主题探索').click()
  await expect(field).toHaveValue('explore')
  await expect(input).toBeFocused()
  await input.fill(question)
  await input.press('Enter')
  await expect(page).toHaveURL(/explore=1/)
  const reason = page.locator('.topic-info')
  await reason.locator('summary').click()
  await expect(reason).toContainText('retrieval')
  await expect(reason).toContainText('generation')
  if (full)
    await expect(title(page).first()).toHaveAttribute(
      'data-open',
      expectedPage({ q: question, explore: true }).ids[0]!,
    )
  await verifyAccessibility(page)
  const saved = btn(page, '保存检索')
  await saved.click()
  await expect(saved).toHaveAttribute('aria-pressed', 'true')
  const url = page.url()
  await title(page).first().click()
  await expect(page.locator('#reader-title')).toBeVisible()
  await page.goBack()
  await expect(page).toHaveURL(url)
  await expect(field).toHaveValue('explore')
  await expect(input).toHaveValue(question)
  await page.reload()
  await expect(field).toHaveValue('explore')
  await expect(saved).toHaveAttribute('aria-pressed', 'true')
  await expect(title(page).first()).toBeVisible()
  await page.locator('.brand').click()
  await expect(page.locator('.recent-query')).toContainText('主题探索')
})

test('one strict match can be broadened explicitly and restored without reinterpreting edits', async ({
  page,
}) => {
  if (example) {
    // A common term alone can fall below the minimum coverage weight.
    await lookup(page, 'retrieval agents')
    await expect(title(page)).toHaveCount(1)
    await btn(page, '按主题探索').click()
    await expect(page.locator('.topic-info')).toContainText('retrieval · agent')
    await expect(title(page)).toHaveAttribute('data-open', 'iclr-2025-a')
    await expect(btn(page, '按主题探索')).toHaveCount(0)
  }
  const text = full ? 'long document summarization factual consistency' : 'retrieval rag agents'
  await lookup(page, text)
  await expect(title(page)).toHaveCount(1)
  const first = await title(page).getAttribute('data-open')
  const strict = page.url()
  const explore = btn(page, '按主题探索')
  await explore.click()
  await expect(page).toHaveURL(/explore=1/)
  await expect(title(page).nth(1)).toBeVisible()
  await expect(explore).toHaveCount(0)
  await page.goBack()
  await expect(page).toHaveURL(strict)
  // History updates before the worker commits the strict page. The old
  // rows can still be in the DOM (inert) while the request is running.
  await expect(title(page)).toHaveCount(1)
  await expect(title(page)).toHaveAttribute('data-open', first!)
  await expect(explore).toBeVisible()
  await expect(page.locator('.topic-info')).toHaveCount(0)
  await expect(page.locator('.results-scroll')).toHaveAttribute('aria-busy', 'false')
  const input = page.locator('#query')
  await input.fill('retrieval -unknownexampleterm')
  await expect(explore).toHaveCount(0)
  await input.fill('retrieval "unknownexampleterm"')
  await input.press('Enter')
  await expect(btn(page, '修改检索词')).toBeVisible()
  await expect(explore).toHaveCount(0)
})

test('zero results can broaden explicitly without losing filters, and a name search keeps accents', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const venue = full ? 'acl' : 'iclr'
  await page.goto('/#/search?q=retrieval+unknownexampleterm&venue=' + venue)
  await expect(title(page)).toHaveCount(0)
  await btn(page, '按主题探索').click()
  await expect(title(page).first()).toBeVisible()
  await expect(page).toHaveURL(new RegExp('venue=' + venue + '&explore=1'))
  const info = page.locator('.topic-info')
  await info.locator('summary').click()
  await expect(info).toContainText('unknownexampleterm')
  await expect(info.locator('.topic-query')).toHaveText('retrieval unknownexampleterm')
  await expect(page.locator('.criteria')).toContainText(venue.toUpperCase())
  await page.goBack()
  await expect(btn(page, '按主题探索')).toBeVisible()
  await page.goto('/')
  const field = page.getByLabel('检索字段'),
    input = page.locator('#query')
  await field.selectOption('author')
  await input.fill(full ? 'Scholkopf Bernhard' : 'Li Wei')
  await input.press('Enter')
  await expect(title(page).first()).toBeVisible()
  await expect(page.locator('.author-names mark').first()).toHaveText(
    full ? 'Bernhard Schölkopf' : 'Wei Li',
  )
  await expect(page).toHaveURL(/author=/)
  await expect(page).not.toHaveURL(/explore=1/)
})

test('a narrow search gives editing the full row and preserves the original question', async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 710 })
  await lookup(page, 'retrieval')
  await page.addStyleTag({ content: 'html{font-size:125% !important}' })
  const field = page.getByLabel('检索字段'),
    input = page.locator('#query')
  await field.selectOption('explore')
  const question = 'How can retrieval improve text generation?'
  await input.fill(question)
  await input.focus()
  expect(await input.evaluate((e) => e.clientWidth)).toBeGreaterThan(140)
  await btn(page.getByRole('search'), '检索').click()
  await expect(page).toHaveURL(/explore=1/)
  await page.locator('.topic-info summary').click()
  await expect(page.locator('.topic-query')).toHaveText(question)
  await btn(page, '更多').click()
  await expect(modal(page).getByRole('link', { name: 'GitHub 仓库' })).toBeVisible()
  await page.keyboard.press('Escape')
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await input.focus()
  await btn(page, '清空输入').click()
  await expect(input).toHaveValue('')
})

test('show the expanded meanings and restore the original query when navigating back', async ({
  page,
}) => {
  test.skip(!full, 'Acronym definitions require recurring evidence in the full catalog')
  await page.setViewportSize({ width: 360, height: 780 })
  await page.goto('/#/search?s=' + pin.snapshot + '&q=DPO+OR+ICL&expand=1')
  const expansions = page.locator('.expanded-terms')
  await expect(expansions).toContainText('DPO → direct preference optimization')
  await expect(expansions).toContainText('ICL → in context learning')
  await expect(title(page).first()).toHaveAttribute(
    'data-open',
    expectedPage({ q: 'DPO OR ICL', expand: true }).ids[0]!,
  )
  const search = page.locator('#query')
  await search.fill('"DPO"')
  await search.press('Enter')
  await expect(page).toHaveURL(/q=%22DPO%22/)
  await expect(expansions).toHaveCount(0)
  await page.goBack()
  await expect(expansions).toContainText('DPO → direct preference optimization')
  await expect(search).toHaveValue('DPO OR ICL')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360)
})

test('resume restores the paper in its result set and forgets a deleted search', async ({ page }) => {
  await lookup(page, 'retrieval')
  const second = title(page).nth(1)
  const id = await second.getAttribute('data-open')
  const total = await title(page).count()
  await second.click()
  await expect(page.locator('#reader-title')).toBeVisible()
  const home = page.locator('.brand')
  await home.click()
  const resume = page.locator('.resume')
  await expect(resume).toBeVisible()
  // Opening a paper from the research workspace has no replacement query.
  await btn(page, '查看全部阅读记录').click()
  await expect(btn(page, '最近阅读')).toHaveAttribute('aria-pressed', 'true')
  await expect(title(page).first()).toHaveAttribute('data-open', id!)
  await title(page).first().click()
  await expect(page.locator('#reader-title')).toBeVisible()
  await home.click()
  await expect(resume).toBeVisible()
  await page.reload()
  await resume.click()
  await expect(page.locator('#query')).toHaveValue('retrieval')
  await expect(title(page)).toHaveCount(total)
  await expect(second).toHaveAttribute('aria-current', 'true')
  await btn(page.locator('.stepper'), '上一篇').click()
  await expect(title(page).first()).toHaveAttribute('aria-current', 'true')
  await page.goBack()
  await expect(second).toHaveAttribute('aria-current', 'true')
  await expect(page.locator('#reader-title')).toHaveText(await second.innerText())
  await home.click()
  await btn(page, '删除记录 retrieval').click()
  await expect(page.locator('.recent-query')).toHaveCount(0)
  await resume.click()
  await expect(page.locator('#query')).toHaveValue(id!)
  await expect(title(page)).toHaveCount(1)
  await home.click()
  await expect(page.locator('.recent-query')).toHaveCount(0)
})

test('notes are discoverable without a bookmark and an explicit list choice survives reload', async ({
  page,
}) => {
  await lookup(page, 'retrieval')
  const paper = title(page).first()
  const id = await paper.getAttribute('data-open')
  await paper.click()
  await page.locator('#paper-notes').fill('Compare the ablation with Table 3.')
  await expect(page.locator('.notes-area small')).toHaveText('已保存在本机')
  await page.goto('/#/library')
  await expect(paper).toHaveAttribute('data-open', id!)
  await expect(page.locator('.paper-row')).toContainText('Compare the ablation')
  await page.reload()
  await expect(paper).toHaveAttribute('data-open', id!)
  await page.locator('.tabs button').filter({ hasText: '已收藏' }).click()
  await expect(title(page)).toHaveCount(0)
  await page.reload()
  await expect(page.locator('.library-content')).toContainText('还没有收藏论文')
  await expect(title(page)).toHaveCount(0)
})

test('search examples use the selected field and reading survives a change of resolution', async ({
  page,
}) => {
  await page.goto('/')
  const input = page.locator('#query')
  const field = page.getByLabel('检索字段')
  for (const scope of ['title', 'author', 'abstract', 'explore']) {
    await field.selectOption(scope)
    const example = page.locator('.suggestions > div button').first()
    const text = await example.innerText()
    await example.click()
    await expect(title(page).first()).toBeVisible()
    const params = new URLSearchParams(page.url().split('?')[1])
    if (scope === 'author') expect(params.get('author')).toBe(text)
    else if (scope === 'explore') {
      expect(params.get('explore')).toBe('1')
      expect(params.get('q')).toBe(text)
    } else expect(params.get('q')).toBe(scope + ':"' + text + '"')
    await page.locator('.brand').click()
  }
  await page.setViewportSize({ width: 320, height: 710 })
  const scale = await page.addStyleTag({ content: 'html{font-size:125% !important}' })
  const years = page.locator('.years')
  expect(await years.evaluate((e) => e.scrollWidth <= e.clientWidth + 1)).toBe(true)
  await scale.evaluate((el) => el.parentNode?.removeChild(el))
  await input.fill('retrieval')
  await input.press('Enter')
  const first = title(page).first()
  await expect(first).toBeVisible()
  await page.setViewportSize({ width: 2560, height: 1440 })
  const brand = async () => page.locator('.brand').evaluate((el) => el.getBoundingClientRect().left)
  const x = await brand()
  await first.click()
  await expect(page.locator('#reader-title')).toBeVisible()
  expect(await brand()).toBeCloseTo(x, 0)
  const note = page.locator('#paper-notes')
  await note.fill('Check dataset overlap.')
  await page.setViewportSize({ width: 3840, height: 2160 })
  await expect(note).toBeFocused()
  await expect(note).toHaveValue('Check dataset overlap.')
  const dims = await page.locator('.reader-paper').evaluate((el) => {
    const r = el.getBoundingClientRect()
    const region = document.querySelector('.reader')!.getBoundingClientRect()
    return {
      inset: r.left - region.left,
      width: r.width,
      right: r.right,
      note: document.querySelector('.notes-area')!.getBoundingClientRect().left,
    }
  })
  expect(dims.inset).toBeLessThan(dims.width / 4)
  expect(dims.note).toBeGreaterThan(dims.right)
})

test('the search destination returns to committed work without publishing a library filter', async ({
  page,
}) => {
  test.skip(!full, 'catalog with several ACL pages')
  await page.setViewportSize({ width: 1366, height: 768 })
  await lookup(page)
  const top = page.getByRole('navigation', { name: '主导航' })
  await expect(top.getByRole('link', { name: '论文检索' })).toHaveAttribute('aria-current', 'page')
  await page.locator('.rail .facet-option').filter({ hasText: 'ACL' }).click()
  await expect(page.locator('.criteria')).toContainText('ACL')
  await page.getByLabel('结果排序').selectOption('oldest')
  await expect(page).toHaveURL(/sort=oldest/)
  await btn(page, '下一页').click()
  await expect(page).toHaveURL(/page=2/)
  const row = page.locator('.paper-row').nth(5)
  const expected = page.url()
  await row.locator('.bookmark').click()
  await expect(row.locator('.bookmark')).toHaveAttribute('aria-pressed', 'true')
  const pane = page.locator('.results-scroll')
  await pane.evaluate((e) => (e.scrollTop = 685))
  const topBefore = await pane.evaluate((e) => e.scrollTop)
  expect(topBefore).toBeGreaterThan(400)
  await page.locator('#query').fill('not yet submitted')
  await top.getByRole('link', { name: /阅读清单/ }).click()
  await page.getByLabel('清单内查找').fill('private notes')
  await top.getByRole('link', { name: '会议浏览' }).click()
  await expect(page.locator('.matrix')).toBeVisible()
  await top.getByRole('link', { name: '论文检索' }).click()
  await expect(page).toHaveURL(expected)
  await expect(page.locator('#query')).toHaveValue(q)
  await expect(page.locator('.criteria')).toContainText('ACL')
  await expect(page.getByLabel('结果排序')).toHaveValue('oldest')
  await expect.poll(() => pane.evaluate((e) => e.scrollTop)).toBeCloseTo(topBefore, 0)
  await title(page).nth(5).click()
  const selected = page.url()
  await expect(page.locator('#reader-title')).toBeVisible()
  await top.getByRole('link', { name: /阅读清单/ }).click()
  await expect(page.getByLabel('清单内查找')).toHaveValue('private notes')
  await page.setViewportSize({ width: 390, height: 844 })
  await btn(page.locator('.below'), '检索').click()
  await expect(page).toHaveURL(selected)
  await expect(page.locator('#reader-title')).toBeVisible()
  await btn(page.locator('.reader-top'), '返回列表').click()
  await expect(page).toHaveURL(expected)
  await btn(page.locator('.below'), '检索').click()
  await expect(page.locator('.intro')).toBeVisible()
  expect(await page.evaluate(() => JSON.stringify(history.state))).not.toMatch(
    /private notes|not yet submitted/,
  )
})

test('work tools stay at their trigger, dismiss without changing the view and return focus', async ({
  page,
}) => {
  await page.goto('/')
  const menu = btn(page, '更多')
  await menu.focus()
  await page.keyboard.press('Enter')
  const panel = modal(page)
  await expect(panel).toBeVisible()
  await page.keyboard.press('Tab')
  await expect(btn(panel, '打开复核文件')).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(menu).toBeFocused()
  await menu.click()
  await page.locator('#query').click()
  await expect(panel).toHaveCount(0)
  await expect(page.locator('#query')).toBeFocused()
  await expect(btn(page, '翻译与任务')).toBeVisible()
  await btn(page, '翻译与任务').click()
  await expect(panel).toHaveAccessibleName('连接翻译服务')
  await page.keyboard.press('Escape')
})

test('every work tool opens without a second trip to the server, including the icon inside the button', async ({
  page,
  context,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/#/venues')
  await expect(page.locator('.matrix')).toBeVisible()
  const menu = btn(page, '更多')
  const panel = modal(page)
  await context.setOffline(true)
  for (const [command, heading] of [
    ['检索记录', '检索记录'],
    ['翻译与任务', '连接翻译服务'],
    ['打开复核文件', '打开复核文件'],
    ['检索帮助', '检索帮助'],
    ['目录与来源', '目录与来源'],
    ['设置与备份', '设置'],
  ] as const) {
    await menu.click()
    await btn(panel, command).locator('svg').click()
    await expect(panel).toHaveAccessibleName(heading)
    await page.keyboard.press('Escape')
    await expect(panel).toHaveCount(0)
    await expect(menu).toBeFocused()
  }
  await menu.click()
  await btn(panel, '深色外观').locator('svg').click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await expect(panel).toHaveCount(0)
  await menu.click()
  await btn(panel, 'English').click()
  await expect(btn(page, 'More')).toBeVisible()
  await expect(panel).toHaveCount(0)
})

test('settings keep the active section reachable by keyboard and reflect reading changes in place', async ({
  page,
}) => {
  await page.goto('/')
  const trigger = btn(page, '设置')
  await trigger.focus()
  await page.keyboard.press('Enter')
  const panel = modal(page)
  const reading = panel.getByRole('tab', { name: '阅读与外观' })
  await expect(reading).toBeFocused()
  await page.keyboard.press('ArrowLeft')
  await expect(panel.getByRole('tab', { name: '离线与服务' })).toBeFocused()
  await expect(panel.getByRole('tabpanel')).toHaveAccessibleName('离线与服务')
  await page.keyboard.press('Home')
  await expect(reading).toHaveAttribute('aria-selected', 'true')
  await page.keyboard.press('Tab')
  await expect(panel.getByLabel('界面语言')).toBeFocused()
  await panel.getByLabel('正文字号').selectOption('21')
  await expect(page.locator('html')).toHaveCSS('--reader-size', '1.3125rem')
  await panel.getByLabel('界面语言').selectOption('en')
  await expect(panel.getByRole('tab', { name: 'Reading & display' })).toHaveAttribute(
    'aria-selected',
    'true',
  )
  await page.keyboard.press('Escape')
  await expect(btn(page, 'Settings')).toBeFocused()
  await page.reload()
  await expect(page.locator('html')).toHaveCSS('--reader-size', '1.3125rem')
})

test('interrupted history cleanup keeps both visits and queries until retry', async ({ page }) => {
  await lookup(page)
  await title(page).first().click()
  await page.locator('#paper-notes').fill('Keep this finding')
  await page.locator('#paper-notes').blur()
  await expect(page.locator('.notes-area small')).toHaveText('已保存在本机')
  await page.locator('.reader-body').evaluate((el) => {
    el.scrollTop = el.scrollHeight
    el.dispatchEvent(new Event('scroll'))
  })
  await btn(page, '设置').click()
  const panel = modal(page)
  await panel.getByRole('tab', { name: '资料与备份' }).click()
  const records = async () => {
    const { papers, queries } = JSON.parse(await downloadText(page, btn(panel, '导出私人备份')))
    return { papers, queries }
  }
  const before = await records()
  expect(before.queries[0].query.q).toBe(q)
  expect(before.papers[0].opened).toBeGreaterThan(0)
  expect(before.papers[0].position.ratio).toBeGreaterThan(0)
  await btn(panel, '清除历史记录').click()
  await page.evaluate(() => {
    const real = IDBDatabase.prototype.transaction
    IDBDatabase.prototype.transaction = function (...args) {
      const tx = real.apply(this, args)
      if (
        this.name === 'conference-papers' &&
        tx.mode === 'readwrite' &&
        tx.objectStoreNames.contains('queries')
      ) {
        IDBDatabase.prototype.transaction = real
        queueMicrotask(() => tx.abort())
      }
      return tx
    }
  })
  await btn(panel, '确认清除').click()
  await expect(panel.getByRole('alert')).toBeVisible()
  await expect(panel).not.toContainText('已清除所选记录')
  expect(await records()).toEqual(before)
  await btn(panel, '清除历史记录').click()
  await btn(panel, '确认清除').click()
  await expect(panel).toContainText('已清除所选记录')
  const after = await records()
  expect(after.papers[0]).toMatchObject({ note: 'Keep this finding', opened: 0 })
  expect(after.papers[0].position).toBeUndefined()
  expect(after.queries).toEqual([])
})

test('a blocked upgrade cannot move temporary notes, saves or history to a different database', async ({
  page,
  context,
}) => {
  const holder = await context.newPage()
  await holder.goto('/catalog.json')
  const db = await holder.evaluateHandle(
    () =>
      new Promise<IDBDatabase>((resolve, reject) => {
        const req = indexedDB.open('conference-papers', 1)
        req.onsuccess = () => resolve(req.result)
        req.onerror = () => reject(req.error)
      }),
  )
  // Run the app's open as an actual upgrade. Another tab holds the old version.
  await page.addInitScript(() => {
    const open = IDBFactory.prototype.open
    IDBFactory.prototype.open = function (name, version) {
      if (name !== 'conference-papers' || version !== 1) return open.call(this, name, version)
      const req = open.call(this, name, 2)
      const done = () => (document.documentElement.dataset.settled = 'yes')
      req.addEventListener('success', done)
      req.addEventListener('error', done)
      return req
    }
  })
  await lookup(page)
  await expect(page.locator('.storage-notice')).toContainText('临时模式')
  await title(page).first().click()
  await btn(page.locator('.reader-tools'), '收藏').click()
  await page.locator('#paper-notes').fill('Keep both the note and its source')
  await page.locator('#paper-notes').blur()
  await expect(page.locator('.notes-area small')).toContainText('仅保存在当前页')
  await expect(btn(page.locator('.reader-tools'), '已收藏')).toBeVisible()
  await db.evaluate((connection) => connection.close())
  await expect(page.locator('html')).toHaveAttribute('data-settled', 'yes')
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await btn(page, '备份资料').click()
  const data = JSON.parse(await downloadText(page, btn(modal(page), '导出私人备份')))
  expect(data.papers[0].note).toBe('Keep both the note and its source')
  expect(data.papers[0].saved).toBeGreaterThan(0)
  expect(data.papers[0].opened).toBeGreaterThan(0)
  expect(data.queries[0].query.q).toBe(q)
  expect(await db.evaluate((connection) => connection.version)).toBe(1)
  await expect(modal(page).getByText('从备份恢复')).toHaveCount(0)
  const actual = await holder.evaluate(
    () =>
      new Promise((resolve, reject) => {
        const req = indexedDB.open('conference-papers')
        req.onsuccess = () => {
          resolve([req.result.version, ...req.result.objectStoreNames])
          req.result.close()
        }
        req.onerror = () => reject(req.error)
      }),
  )
  expect(actual).toEqual([1])
})

test('aborted library writes never claim a bookmark or discard the draft on retry', async ({ page }) => {
  await lookup(page)
  await title(page).first().click()
  await expect(page.locator('#reader-title')).toBeVisible()
  await page.evaluate(() => {
    const put = IDBObjectStore.prototype.put
    let save = true,
      note = true
    IDBObjectStore.prototype.put = function (value, key) {
      const req = put.call(this, value, key)
      if (this.name === 'papers' && ((save && value.saved) || (note && value.note))) {
        if (value.note) note = false
        else save = false
        this.transaction.abort()
      }
      return req
    }
  })
  const tools = page.locator('.reader-tools')
  await btn(tools, '收藏').click()
  await expect(page.locator('.toast')).toContainText('本机读写失败')
  await btn(tools, '收藏').click()
  await expect(btn(tools, '已收藏')).toBeVisible()
  const note = page.locator('#paper-notes')
  await note.fill('Keep this draft')
  await note.blur()
  await expect(page.locator('.notes-area small')).toHaveText('保存失败')
  await expect(note).toHaveValue('Keep this draft')
  await btn(page, '重新保存').click()
  await expect(page.locator('.notes-area small')).toHaveText('已保存在本机')
  await page.reload()
  await expect(note).toHaveValue('Keep this draft')
  await expect(btn(tools, '已收藏')).toBeVisible()
})

test('retrying an interrupted note cannot authorize replacing a later edit', async ({
  page,
  context,
}) => {
  await lookup(page)
  const rows = page.locator('.paper-row')
  for (const n of [0, 1]) await btn(rows.nth(n), '比较').click()
  await title(page).first().click()
  const note = page.locator('#paper-notes')
  await note.waitFor()
  const other = await context.newPage()
  await other.goto(page.url())
  await page.evaluate(() => {
    const put = IDBObjectStore.prototype.put
    IDBObjectStore.prototype.put = function (value, key) {
      const req = put.call(this, value, key)
      if (this.name === 'papers' && value.note) {
        IDBObjectStore.prototype.put = put
        this.transaction.abort()
      }
      return req
    }
  })
  await note.fill('Interrupted draft')
  await note.blur()
  await expect(page.locator('.notes-area small')).toHaveText('保存失败')
  const otherNote = other.locator('#paper-notes')
  await otherNote.fill('Reviewed conclusion')
  await otherNote.blur()
  await expect(other.locator('.notes-area small')).toHaveText('已保存在本机')
  await btn(other.locator('.reader-tools'), '收藏').click()
  // Observe a later edit in the first tab before it retries the draft.
  await expect(btn(page.locator('.reader-tools'), '已收藏')).toBeVisible()
  await btn(page, '重新保存').click()
  await expect(page.locator('.conflict')).toContainText('Reviewed conclusion')
  await expect(note).toHaveValue('Interrupted draft')
  await expect(otherNote).toHaveValue('Reviewed conclusion')
  await page.locator('.comparison-link').click()
  await btn(modal(page), '显示本机笔记').click()
  await expect(modal(page).getByRole('textbox').first()).toHaveValue('Interrupted draft')
  await btn(modal(page), '采用本机版本').click()
  await page.keyboard.press('Escape')
  await expect(note).toHaveValue('Reviewed conclusion')
  await expect(page.locator('.conflict, .storage-notice')).toHaveCount(0)
})

test('a closed connection offers only actions that can still preserve work', async ({ page }) => {
  await lookup(page)
  await title(page).first().click()
  const note = page.locator('#paper-notes')
  await note.waitFor()
  await page.evaluate(
    () =>
      new Promise<void>((resolve, reject) => {
        const req = indexedDB.open('conference-papers', 2)
        req.onupgradeneeded = () => req.transaction!.abort()
        req.onsuccess = () => reject(new Error('unexpected upgrade'))
        req.onerror = () => resolve()
      }),
  )
  const notice = page.locator('.storage-notice')
  await expect(btn(notice, '刷新页面')).toBeVisible()
  await expect(notice).not.toContainText('草稿')
  await note.fill('Not committed')
  await note.blur()
  await expect(page.locator('.notes-area small')).toHaveText('保存失败')
  await expect(btn(page, '重新保存')).toHaveCount(0)
  await expect(btn(notice, '刷新页面')).toHaveCount(0)
  const drafts = JSON.parse(await downloadText(page, btn(notice, '下载草稿')))
  expect(drafts).toEqual([
    { id: new URLSearchParams(page.url().split('?')[1]).get('paper'), note: 'Not committed' },
  ])
})
