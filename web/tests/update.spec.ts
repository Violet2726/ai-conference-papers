import { test, expect, type Page } from '@playwright/test'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { existsSync, readFileSync } from 'node:fs'
import { createInterface } from 'node:readline'
import { full } from './production.ts'

test.use({ trace: 'off' })

const scenario = full
  ? 'repair and upgrade a real conference to the full catalog without discarding an open tab or notes'
  : 'edit and export a local note offline while its paper is missing, then restore the catalog'
test(scenario, async ({ page, context }) => {
  test.skip(
    process.env.ACP_OFFLINE_ALL !== '1' && !existsSync('.playwright/previous/offline.json'),
    'requires a second verified release',
  )
  test.setTimeout(480000)
  const server = spawn(
    process.platform === 'win32' ? 'python' : 'python3',
    ['-B', 'tools/test_update.py'],
    { stdio: ['pipe', 'pipe', 'inherit'] },
  )
  const events = createInterface({ input: server.stdout })[Symbol.asyncIterator]()
  const next = async () => {
    const line = await events.next()
    if (line.done) throw Error('Release site stopped')
    return line.value
  }
  const publish = async (action: string) => {
    server.stdin.write(action + '\n')
    expect(await next()).toBe(action)
  }
  const btn = (name: string) => page.getByRole('button', { name, exact: true })
  const open = async () => {
    await btn('设置').click()
    await page.getByRole('tab', { name: '离线与服务' }).click()
  }
  const active = () =>
    page.evaluate(async () => {
      const worker = (await navigator.serviceWorker.getRegistration())?.active
      return worker && new URL(worker.scriptURL).searchParams.get('release')
    })
  const copies = () =>
    page.evaluate(async () => (await caches.keys()).filter((k) => k.startsWith('papers@')).length)
  const search = async (tab: Page, term: string) => {
    const box = tab.locator('#query')
    await box.fill(term)
    await box.press('Enter')
    await expect.poll(() => new URLSearchParams(tab.url().split('?')[1]).get('q')).toBe(term)
    const first = tab.locator('[data-open]').first()
    await expect(first).toBeVisible()
    return first
  }
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  try {
    const {
      url,
      older,
      snapshot,
      current,
      changed,
    }: { url: string; older: string; snapshot: string; current: string; changed: string[] } = JSON.parse(
      await next(),
    )
    const packs = new Set<string>()
    page.on('request', (request) => {
      const path = new URL(request.url())
      if (path.searchParams.has('install') && path.pathname.endsWith('.bin'))
        packs.add(path.pathname.slice(1))
    })
    await page.goto(url)
    const hit = await search(page, 'graph neural networks')
    const id = await hit.getAttribute('data-open')
    expect(id).toBeTruthy()
    await hit.click()
    const editor = page.locator('#paper-notes')
    const annotate = async (text: string) => {
      await editor.fill(text)
      await editor.blur()
      await expect(page.locator('.notes-area small')).toHaveText('已保存在本机')
      await page.locator('.reader-top').getByRole('button', { name: '返回列表', exact: true }).click()
    }
    await annotate('Check the aggregation step')
    await open()
    const dialog = page.getByRole('dialog')
    const verified = dialog.getByText('文件和检索已通过核验', { exact: true })
    await btn('下载离线目录').click()
    await expect(verified).toBeVisible({ timeout: 90000 })
    await expect.poll(active).toBe(older)

    // Corrupt a single local pack without changing its path or length.
    const damaged = await page.evaluate(async () => {
      const key = (await caches.keys()).find((k) => k.startsWith('papers@'))!
      const cache = await caches.open(key)
      const asset = (await cache.keys()).find((r) => r.url.endsWith('.bin'))!
      const data = new Uint8Array(await (await cache.match(asset))!.arrayBuffer())
      data[0] = data[0]! ^ 1
      await cache.put(asset, new Response(data))
      return new URL(asset.url).pathname.slice(1)
    })
    await context.setOffline(true)
    await btn('核验本机文件').click()
    await expect(btn('修复离线目录')).toBeVisible({ timeout: 60000 })
    await context.setOffline(false)
    packs.clear()
    await btn('修复离线目录').click()
    await expect(verified).toBeVisible({ timeout: 60000 })
    expect([...packs]).toEqual([damaged])
    packs.clear()
    if (!full) {
      const replace = async (action: 'recover' | 'restore', expected: string) => {
        await context.setOffline(false)
        await publish(action)
        await btn('核对站点版本').click()
        await btn('更新离线目录').click()
        await expect(btn('重新载入')).toBeVisible({ timeout: 90000 })
        await expect.poll(active).toBe(expected)
        await context.setOffline(true)
        await btn('重新载入').click()
        await expect(dialog).toHaveCount(0)
      }
      await replace('recover', current)
      expect([...packs].sort()).toEqual(changed)
      const demo = await search(page, 'C++')
      await expect(demo).toHaveAttribute('data-open', 'iclr-2025-a')
      await demo.click()
      await annotate('Private reading list')
      await page
        .getByRole('navigation', { name: '主导航' })
        .getByRole('link', { name: /阅读清单/ })
        .click()
      await btn('有笔记').click()
      await page.getByLabel('清单内查找').fill('aggregation')
      await expect(page.locator('.row-note mark')).toHaveText('aggregation')
      await page.locator('.row-note').click()
      await expect(editor).toBeFocused()
      await expect(editor).toHaveValue('Check the aggregation step')
      await expect(page.getByText('当前目录未收录此论文。仍可编辑和导出笔记。')).toBeVisible()
      await expect(page.locator('.paper-actions, .abstract-block')).toHaveCount(0)
      const amended = 'Check the aggregation step\n离线修订'
      await annotate(amended)
      await expect(page.locator('.export-list')).toHaveCount(0)
      const [file] = await Promise.all([
        page.waitForEvent('download'),
        page.locator('.download-notes').click(),
      ])
      const markdown = readFileSync(await file.path(), 'utf8')
      for (const value of [snapshot, id!, '离线修订']) expect(markdown).toContain(value)
      expect(markdown).not.toContain('Private reading list')
      await page.getByLabel('清单内查找').clear()
      await page.locator('.export-list').click()
      await expect(dialog.getByText(/另有 1 篇题录/)).toBeVisible()
      const [review] = await Promise.all([
        page.waitForEvent('download'),
        btn('下载这些论文的复核文件').click(),
      ])
      const published = readFileSync(await review.path(), 'utf8')
      expect(JSON.parse(published).ids).toEqual(['iclr-2025-a'])
      expect(published).not.toMatch(/aggregation|离线修订|Private reading list/)
      await page.keyboard.press('Escape')
      await open()
      await replace('restore', older)
      await page.goto(
        url + '#/search?q=' + encodeURIComponent(id!) + '&paper=' + encodeURIComponent(id!),
      )
      await expect(page.locator('.paper-actions')).toBeVisible()
      await expect(editor).toHaveValue(amended)
      expect(errors).toEqual([])
      return
    }

    // The new origin serves a wrong byte at the end of the install.
    await publish('damage')
    await btn('核对站点版本').click()
    await btn('更新离线目录').click()
    await expect(btn('继续更新')).toBeVisible({ timeout: 180000 })
    await expect(dialog.getByRole('alert')).toBeVisible()
    expect(await active()).toBe(older)
    expect(await copies()).toBe(2)
    await context.setOffline(true)
    await page.reload()
    await open()
    await btn('核验本机文件').click()
    await expect(verified).toBeVisible({ timeout: 90000 })
    const olderTab = await context.newPage()
    await olderTab.goto(url)
    await expect(olderTab.locator('#query')).toBeVisible()
    await context.setOffline(false)
    // All data can be correct while a rolling deployment still serves
    // the other release's worker. It must never take over the old tabs.
    await publish('mixed')
    const beforeResume = new Set(packs)
    const saved = await page.evaluate(async (version) => {
      const name = (await caches.keys()).find((k) => k.endsWith('#' + version))!
      return (await (await caches.open(name)).keys())
        .map((req) => new URL(req.url).pathname.slice(1))
        .filter((path) => path.endsWith('.bin'))
    }, current)
    packs.clear()
    await btn('继续更新').click()
    await expect(dialog.getByRole('alert')).toBeVisible({ timeout: 180000 })
    // The commit record is written only after all bytes have passed
    // verification. Distinguish a transfer failure from a stale worker.
    expect(
      await page.evaluate(async (version) => {
        const key = (await caches.keys()).find((k) => k.endsWith('#' + version))
        return !!key && !!(await caches.match('/offline.json', { cacheName: key }))
      }, current),
    ).toBe(true)
    await expect(dialog.getByRole('alert')).toContainText('新版本未能启用')
    await expect(btn('继续更新')).toBeVisible()
    expect(await active()).toBe(older)
    expect(await copies()).toBe(2)
    expect([...new Set([...beforeResume, ...packs])].sort()).toEqual(changed)
    expect(saved.length).toBeGreaterThan(1)
    expect([...packs].filter((path) => saved.includes(path))).toEqual([])
    expect(packs.has(changed.at(-1)!)).toBe(true)
    console.log(
      'changed packs',
      changed.length,
      'saved before interruption',
      saved.length,
      'fetched to resume',
      packs.size,
    )

    // A registration can disappear or its scope lookup can lag behind
    // worker events. The tab still knows which release it is upgrading.
    for (const phase of ['native re-registration', 'delayed recovery', 'delayed start'] as const) {
      await test.step(phase, async () => {
        if (phase !== 'delayed start') {
          const removed = await olderTab.evaluate(async () =>
            (await navigator.serviceWorker.getRegistration())?.unregister(),
          )
          expect(removed).toBe(true)
          await expect.poll(active).toBeUndefined()
        }
        // Registration, installation, the unscoped active() probe and
        // offline navigation stay native, including in the delayed cases.
        const reset =
          phase !== 'native re-registration'
            ? await page.evaluateHandle((phase) => {
                const sw = navigator.serviceWorker
                const get = sw.getRegistration.bind(sw)
                const register = sw.register.bind(sw)
                let failed: ServiceWorkerRegistration | undefined
                let delayed = false
                sw.register = async (...args) => {
                  const reg = await register(...args)
                  failed ??= reg
                  return reg
                }
                sw.getRegistration = async (url) => {
                  const reg = await get(url)
                  if (!url) return reg
                  if (phase === 'delayed start') {
                    if (failed || !reg) return reg
                    delayed = true
                    return undefined
                  }
                  if (!failed) return reg
                  delayed = true
                  if (!reg && !failed.active && !failed.installing && !failed.waiting) return failed
                  return reg?.active?.state === 'activated' ? undefined : reg
                }
                return () => {
                  sw.register = register
                  sw.getRegistration = get
                  return delayed && !!failed
                }
              }, phase)
            : undefined
        packs.clear()
        await btn('继续更新').click()
        await expect.poll(active, { timeout: 90000 }).toBe(older)
        await expect(dialog.getByRole('alert')).toBeVisible()
        await expect(dialog.getByRole('alert')).toContainText('新版本未能启用')
        await expect(btn('继续更新')).toBeVisible()
        expect(await copies()).toBe(2)
        expect(packs.size).toBe(0)
        if (reset) expect(await reset.evaluate((restore) => restore())).toBe(true)
        await reset?.dispose()
        await context.setOffline(true)
        const fresh = await context.newPage()
        await fresh.goto(url)
        await expect(fresh.locator('#query')).toBeVisible()
        expect(await fresh.evaluate(() => navigator.serviceWorker.controller?.scriptURL)).toContain(
          'release=' + older,
        )
        await fresh.close()
        await context.setOffline(false)
      })
    }

    await publish('recover')
    packs.clear()
    await btn('继续更新').click()
    await expect(btn('重新载入')).toBeVisible({ timeout: 180000 })
    await expect.poll(active).toBe(current)
    expect(packs.size).toBe(0)

    // Neither an old tab nor a new navigation should require the network.
    await context.setOffline(true)
    await btn('重新载入').click()
    await expect(dialog).toHaveCount(0)
    await (await search(olderTab, 'learning')).click()
    await expect(olderTab.locator('#reader-title')).toBeVisible()
    expect(await copies()).toBe(2)
    await olderTab.close()
    await page.reload()
    await expect.poll(copies, { timeout: 30000 }).toBe(1)
    await (await search(page, 'SIGIR')).click()
    await expect(page.locator('#reader-title')).toBeVisible()
    await page.goto(url + '#/search?q=' + encodeURIComponent(id!) + '&paper=' + encodeURIComponent(id!))
    await expect(page.locator('#paper-notes')).toHaveValue('Check the aggregation step')
    expect(errors).toEqual([])
  } finally {
    server.stdin.end()
    if (server.exitCode === null) await once(server, 'exit')
  }
})
