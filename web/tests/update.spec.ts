import { test, expect, type Page } from '@playwright/test'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { existsSync } from 'node:fs'
import { createInterface } from 'node:readline'

test.use({ trace: 'off' })

test('repair and upgrade a real conference to the full catalog without discarding an open tab or notes', async ({
  page,
  context,
}) => {
  test.skip(!existsSync('.playwright/previous/offline.json'), 'requires a second verified release')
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
      current,
      changed,
    }: { url: string; older: string; current: string; changed: string[] } = JSON.parse(await next())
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
    await page.locator('#paper-notes').fill('Check the aggregation step')
    await page.locator('#paper-notes').blur()
    await expect(page.locator('.notes-area small')).toHaveText('已保存在本机')
    await page.locator('.reader-top').getByRole('button', { name: '返回列表', exact: true }).click()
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
