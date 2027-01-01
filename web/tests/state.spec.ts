import { test, expect } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { readFileSync } from 'node:fs'
const pin = JSON.parse(readFileSync('dist/catalog.json', 'utf8'))
import { full, expectedPage } from './production.ts'
const sample = JSON.parse(readFileSync('../.checks/example.json', 'utf8')).snapshot === pin.snapshot
const firstId = sample ? 'iclr-2025-a' : 'acl-2025-long.873'
const rows = (page: Page) => page.locator('[data-open]')
const control = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const lookup = async (page: Page, s: string) => {
  await page.locator('#query').fill(s)
  await page.locator('#query').press('Enter')
}
const article = async (page: Page) => {
  await page.goto('/#/search?s=' + pin.snapshot + '&q=' + firstId + '&paper=' + firstId)
  await expect(page.locator('.reader[aria-busy="false"] #reader-title')).toBeVisible()
}
async function hold(context: BrowserContext, pattern: string, once = true) {
  let unblock!: () => void, notify!: () => void
  const wait = new Promise<void>((resolve) => {
    unblock = resolve
  })
  const started = new Promise<void>((resolve) => {
    notify = resolve
  })
  await context.route(
    pattern,
    async (r) => {
      notify()
      await wait
      await r.continue().catch(() => {})
    },
    once ? { times: 1 } : {},
  )
  return { started, unblock }
}

