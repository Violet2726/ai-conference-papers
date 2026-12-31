import { test, expect } from '@playwright/test'
import type { Page } from '@playwright/test'
import { execFileSync, spawn } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { createInterface } from 'node:readline'
import { once } from 'node:events'
import { join, resolve } from 'node:path'
import { readFileSync } from 'node:fs'
const service = process.env.ACP_TEST_SERVICE
const assets = process.env.ACP_TEST_ASSETS
const bwrap = process.env.ACP_TEST_BWRAP
const pin = JSON.parse(readFileSync('dist/catalog.json', 'utf8'))
const paperId = 'icml-2025-x5RQnF7Vw9'
const d = (page: Page) => page.getByRole('dialog')
const button = (page: Page, name: string) => d(page).getByRole('button', { name, exact: true })
test.use({ trace: 'off', screenshot: 'off', video: 'off' })
if (
  service &&
  (!process.env.ACP_DATA ||
    pin.snapshot !== JSON.parse(readFileSync('../paperdata/pin.json', 'utf8')).snapshot)
)
  throw Error('The service integration requires ACP_DATA and the pinned production build.')
test.skip(!service, 'Requires the isolated PDF runtime in translation/.')
async function integration(
  page: Page,
  url: string,
  run: (origin: string, login: () => Promise<void>) => Promise<void>,
  withPDF = false,
) {
  const token = randomBytes(32).toString('base64url')
  const args = [
    '-m',
    'scripts.local_session',
    '--origin',
    new URL(url).origin,
    '--catalog',
    resolve(process.env.ACP_DATA!),
    '--snapshot',
    pin.snapshot,
  ]
  if (withPDF) args.push('--pdf', '--assets', assets!, '--bwrap', bwrap!)
  const proc = spawn(join(service!, '.venv', 'bin', 'python'), args, {
    cwd: service!,
    stdio: ['pipe', 'pipe', 'ignore'],
    env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' },
  })
  const closed = once(proc, 'close')
  const lines = createInterface({ input: proc.stdout })
  try {
    proc.stdin.end(token + '\n')
    const result = await lines[Symbol.asyncIterator]().next()
    if (!result.value) throw Error('Local service did not start')
    const origin = JSON.parse(result.value).url
    expect(origin).toMatch(/^http:\/\/127\.0\.0\.1:\d+$/)
    await expect
      .poll(
        async () => {
          try {
            return (await page.request.get(origin + '/readyz')).ok()
          } catch {
            return false
          }
        },
        { timeout: 45000 },
      )
      .toBe(true)
    const login = async () => {
      const self = button(page, '自托管')
      const address = d(page).getByLabel('服务地址')
      await expect(self.or(address).first()).toBeVisible()
      if (!(await address.isVisible())) await self.click()
      await d(page).getByLabel('服务地址').fill(origin)
      await button(page, '检查服务').click()
      const tokenField = d(page).getByLabel('服务令牌')
      await expect(tokenField).toBeFocused()
      await tokenField.fill(token)
      await button(page, '连接服务').click()
      await expect(button(page, '断开连接')).toBeVisible()
    }
    await run(origin, login)
    const session = await page.context().storageState({ indexedDB: true })
    expect(JSON.stringify(session).includes(token)).toBe(false)
    expect(page.url().includes(token)).toBe(false)
  } finally {
    lines.close()
    if (proc.exitCode === null) proc.kill('SIGTERM')
    await closed
  }
}
async function openSummary(page: Page) {
  await page.goto('/#/search?s=' + pin.snapshot + '&venue=icml&paper=' + paperId)
  await expect(page.locator('#reader-title')).toContainText('Bayesian')
  await page.locator('.paper-actions').getByRole('button', { name: '翻译', exact: true }).click()
}
async function tools(page: Page) {
  const trigger = page.getByRole('button', { name: '翻译与任务', exact: true })
  if (!(await trigger.isVisible())) await page.getByRole('button', { name: '更多', exact: true }).click()
  await trigger.click()
}
test('real local session, explicit consent, disconnected acknowledgement and private translation', async ({
  page,
  baseURL,
}) => {
  test.setTimeout(180000)
  await integration(page, baseURL!, async (origin, login) => {
    let posts = 0
    let lists = 0
    const external: string[] = []
    page.on('request', (req) => {
      if (req.url().startsWith(origin + '/') && req.method() === 'POST') posts++
      if (req.method() === 'GET' && req.url().startsWith(origin + '/v1/translations?')) lists++
      if (
        /^https?:/.test(req.url()) &&
        ![origin, new URL(baseURL!).origin].includes(new URL(req.url()).origin)
      )
        external.push(new URL(req.url()).origin)
    })
    await openSummary(page)
    expect(posts).toBe(0)
    await login()
    const send = button(page, '确认并开始翻译')
    await expect(send).toBeDisabled()
    await d(page).getByText('核对原文摘要', { exact: true }).click()
    await expect(d(page).locator('.order-paper details p')).toBeVisible()
    await d(page).getByText('核对原文摘要', { exact: true }).click()
    expect(posts).toBe(0)
    const consent = d(page).getByLabel(/我有权处理/)
    await consent.check()
    await d(page).locator('summary').filter({ hasText: '调用上限' }).click()
    const requests = d(page).getByLabel('请求次数', { exact: true })
    const reducedLimit = Number(await requests.inputValue()) - 1
    expect(reducedLimit).toBeGreaterThan(0)
    await requests.fill(String(reducedLimit))
    await expect(consent).not.toBeChecked()
    await expect(send).toBeDisabled()
    await consent.check()
    let forwarded = 0
    // Deliver one real request, then lose its reply. Reconciliation must be GET-only.
    await page.route(origin + '/v1/translations', async (route) => {
      if (route.request().method() !== 'POST') return route.continue()
      forwarded++
      const received = await route.fetch()
      expect(received.status()).toBe(202)
      expect((await received.json()).limits.requests).toBe(reducedLimit)
      await route.abort('failed')
    })
    // Lose the first receipt read as well. The pending operation must
    // survive reload and reconnect without another translation POST.
    let checks = 0
    await page.route(origin + '/v1/operations/**', async (route) => {
      if (route.request().method() !== 'GET') return route.continue()
      checks++
      if (checks === 1) return route.abort('failed')
      return route.continue()
    })
    await send.click()
    await expect(button(page, '核对回执')).toBeInViewport({ timeout: 30000 })
    await expect(d(page).locator('.recovery')).toBeFocused()
    await button(page, '核对回执').click()
    await expect(d(page).getByRole('alert')).toHaveCount(1)
    await expect(d(page).getByRole('alert')).toContainText('连接中断')
    await expect(send).toBeDisabled()
    await page.reload()
    await page.locator('.paper-actions').getByRole('button', { name: '翻译', exact: true }).click()
    await login()
    await expect(button(page, '核对回执')).toBeVisible()
    await button(page, '核对回执').click()
    await expect(d(page).locator('.translated')).toContainText(/[\u4e00-\u9fff]/, { timeout: 30000 })
    expect(forwarded).toBe(1)
    expect(checks).toBe(2)
    expect(posts).toBe(1)
    await button(page, '对照阅读').click()
    await expect(page.locator('.translation-block')).toContainText('reference')
    const source = page.locator('.original-block p.abstract')
    const machine = page.locator('.translation-block p.abstract')
    await expect(source).toBeVisible()
    await expect(machine).toBeVisible()
    expect((await source.boundingBox())!.x + (await source.boundingBox())!.width).toBeLessThan(
      (await machine.boundingBox())!.x,
    )
    await page.setViewportSize({ width: 390, height: 844 })
    await expect(source).toBeHidden()
    await expect(machine).toBeVisible()
    const views = page.getByRole('group', { name: '阅读内容' })
    await views.getByRole('button', { name: '原文' }).click()
    await expect(source).toBeVisible()
    await expect(machine).toBeHidden()
    await views.getByRole('button', { name: '机器译文' }).click()
    await expect(machine).toBeVisible()
    await page.emulateMedia({ media: 'print' })
    await expect(machine).toBeHidden()
    await expect(page.locator('.translation-title')).toBeHidden()
    await expect(source).toBeVisible()
    await page.emulateMedia({ media: 'screen' })
    await expect(machine).toBeVisible()
    const quote = await machine.evaluate((el) => {
      const range = document.createRange()
      range.selectNodeContents(el)
      const s = window.getSelection()!
      s.removeAllRanges()
      s.addRange(range)
      return s.toString().trim()
    })
    await page.getByRole('button', { name: '摘录机译到笔记' }).click()
    await expect(page.locator('#paper-notes')).toHaveValue('【机器译文】“' + quote + '”\n')
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.reload()
    await expect(views.getByRole('button', { name: '原文' })).toHaveAttribute('aria-pressed', 'true')
    await expect(machine).toBeHidden()
    // Loading a shared translation must not squeeze the paper into the
    // width of a phone when notes are already beside it on desktop.
    await page.goto('/#/search?s=' + pin.snapshot + '&q=' + paperId + '&paper=' + paperId)
    await expect(page.locator('.reader-page .notes-area')).toHaveCSS('position', 'sticky')
    await expect(source).toBeVisible()
    expect((await source.boundingBox())!.width).toBeGreaterThan(600)
    await views.getByRole('button', { name: '中英对照' }).press('Enter')
    await expect(page.locator('.translation-block')).toContainText('reference')
    expect(posts).toBe(1)
    // Compare a saved translation while disconnected, without a service
    // lookup. Reading it must preserve the comparison on return.
    await page.locator('.paper-actions').getByRole('button', { name: '比较', exact: true }).click()
    await page.locator('.comparison-link').click()
    // One column uses the compact inspector, even on a large display.
    await d(page).getByRole('combobox', { name: '比较内容' }).selectOption({ label: '机器译文' })
    const compared = d(page).locator('.comparison-value[lang="zh-CN"]')
    await expect(compared).toHaveText(quote)
    await page.setViewportSize({ width: 390, height: 844 })
    await expect(compared).toHaveText(quote)
    await d(page).locator('.compare-title').click()
    await expect(machine).toHaveText(quote)
    await page.locator('.stepper .return').click()
    await expect(compared).toHaveText(quote)
    await page.keyboard.press('Escape')
    await page.setViewportSize({ width: 1440, height: 900 })
    await expect(source).toBeVisible()
    await views.getByRole('button', { name: '原文' }).click()
    await page.locator('.paper-actions').getByRole('button', { name: '翻译', exact: true }).click()
    await login()
    await expect(d(page).getByText('核对原文摘要', { exact: true })).toBeVisible()
    await button(page, '任务记录').click()
    const job = d(page).locator('.job')
    await expect(button(page, '当前论文')).toHaveAttribute('aria-pressed', 'true')
    await expect(job.locator('strong')).toHaveText('题名与摘要')
    await button(page, '全部任务').click()
    await expect(job.locator('strong')).toContainText('Bayesian')
    await job.click()
    await button(page, '任务记录').click()
    await expect(job).toBeFocused()
    await expect(button(page, '全部任务')).toHaveAttribute('aria-pressed', 'true')
    expect(lists).toBe(2)
    await job.press('Enter')
    await button(page, '删除服务任务').click()
    await button(page, '确认删除').click()
    await expect(button(page, '刷新记录')).toBeVisible()
    await expect(job).toHaveCount(0)
    // The saved text is independent of the service and its artifacts.
    await page.goto(new URL('/#/library', baseURL!).href)
    await page.reload()
    await page.getByRole('button', { name: '本机译文', exact: true }).click()
    const archived = page.locator('.saved-translation')
    await expect(archived).toHaveCount(1)
    const term = quote.slice(0, 6)
    await page.getByRole('searchbox', { name: '在本机译文中查找' }).fill(term)
    await archived.locator('.stored-title').click()
    await expect(archived.locator('.stored-text')).toHaveText(quote)
    expect(page.url()).not.toContain(encodeURIComponent(term))
    await archived.getByRole('button', { name: '原译对照' }).click()
    await expect(machine).toHaveText(quote)
    await expect(machine.locator('mark').first()).toBeVisible()
    expect(lists).toBe(2)
    expect(external).toEqual([])
  })
})
test('a background job returns to its source after an interrupted progress check', async ({
  page,
  baseURL,
}) => {
  test.setTimeout(120000)
  await integration(page, baseURL!, async (origin, login) => {
    await openSummary(page)
    await login()
    const order = () =>
      page.locator('[data-open]').evaluateAll((nodes) => nodes.map((n) => n.getAttribute('data-open')))
    const original = await order()
    const url = page.url()
    expect(original).toContain(paperId)
    expect(original.length).toBeGreaterThan(1)
    const submissions: string[] = []
    let lost = false
    page.on('request', (request) => {
      if (request.url().startsWith(origin + '/v1/') && request.method() === 'POST')
        submissions.push(request.url())
    })
    await page.route(origin + '/v1/translations/*', (route) => {
      if (route.request().method() === 'GET' && !lost) {
        lost = true
        return route.abort('failed')
      }
      return route.continue()
    })
    await d(page)
      .getByLabel(/我有权处理/)
      .check()
    await button(page, '确认并开始翻译').click()
    await expect(d(page).getByRole('progressbar')).toBeVisible()
    await page.keyboard.press('Escape')
    await page.getByRole('link', { name: '会议浏览' }).click()
    await expect(page.locator('.matrix')).toBeVisible()
    const check = page.getByRole('button', { name: '核对进度', exact: true })
    await expect(check).toBeVisible({ timeout: 16000 })
    await check.click()
    await expect(d(page).getByRole('alert')).toContainText('连接中断')
    await expect(d(page).getByRole('progressbar')).toHaveCount(0)
    await button(page, '重新获取进度').click()
    await expect(button(page, '对照阅读')).toBeVisible({ timeout: 30000 })
    await expect(d(page).locator('.job-heading')).toContainText('Bayesian')
    await button(page, '对照阅读').click()
    await expect(page.locator('#reader-title')).toContainText('Bayesian')
    await expect(page.locator('.translation-block')).toContainText('reference')
    await expect(page).toHaveURL(url)
    expect(await order()).toEqual(original)

    // Open the completed job from its neighbour. The original source must
    // be checked before a repeat, and viewing it must preserve this list.
    const neighbour = original.find((id) => id !== paperId)!
    await page.locator('[data-open="' + neighbour + '"]').click()
    await expect(page.locator('.reader[aria-busy="false"] #reader-title')).toHaveText(
      await page.locator('[data-open="' + neighbour + '"]').innerText(),
    )
    await tools(page)
    await button(page, '任务记录').click()
    await d(page).locator('.job').click()
    await button(page, '按原设置重译').click()
    await expect(d(page).locator('.service-title')).toContainText('Bayesian')
    await expect(d(page).getByLabel(/我有权处理/)).not.toBeChecked()
    await expect(button(page, '确认并开始翻译')).toBeDisabled()
    await button(page, '任务记录').click()
    await d(page).locator('.job').click()
    await button(page, '对照阅读').click()
    await expect(page.locator('.translation-block')).toContainText('reference')
    await expect(page).toHaveURL(url)
    expect(await order()).toEqual(original)
    await expect(page.locator('[data-open="' + paperId + '"]')).toBeInViewport()
    expect(submissions).toEqual([origin + '/v1/translations'])
  })
})