test.describe('recovery and local state', () => {
  test.beforeEach(async ({ page }) => {
    page.on('pageerror', (e) => {
      throw e
    })
  })
  test('a restored paper link never replaces new typing or allows a stale result click', async ({
    page,
    context,
  }) => {
    const initial = await hold(context, '**/search/facets.json.gz')
    await page.goto('/#/search?q=' + firstId + '&paper=' + firstId)
    await initial.started
    const box = page.locator('#query')
    try {
      await expect(box).toHaveValue(firstId)
      await box.fill('C#')
    } finally {
      initial.unblock()
    }
    await expect(page.locator('#reader-title')).toBeVisible()
    await expect(box).toHaveValue('C#')
    await expect(box).toBeFocused()
    const pending = await hold(context, '**/search/terms/*.bin')
    await box.press('Enter')
    await pending.started
    try {
      await expect(rows(page).first()).toHaveAttribute('data-open', firstId)
      await expect(page.locator('.papers')).toHaveJSProperty('inert', true)
    } finally {
      pending.unblock()
    }
    await expect(page.locator('.papers')).toHaveJSProperty('inert', false)
    await expect(rows(page).first()).not.toHaveAttribute('data-open', firstId)
    await rows(page).first().click()
    await expect(page.locator('#reader-title')).toBeVisible()
    expect(new URLSearchParams(page.url().split('?')[1]).get('q')).toBe('C#')
  })

  for (const action of ['submit', 'cancel', 'escape']) {
    test(action + ' while the browser is restoring another search scope', async ({ page, context }) => {
      const start = '/#/search?s=' + pin.snapshot + (sample ? '' : '&venue=acl') + '&sort=oldest'
      const venue = sample ? 'iclr' : 'aaai'
      await page.goto(start)
      const first = rows(page).first()
      await expect(first).toBeVisible()
      const committed = page.url(),
        id = await first.getAttribute('data-open')
      const top = (await first.boundingBox())!.y
      const pending = await hold(context, '**/search/terms/*.bin')
      await page.evaluate(
        (hash) => {
          location.hash = hash
        },
        '#/search?s=' + pin.snapshot + '&q=RAG&venue=' + venue,
      )
      await pending.started
      try {
        await expect(page.locator('#query')).toHaveValue('RAG')
        await expect(page.locator('.rail')).toHaveJSProperty('inert', true)
        expect((await first.boundingBox())!.y).toBeCloseTo(top, 0)
        if (action === 'submit') await lookup(page, 'retrieval')
        else if (action === 'cancel') await control(page, '取消').click()
        else {
          await page.locator('#query').fill('new draft')
          await page.locator('#query').press('Escape')
        }
      } finally {
        pending.unblock()
      }
      await expect(page.locator('.results-scroll')).toHaveAttribute('aria-busy', 'false')
      await expect(page.locator('.rail')).toHaveJSProperty('inert', false)
      if (action !== 'submit') {
        await expect(page).toHaveURL(committed)
        await expect(first).toHaveAttribute('data-open', id!)
        await expect(page.locator('#query')).toHaveValue(action === 'escape' ? 'new draft' : '')
        await expect(page.locator('#query')).toBeFocused()
        await expect(page.getByLabel('结果排序')).toHaveValue('oldest')
      } else {
        await expect(page).toHaveURL(/q=retrieval/)
        const params = new URLSearchParams(page.url().split('?')[1])
        expect(params.get('venue')).toBe(venue)
        expect(params.has('sort')).toBe(false)
        await expect(first).toHaveAttribute('data-open', new RegExp('^' + venue + '-'))
        await expect(page.getByLabel('结果排序')).toHaveValue('relevance')
      }
    })
  }

  test('a first request that stalls is superseded by a later query', async ({ page, context }) => {
    const pending = await hold(context, '**/search/terms/*.bin')
    await page.goto('/')
    await lookup(page, 'RAG')
    await pending.started
    await lookup(page, 'C#')
    await expect(page.locator('.search-page #query')).toHaveValue('C#')
    await expect(rows(page).first()).toBeVisible()
    pending.unblock()
    await expect(page).toHaveURL(/q=C%23/)
    await expect(page.locator('[role=alert]')).toHaveCount(0)
    if (full) {
      const cpp = expectedPage({ q: 'C#' })
      await expect(rows(page)).toHaveCount(cpp.ids.length)
      expect(await rows(page).evaluateAll((ns) => ns.map((n) => n.dataset.open))).toEqual(cpp.ids)
      await expect(page.locator('#view-title')).toHaveText(cpp.total + ' 篇论文')
      await expect(page.getByRole('navigation', { name: '结果翻页' })).toHaveCount(0)
      await expect(page.locator('.snippet mark').first()).toHaveText('C#')
    }
  })
  test('a delayed paper retains its byline without blocking navigation', async ({ page, context }) => {
    test.skip(!full, 'needs records outside the first viewport')
    await page.setViewportSize({ width: 390, height: 740 })
    await page.goto('/#/search?q=long-term+dialog+memory')
    const links = rows(page)
    const last = links.last()
    const title = await last.innerText()
    const previous = await links.nth(-2).innerText()
    const pending = await hold(context, '**/search/details/*.bin', false)
    try {
      await last.click()
      await pending.started
      const reader = page.locator('.reader')
      await expect(reader.locator('#reader-title')).toHaveText(title)
      await expect(reader.getByRole('status')).toContainText('论文详情')
      await expect(reader.locator('.author-list')).toBeVisible()
      await expect(reader.locator('.paper-actions, .abstract-block, #paper-notes')).toHaveCount(0)
      await control(page, '上一篇').click()
      await expect(reader.locator('#reader-title')).toHaveText(previous)
    } finally {
      pending.unblock()
    }
    await expect(page.locator('.reader .source-list')).toHaveCount(1)
    await expect(page.locator('#reader-title')).toHaveText(previous)
  })
  test('a stalled detail request recovers without leaving the selected paper', async ({
    page,
    context,
  }) => {
    let release!: () => void
    const held = new Promise<void>((resolve) => (release = resolve))
    let requests = 0
    await context.route('**/search/details/*.bin', async (r) => {
      requests++
      if (requests === 1) {
        await held
        await r.abort()
      } else await r.continue()
    })
    try {
      await article(page)
      await expect(page).toHaveURL(new RegExp('paper=' + firstId))
      expect(requests).toBe(2)
      await expect(page.getByRole('alert')).toHaveCount(0)
    } finally {
      release()
    }
  })
  for (const error of ['missing', 'corrupt']) {
    test(
      error + ' block leaves prior results and the previous URL intact',
      async ({ page, context }) => {
        await page.goto('/')
        await lookup(page, '')
        const first = rows(page).first()
        await expect(first).toBeVisible()
        const url = page.url(),
          id = await first.getAttribute('data-open')
        await context.route(
          '**/search/terms/*.bin',
          (r) => r.fulfill({ status: error === 'missing' ? 404 : 200, body: 'not catalog bytes' }),
          { times: 1 },
        )
        await lookup(page, 'RAG')
        await expect(page.getByRole('alert')).toContainText('仍显示上次结果')
        await expect(page.getByRole('alert')).toContainText(
          error === 'missing' ? '文件读取失败' : '快照不一致',
        )
        expect(page.url()).toBe(url)
        await expect(first).toHaveAttribute('data-open', id!)
        await control(page, '重试').click()
        await expect(page).toHaveURL(/q=RAG/)
        await expect(page.getByRole('alert')).toHaveCount(0)
      },
    )
  }
  test('unknown snapshot requires an explicit rerun', async ({ page }) => {
    await page.goto('/#/search?s=' + 'b'.repeat(64) + '&q=C%2B%2B')
    await expect(page.getByRole('alert')).toContainText('原始目录版本不可用')
    await expect(rows(page)).toHaveCount(0)
    await control(page, '在当前目录重新检索').click()
    await expect(rows(page).first()).toBeVisible()
    expect(page.url()).toContain(pin.snapshot)
  })
  test('an explicit rerun finds the linked paper in the new ranking', async ({ page }) => {
    const venue = firstId.split('-')[0]!
    const params = new URLSearchParams({ s: 'c'.repeat(64), venue, paper: firstId, page: '999' })
    await page.goto('/#/search?' + params)
    await expect(page.getByRole('alert')).toContainText('链接来自另一版目录')
    await expect(page.locator('#reader-title')).toHaveCount(0)
    await control(page, '在当前目录重新检索').click()
    await expect(page.locator('.reader[aria-busy="false"] #reader-title')).toBeVisible()
    const active = new URLSearchParams(new URL(page.url()).hash.split('?')[1])
    expect(active.get('s')).toBe(pin.snapshot)
    expect(active.get('paper')).toBe(firstId)
    expect(active.get('venue')).toBe(venue)
    expect(active.get('page')).not.toBe('999')
    await expect(page.locator('[data-open="' + firstId + '"]')).toHaveCount(1)
  })
  test('the selected row stays in sight when a long list becomes a reading pane', async ({ page }) => {
    test.skip(!full, 'Requires more than one result page')
    await page.setViewportSize({ width: 1366, height: 768 })
    await page.goto('/#/search?venue=aaai')
    const link = rows(page).nth(10)
    await link.click()
    const active = page.locator('.paper-row.active')
    await expect(page.locator('#reader-title')).toBeVisible()
    await expect(active).toBeInViewport({ ratio: 0.99 })
    await control(page, '专注阅读').click()
    await page.locator('.stepper').getByRole('button', { name: '下一篇' }).click()
    await expect(page.locator('#reader-title')).toBeVisible()
    await control(page, '专注阅读').click()
    await expect(rows(page).nth(11)).toHaveAttribute('aria-current', 'true')
    await expect(active).toBeInViewport({ ratio: 0.99 })
  })
  test('composition enter does not submit a query', async ({ page }) => {
    await page.goto('/')
    const input = page.locator('#query')
    await input.focus()
    await input.dispatchEvent('compositionstart', { data: 'wei' })
    await input.dispatchEvent('keydown', { key: 'Enter', isComposing: true })
    await expect(page.locator('.intro')).toBeVisible()
    await input.dispatchEvent('compositionend', { data: '魏' })
    await lookup(page, 'C++')
    await expect(rows(page).first()).toBeVisible()
  })
  test('editing a local note stays in focus when the paper arrives', async ({ page, context }) => {
    await page.setViewportSize({ width: 390, height: 740 })
    await article(page)
    const note = page.locator('#paper-notes')
    const saved = '在消融实验中核查误报率。'
    await note.fill(saved)
    await note.blur()
    await expect(page.locator('.notes-area small')).toHaveText('已保存在本机')

    const pending = await hold(context, '**/search/details/*.bin', false)
    try {
      await page.goto('/?resume#/library')
      await page.locator('.row-note').first().click()
      await expect(note).toBeFocused()
      await expect(note).toHaveValue(saved)
      await expect(page.locator('.reader .paper-actions')).toHaveCount(0)
      await note.press('End')
      await page.keyboard.insertText('补记')
    } finally {
      pending.unblock()
    }
    await expect(page.locator('.reader .paper-actions')).toBeVisible()
    await expect(note).toBeFocused()
    await expect(note).toBeInViewport()
    await expect(note).toHaveValue(saved + '补记')
    await note.blur()
    await expect(page.locator('.notes-area small')).toHaveText('已保存在本机')
    await page.locator('.stepper .return').click()
    await expect(page.locator('.row-note')).toHaveText(saved + '补记')
  })
  test('a note drafted in another tab cannot overwrite the committed version', async ({
    page,
    context,
  }) => {
    test.skip(!sample && !full, 'known note needed')
    const other = await context.newPage()
    await Promise.all([article(page), article(other)])
    await other.clock.install()
    await other.clock.pauseAt(new Date(Date.now() + 1000))
    await other.locator('#paper-notes').fill('B changes')
    await page.locator('#paper-notes').fill('A committed')
    await page.locator('#paper-notes').blur()
    await expect(page.locator('.notes-area small')).toHaveText('已保存在本机')
    await other.clock.runFor(600)
    await expect(other.locator('.conflict')).toContainText('A committed')
    await expect(other.locator('#paper-notes')).toHaveValue('B changes')
    await other.clock.resume()
    await control(other, '采用本机版本').click()
    await expect(other.locator('#paper-notes')).toHaveValue('A committed')
    await other.close()
  })
  test('an editor checks the saved note text when two devices chose the same version', async ({
    page,
  }) => {
    test.skip(!sample && !full, 'known note needed')
    await article(page)
    const note = page.locator('#paper-notes')
    await note.fill('original')
    await note.blur()
    await expect(page.locator('.notes-area small')).toHaveText('已保存在本机')
    // The other device also edited version zero. Deliver its committed
    // version one before this tab receives the corresponding notification.
    await page.evaluate(
      (id) =>
        new Promise<void>((resolve, reject) => {
          const req = indexedDB.open('conference-papers')
          req.onerror = () => reject(req.error)
          req.onsuccess = () => {
            const db = req.result
            const tx = db.transaction('papers', 'readwrite')
            const papers = tx.objectStore('papers')
            const read = papers.get(id)
            read.onsuccess = () => papers.put({ ...read.result, note: 'remote' }, id)
            tx.oncomplete = () => resolve()
            tx.onabort = () => reject(tx.error)
            db.close()
          }
        }),
      firstId,
    )
    await note.fill('edited original')
    await note.blur()
    await expect(page.locator('.conflict')).toContainText('remote')
    await expect(note).toHaveValue('edited original')
    await control(page, '采用本机版本').click()
    await expect(note).toHaveValue('remote')
  })
  test('year, conference, cross-page reading, changed query and browser navigation', async ({
    page,
  }) => {
    test.skip(!full, 'requires many papers')
    await page.goto('/')
    await control(page, '2025').click()
    await page.getByRole('button', { name: /^ACL 2025/ }).click()
    await expect(page.locator('#view-title')).toContainText('1,699')
    await lookup(page, 'retrieval augmented generation')
    await expect(page.locator('#view-title')).toContainText('100')
    // Scrolling straight to the final title must not move it out from under
    // the pointer as the visible abstracts replace their placeholders.
    await page.evaluate(() => document.fonts.ready)
    const last = rows(page).last()
    const top = await last.evaluate((link) => {
      const list = link.closest('.results-scroll')!
      list.scrollTop = list.scrollHeight
      return link.getBoundingClientRect().top
    })
    await expect(page.locator('.paper-row').last().locator('.snippet')).toBeVisible()
    const loaded = await last.evaluate((link) => link.getBoundingClientRect().top)
    expect(Math.abs(loaded - top)).toBeLessThan(2)
    await last.click()
    const prior = await last.getAttribute('data-open')
    await expect(page.locator('#reader-title')).toBeVisible()
    await page.locator('.stepper').getByRole('button', { name: '下一篇' }).click()
    await expect(page).toHaveURL(/page=2/)
    await expect(page.locator('#reader-title')).toBeVisible()
    const next = await rows(page).first().getAttribute('data-open')
    await expect(rows(page).first()).toHaveAttribute('aria-current', 'true')
    await page.goBack()
    await expect(rows(page).last()).toHaveAttribute('aria-current', 'true')
    expect(page.url()).toContain(prior)
    await page.goForward()
    await expect(rows(page).first()).toHaveAttribute('aria-current', 'true')
    expect(page.url()).toContain(next)
    await page.locator('.reader-top').getByRole('button', { name: '返回列表', exact: true }).click()
    await expect(rows(page).first()).toBeFocused()
    await expect(rows(page).first()).toHaveAttribute('data-open', next!)
    await expect(page).toHaveURL(/page=2/)
    await rows(page).first().click()
    await lookup(page, 'zzznoresultsforacontrolledquery')
    await expect(page.locator('.outside')).toBeVisible()
    await expect(page.locator('.stepper button')).toHaveCount(1)
    await expect(page.locator('#reader-title')).toBeVisible()
  })
  test('closing after following a direct paper link returns to the last row', async ({ page }) => {
    await page.goto('/#/search?s=' + pin.snapshot + '&q=retrieval+augmented+generation')
    const id = await rows(page).first().getAttribute('data-open')
    await page.goto('/#/search?s=' + pin.snapshot + '&q=retrieval+augmented+generation&paper=' + id)
    await page.reload()
    await expect(page.locator('#reader-title')).toBeVisible()
    await page.locator('.stepper button').last().click()
    await expect(page.locator('.paper-row.active')).toHaveCount(1)
    const next = await page.locator('.paper-row.active [data-open]').getAttribute('data-open')
    expect(next).not.toBe(id)
    await control(page, '论文操作').click()
    await expect(control(page, '复制论文链接')).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.locator('#reader-title')).toBeVisible()
    await page.locator('.reader-top').getByRole('button', { name: '返回列表', exact: true }).click()
    await expect(page.locator('.reader')).toHaveCount(0)
    await expect(page).not.toHaveURL(/paper=/)
    await expect(page.locator('[data-open="' + next + '"]')).toBeFocused()
  })
  test('restores the reading position and hides previews from history', async ({ page }) => {
    test.skip(!full, 'requires an abstract longer than the viewport')
    await page.setViewportSize({ width: 1240, height: 640 })
    await page.goto('/#/search?q=' + firstId)
    await expect(rows(page).first()).toHaveAttribute('data-open', firstId)
    // Hold a transaction open until the first real scroll event. An immediate
    // scroll used to disappear whenever the previous position arrived late.
    await page.evaluate(async (id) => {
      const db = await new Promise<IDBDatabase>((resolve, reject) => {
        const r = indexedDB.open('conference-papers')
        r.onsuccess = () => resolve(r.result)
        r.onerror = () => reject(r.error)
      })
      const tx = db.transaction('papers', 'readwrite')
      tx.oncomplete = () => db.close()
      let held = true
      window.addEventListener(
        'release-position',
        () => {
          held = false
        },
        { once: true },
      )
      const deadline = performance.now() + 15000
      function hold() {
        if (held && performance.now() < deadline) tx.objectStore('papers').get(id).onsuccess = hold
      }
      hold()
    }, firstId)
    const pane = page.locator('.reader-body')
    try {
      await rows(page).first().click()
      await page.locator('.abstract').waitFor()
      await pane.evaluate(
        (el) =>
          new Promise<void>((resolve) => {
            el.addEventListener('scroll', () => resolve(), { once: true })
            el.scrollTop = 450
          }),
      )
    } finally {
      await page.evaluate(() => window.dispatchEvent(new Event('release-position')))
    }
    await expect
      .poll(() =>
        page.evaluate(async (id) => {
          const db = await new Promise<IDBDatabase>((resolve) => {
            const r = indexedDB.open('conference-papers')
            r.onsuccess = () => resolve(r.result)
          })
          return new Promise<boolean>((resolve) => {
            const r = db.transaction('papers').objectStore('papers').get(id)
            r.onsuccess = () => {
              resolve(!!r.result?.position)
              db.close()
            }
          })
        }, firstId),
      )
      .toBe(true)
    await page.reload()
    await expect(page.locator('#reader-title')).toBeVisible()
    await expect.poll(() => pane.evaluate((el) => el.scrollTop)).toBeGreaterThan(310)
  })
})

test('finishing a search keeps later edits separate from the submitted query', async ({
  page,
  context,
}) => {
  for (const initial of full ? [true, false] : [true]) {
    await page.goto('/')
    if (!initial) {
      await lookup(page, 'memory')
      await expect(page).toHaveURL(/q=memory/)
    }
    let release!: () => void
    const held = new Promise<void>((resolve) => {
      release = resolve
    })
    const pattern = '**/search/terms/*.bin'
    await context.route(
      pattern,
      async (route) => {
        await held
        await route.continue().catch(() => {})
      },
      { times: 1 },
    )
    const waiting = page.waitForRequest(pattern)
    const box = page.locator('#query')
    await lookup(page, 'RAG')
    await waiting
    const edit = initial ? 'RAG evaluation' : ''
    try {
      await box.fill(edit)
      if (initial) await box.press('ArrowLeft')
    } finally {
      release()
    }
    await expect(page).toHaveURL(/q=RAG/)
    await expect(box).toHaveValue(edit)
    await expect(box).toBeFocused()
    await expect(page.locator('.showing-query')).toContainText('RAG')
    if (initial)
      expect(await box.evaluate((e) => (e as HTMLInputElement).selectionStart)).toBe(edit.length - 1)
    await lookup(page, 'C#')
    await expect(page).toHaveURL(/q=C%23/)
    await expect(page.locator('.showing-query')).toHaveCount(0)
  }
})