test('closing during local PDF validation stops the pending upload', async ({ page, baseURL }) => {
  test.skip(!assets || !bwrap, 'Local PDF engine required')
  await integration(
    page,
    baseURL!,
    async (origin, login) => {
      await page.goto('/')
      await tools(page)
      await login()
      const sent: string[] = []
      page.on('request', (r) => {
        if (r.method() === 'POST' && r.url().startsWith(origin + '/v1/'))
          sent.push(new URL(r.url()).pathname)
      })
      await page.evaluate(() => {
        const read = File.prototype.arrayBuffer
        File.prototype.arrayBuffer = async function () {
          document.body.dataset.checking = 'true'
          await new Promise<void>((done) =>
            window.addEventListener('continue-file-check', () => done(), { once: true }),
          )
          const buffer = await read.call(this)
          document.body.dataset.checked = 'true'
          return buffer
        }
      })
      await d(page)
        .getByLabel('选择 PDF')
        .setInputFiles({
          name: 'file.pdf',
          mimeType: 'application/pdf',
          buffer: Buffer.from('%PDF-1.7\n'),
        })
      await d(page)
        .getByLabel(/我有权将整个文件/)
        .check()
      await button(page, '确认上传').click()
      await expect(page.locator('body')).toHaveAttribute('data-checking', 'true')
      await page.keyboard.press('Escape')
      await expect(d(page)).toHaveCount(0)
      await page.evaluate(() => window.dispatchEvent(new Event('continue-file-check')))
      await expect(page.locator('body')).toHaveAttribute('data-checked', 'true')
      await tools(page)
      await button(page, '任务记录').click()
      await expect(d(page).getByText('暂无翻译任务')).toBeVisible()
      expect(sent).toEqual([])
    },
    true,
  )
})
test('real local PDF preview, separate upload, two output types and deletion', async ({
  page,
  baseURL,
}) => {
  test.skip(!assets || !bwrap, 'Local PDF engine required')
  test.setTimeout(300000)
  // The local provider has fixed responses for its own specimen.
  const pdf = test.info().outputPath('sample.pdf')
  execFileSync(
    join(service!, '.venv', 'bin', 'python'),
    ['-m', 'scripts.local_session', '--sample-pdf', pdf],
    { cwd: service! },
  )
  await integration(
    page,
    baseURL!,
    async (origin, login) => {
      const got: string[] = []
      page.on('request', (r) => {
        if (r.url().startsWith(origin + '/v1/') && r.method() === 'POST')
          got.push(new URL(r.url()).pathname)
      })
      await openSummary(page)
      await login()
      await d(page)
        .getByLabel(/我有权处理/)
        .check()
      await button(page, '确认并开始翻译').click()
      await button(page, '对照阅读').click({ timeout: 30000 })
      await expect(page.locator('.translation-block p.abstract')).toBeVisible()
      await page.locator('.paper-actions').getByRole('button', { name: '翻译 PDF', exact: true }).click()
      await expect(button(page, 'PDF')).toHaveAttribute('aria-pressed', 'true')
      const filename = 'Conférence 研究-案例.pdf'
      await d(page)
        .getByLabel('选择 PDF')
        .setInputFiles({ name: filename, mimeType: 'application/pdf', buffer: readFileSync(pdf) })
      await expect(d(page).locator('.file-picked')).toContainText(filename)
      await expect(button(page, '确认上传')).toBeDisabled()
      await d(page)
        .getByLabel(/我有权将整个文件/)
        .check()
      expect(got).toEqual(['/v1/translations'])
      await button(page, '确认上传').click()
      await expect(button(page, '确认并开始翻译')).toBeDisabled({ timeout: 100000 })
      // Drop the first status read, then let the real service reply.
      // Finishing outside the dialog must not require another submission.
      let readsOfStatus = 0
      await page.route(origin + '/v1/translations/*', (route) => {
        if (route.request().method() === 'GET' && ++readsOfStatus === 1) return route.abort('failed')
        return route.continue()
      })
      expect(got).toEqual(['/v1/translations', '/v1/uploads'])
      await d(page).locator('.budget summary').click()
      const requests = d(page).getByLabel('请求次数', { exact: true })
      const serviceMax = await requests.getAttribute('max')
      expect(Number(serviceMax)).toBeGreaterThan(20)
      await expect(requests).toHaveValue(serviceMax!)
      await requests.fill('12')
      await d(page).getByLabel('全部页面', { exact: true }).check()
      await d(page).getByLabel('双语 PDF', { exact: true }).uncheck()
      await expect(d(page).getByRole('alert')).toHaveText('至少选择一种输出文件。')
      await d(page).getByLabel('双语 PDF', { exact: true }).check()
      await expect(d(page).getByRole('alert')).toHaveCount(0)
      await expect(requests).toHaveValue('12')
      await button(page, '恢复服务的请求、Token 和时间上限').click()
      await expect(requests).toHaveValue(serviceMax!)
      await d(page).getByLabel('指定页码', { exact: true }).check()
      await d(page).getByLabel('译文 PDF', { exact: true }).check()
      await expect(d(page).locator('.job-confirm strong')).toContainText('第 1 页')
      await expect(d(page).locator('.job-confirm strong')).toContainText('双语与译文 PDF')
      await d(page)
        .getByLabel(/我有权处理/)
        .check()
      await button(page, '确认并开始翻译').click()
      await expect(d(page).getByRole('progressbar')).toBeVisible()
      await page.keyboard.press('Escape')
      const job = page.locator('.job-link')
      await expect(job).toHaveAccessibleName('核对进度', { timeout: 30000 })
      await expect(job).toHaveAccessibleName(/^(翻译完成|译文待核对|衔接待核对|仅保留原文)$/, {
        timeout: 180000,
      })
      expect(readsOfStatus).toBeGreaterThan(1)
      await expect(job).toHaveText((await job.getAttribute('aria-label'))!)
      const announcement = page.locator('.header-actions [role=status]')
      await expect(announcement).toHaveText((await job.innerText()).trim())
      await job.click()
      await expect(button(page, '下载双语 PDF')).toBeVisible()
      await expect(announcement).toBeEmpty()
      await expect(d(page).locator('.job-heading')).toHaveText(filename)
      // A reader hint is navigation, never evidence that a PDF is the catalog copy.
      await expect(d(page).locator('.job-context')).toContainText('Bayesian')
      await d(page).locator('.job-context').click()
      await expect(page.locator('#reader-title')).toContainText('Bayesian')
      const lastPdf = page.locator('.paper-actions').getByRole('button', { name: '翻译任务' })
      await expect(lastPdf).toBeVisible()
      const checks = readsOfStatus
      await lastPdf.click()
      await expect(d(page).locator('.job-heading')).toHaveText(filename)
      await expect(button(page, '下载双语 PDF')).toBeVisible()
      expect(readsOfStatus).toBe(checks + 1)
      await page.keyboard.press('Escape')
      await tools(page)
      await button(page, '任务记录').click()
      await expect(d(page).locator('.job')).toHaveCount(2)
      const pdfJob = d(page).locator('.job').filter({ hasText: filename })
      await expect(pdfJob.locator('strong')).toHaveText(filename)
      await expect(d(page).locator('.job-related')).toContainText('Bayesian')
      await page.setViewportSize({ width: 350, height: 740 })
      await expect(button(page, '刷新记录').locator('svg')).toBeVisible()
      await pdfJob.click()
      await expect(d(page).locator('.job-heading')).toBeFocused()
      await expect(d(page).locator('.job-range')).toHaveText('第 1 页')
      await expect(d(page).locator('.job-document a')).toHaveCount(0)
      expect(got).toEqual(['/v1/translations', '/v1/uploads', '/v1/translations'])
      const reads: string[] = []
      const downloads: string[] = []
      page.on('download', (file) => downloads.push(file.suggestedFilename()))
      const path = origin + '/v1/translations/*/artifacts/*'
      await page.route(path, async (route) => {
        if (route.request().method() !== 'GET') return route.continue()
        reads.push(route.request().url().split('/').at(-1)!)
        if (reads.length > 1) return route.continue()
        const response = await route.fetch()
        await route.fulfill({ response, body: Buffer.from('%PDF-truncated') })
      })
      await button(page, '下载双语 PDF').click()
      await expect(d(page).getByRole('alert')).toContainText('未通过完整性校验')
      await expect(d(page).locator('.job-document a')).toHaveCount(0)
      expect(downloads).toEqual([])
      if (await page.evaluate(() => navigator.pdfViewerEnabled)) {
        // A blocked new tab leaves a verified link in the dialog. No
        // implicit downloads or duplicate transfers when saving it later.
        await page.evaluate(() => {
          window.open = () => null
        })
        await button(page, '打开双语 PDF').click()
        await expect(d(page).getByRole('link', { name: '打开双语 PDF' })).toHaveAttribute(
          'href',
          /^blob:/,
        )
        await expect(d(page).getByRole('alert')).toContainText('新标签页被阻止')
        expect(downloads).toEqual([])
      }
      for (const title of ['双语 PDF', '译文 PDF']) {
        const [file] = await Promise.all([
          page.waitForEvent('download'),
          button(page, '下载' + title).click(),
        ])
        expect(file.suggestedFilename()).toBe(
          'Conférence_研究-案例-1-1-' + (title === '双语 PDF' ? 'bilingual' : 'monolingual') + '.pdf',
        )
        expect(
          readFileSync(await file.path())
            .subarray(0, 5)
            .toString(),
        ).toBe('%PDF-')
        const receipt = d(page).locator('.job-document.verified')
        await expect(receipt).toContainText('已校验')
        if (await page.evaluate(() => navigator.pdfViewerEnabled)) {
          const open = receipt.getByRole('link')
          await expect(open).toHaveAccessibleName('打开' + title)
          await expect(open).toHaveAttribute('href', /^blob:/)
          await expect(open).toHaveAttribute('rel', 'noopener noreferrer')
        }
      }
      await Promise.all([page.waitForEvent('download'), button(page, '下载译文 PDF').click()])
      expect(downloads).toHaveLength(3)
      expect(reads).toEqual(['bilingual', 'bilingual', 'monolingual'])
      const storage = await page.context().storageState({ indexedDB: true })
      expect(JSON.stringify(storage)).not.toContain(filename)
      await button(page, '删除服务任务').click()
      await button(page, '确认删除').click()
      await button(page, '新建翻译').click()
      await expect(button(page, '确认并开始翻译')).toHaveCount(0)
      await expect(button(page, '已核对，使用此文件')).toBeVisible()
      await page.keyboard.press('Escape')
      await page.evaluate(
        (hash) => (location.hash = hash),
        '#/search?s=' + pin.snapshot + '&q=' + paperId + '&paper=' + paperId,
      )
      await page.locator('.paper-actions').getByRole('button', { name: '翻译 PDF', exact: true }).click()
      await expect(button(page, 'PDF')).toHaveAttribute('aria-pressed', 'true')
      await expect(button(page, '确认并开始翻译')).toHaveCount(0)
      await expect(button(page, '已核对，使用此文件')).toBeVisible()
      expect(got).toEqual(['/v1/translations', '/v1/uploads', '/v1/translations'])
      await button(page, '移除上传文件').click()
      await button(page, '从服务删除原件').click()
      await expect(d(page).getByLabel('选择 PDF')).toBeVisible()
    },
    true,
  )
})