test('bulk export retries an interrupted block once and never downloads partial data', async ({
  page,
  context,
}) => {
  test.skip(!full, 'Requires a result set spread over many detail blocks')
  await page.goto('/#/search?edition=acl%2F2024&edition=icml%2F2025&q=memory')
  await expect(rows(page).first()).toBeVisible()
  const title = await page.locator('#view-title').innerText()
  const total = Number(title.replace(/\D/g, ''))
  expect(total).toBeGreaterThan(20)
  await control(page, '导出结果').click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('导出范围').selectOption('all')
  await dialog.getByLabel('文件格式').selectOption('jsonl')
  const submit = dialog.locator('.dialog-foot .primary')
  const downloads: string[] = []
  page.on('download', (file) => downloads.push(file.suggestedFilename()))
  let path = '',
    attempts = 0
  await context.route('**/search/details/*.bin', async (route) => {
    // Different byte ranges share the same immutable pack URL.
    const url = route.request().url() + '#' + (await route.request().headerValue('range'))
    if (!path) path = url
    if (url === path && ++attempts <= 3) await route.abort('connectionreset')
    else await route.continue()
  })
  await submit.click()
  await expect(dialog.getByRole('alert')).toContainText('未生成文件')
  expect(attempts).toBe(2)
  expect(downloads).toEqual([])
  await expect(page.locator('#view-title')).toHaveText(title)
  const [file] = await Promise.all([page.waitForEvent('download'), submit.click()])
  expect(attempts).toBe(4)
  const ids = readFileSync(await file.path(), 'utf8')
    .trim()
    .split('\n')
    .map((line) => JSON.parse(line).id)
  expect(ids.length).toBe(total)
  expect(new Set(ids).size).toBe(total)
  expect(downloads).toHaveLength(1)
})