test('only dispatch with a receipt and keep the acknowledged result through local write failures', async ({
  page,
  baseURL,
}) => {
  await integration(page, baseURL!, async (origin, login) => {
    let posts = 0,
      downloads = 0
    page.on('request', (request) => {
      if (request.method() === 'POST' && request.url() === origin + '/v1/translations') posts++
      if (request.url().endsWith('/artifacts/text')) downloads++
    })
    await openSummary(page)
    await login()
    await page.evaluate(() => {
      const put = IDBObjectStore.prototype.put
      const remove = IDBObjectStore.prototype.delete
      const failures = new Set(['operations', 'translations'])
      IDBObjectStore.prototype.put = function (value, key) {
        const req = put.call(this, value, key)
        if (failures.delete(this.name)) this.transaction.abort()
        return req
      }
      IDBObjectStore.prototype.delete = function (key) {
        const req = remove.call(this, key)
        if (this.name === 'operations') {
          IDBObjectStore.prototype.delete = remove
          this.transaction.abort()
        }
        return req
      }
    })
    const confirm = d(page).getByLabel(/我有权处理/)
    await confirm.check()
    await button(page, '确认并开始翻译').click()
    await expect(d(page)).toContainText('未发送请求')
    expect(posts).toBe(0)
    await confirm.check()
    await button(page, '确认并开始翻译').click()
    await expect(d(page)).toContainText('本机回执未同步')
    await expect(d(page)).toContainText('本机保存失败')
    await expect(button(page, '下载译文')).toBeVisible()
    await expect(button(page, '对照阅读')).toHaveCount(0)
    await button(page, '重新保存译文').click()
    await expect(button(page, '对照阅读')).toBeVisible()
    await button(page, '重试同步').click()
    await expect(d(page)).not.toContainText('本机回执未同步')
    await expect(button(page, '核对回执')).toHaveCount(0)
    expect(posts).toBe(1)
    expect(downloads).toBe(1)
  })
})
