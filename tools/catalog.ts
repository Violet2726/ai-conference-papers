import { checkCard, checkPaper } from '../src/data/snapshot.ts'
import { readFile, realpath, stat, copyFile, mkdir, writeFile, readdir } from 'node:fs/promises'
import { createReadStream, existsSync } from 'node:fs'
import { dirname, join, relative, isAbsolute, resolve } from 'node:path'
import { createHash } from 'node:crypto'
import { gunzipSync } from 'node:zlib'
import type { Plugin } from 'vite'
import { webRoles, checkDirectory, checkManifest, directoryRoles, pooled } from '../src/data/snapshot.ts'
import { ensure, isPin, isObject } from '../src/data/types.ts'
import type { Entry, Pin } from '../src/data/types.ts'
const readJSON = async (path: string): Promise<unknown> => JSON.parse(await readFile(path, 'utf8'))
const hash = (buf: Buffer) => createHash('sha256').update(buf).digest('hex')
function inside(root: string, p: string) {
  const rel = relative(root, p)
  ensure(!isAbsolute(rel) && rel !== '..' && !rel.startsWith('../') && !rel.startsWith('..\\'), 'anchor')
  return p
}
export async function collect(source: string, pinPath: string) {
  const root = await realpath(source)
  const pin = await readJSON(pinPath)
  ensure(
    isObject(pin) && isPin(pin.snapshot) && typeof pin.release === 'string' && pin.release.length <= 128,
    'Invalid data pin',
  )
  const id: Pin = { release: pin.release, snapshot: pin.snapshot }
  const pathOf = async (name: string) => inside(root, await realpath(join(root, name)))
  const primary = await pathOf('manifest.json')
  const raw = await readFile(primary)
  ensure(raw.length < 4 * 1024 * 1024 && hash(raw) === id.snapshot, 'Pin does not match manifest')
  const m: unknown = JSON.parse(raw.toString('utf-8'))
  checkManifest(m, id)
  const files = new Map<string, { source: string; hash: string; size: number }>()
  files.set('manifest.json', { source: primary, hash: id.snapshot, size: raw.byteLength })
  const incoming = m.files.filter((f) => webRoles.has(f.role))
  const readEntry = async (e: Entry) => {
    ensure(!files.has(e.path), 'duplicate')
    const safe = await pathOf(e.path)
    ensure((await stat(safe)).size === e.bytes, 'Length ' + e.path)
    const buf = await readFile(safe)
    ensure(hash(buf) === e.sha256, 'Digest ' + e.path)
    const item: unknown = JSON.parse(
      gunzipSync(buf, { maxOutputLength: e.max_decoded_bytes }).toString('utf-8'),
    )
    ensure(
      (Array.isArray(item) ? item.length : isObject(item) ? Object.keys(item).length : -1) === e.records,
      e.path,
    )
    files.set(e.path, { source: safe, hash: e.sha256, size: e.bytes })
    return item
  }
  const parts: Entry[] = []
  for (const entry of incoming) {
    const obj = await readEntry(entry)
    const dir = directoryRoles.find((k) => k === entry.role)
    if (dir) {
      checkDirectory(obj, dir, m)
      parts.push(...obj)
    }
  }
  ensure(new Set(parts.map((p) => p.path)).size === parts.length, 'overlapping blocks')
  await pooled(parts, 12, async (e) => {
    const block = await readEntry(e)
    if (e.role === 'cards' || e.role === 'details') {
      ensure(Array.isArray(block), e.path)
      for (const record of block) {
        if (e.role === 'cards') checkCard(record)
        else checkPaper(record)
      }
    }
  })
  return { files, id, manifest: m, prefix: 'snapshots/' + id.snapshot + '/' }
}

export async function copyCatalog(files: Awaited<ReturnType<typeof collect>>['files'], root: string) {
  const dirs = new Set([...files.keys()].map((k) => dirname(join(root, k))))
  for (const path of dirs) await mkdir(path, { recursive: true })
  await pooled([...files], 16, async ([name, f]) => {
    const dest = inside(root, resolve(root, name))
    await copyFile(f.source, dest)
    ensure(hash(await readFile(dest)) === f.hash, 'Stale build input: ' + name)
  })
}

async function notices() {
  const packages = [
    'vue',
    '@vue/shared',
    '@vue/reactivity',
    '@vue/runtime-core',
    '@vue/runtime-dom',
    '@lucide/vue',
    '@fontsource-variable/inter',
    'katex',
    'pdfjs-dist',
  ]
  const groups = new Map<string, string[]>()
  for (const name of packages) {
    const base = join('node_modules', name)
    const content = (await readFile(join(base, 'LICENSE'), 'utf8')).trim()
    const pkg = await readJSON(join(base, 'package.json'))
    ensure(isObject(pkg) && typeof pkg.version === 'string', 'package metadata')
    groups.set(content, [...(groups.get(content) ?? []), name + ' ' + pkg.version])
  }
  const text = [
    (await readFile('LICENSE', 'utf8')).trim(),
    (await readFile('docs/third-party-notices.md', 'utf8')).trim(),
    (await readFile('docs/data-disclaimer.md', 'utf8')).trim(),
  ]
  for (const [license, names] of groups) text.push(names.join(', ') + '\n\n' + license)
  text.push('KaTeX fonts\n\n' + (await readFile('docs/katex-fonts-LICENSE.txt', 'utf8')).trim())
  return text.join('\n\n----------------------------------------\n\n') + '\n'
}
export async function snapshotPlugin(mode: string): Promise<Plugin> {
  const release = await readJSON('data-version.json')
  ensure(isObject(release) && isPin(release.snapshot), 'invalid release')
  const demo = mode === 'demo'
  const official = resolve('.catalog', release.snapshot)
  const source = demo ? 'tests/sample' : process.env.ACP_DATA || official
  const pinPath = demo ? 'tests/sample/pin.json' : process.env.ACP_PIN || 'data-version.json'
  if (!existsSync(join(source, 'manifest.json')))
    throw Error(
      'Missing catalog. Run npm run catalog -- /path/to/confpapers/data or use the explicit dev:demo / build:demo commands.',
    )
  const { files, id, manifest, prefix } = await collect(resolve(source), resolve(pinPath))
  if (
    process.env.VERCEL_ENV === 'production' &&
    (manifest.synthetic || id.snapshot !== release.snapshot)
  )
    throw Error('Production requires the pinned catalog.')
  if (!demo && manifest.synthetic) throw Error('Use --mode demo for synthetic records.')
  console.log(
    'Catalog',
    id.release,
    id.snapshot,
    manifest.records + ' records',
    files.size + ' static data files',
  )
  return {
    name: 'static-paper-catalog',
    config: () => ({
      define: {
        __CATALOG__: JSON.stringify(id),
        __OFFLINE_BYTES__: JSON.stringify([...files.values()].reduce((n, f) => n + f.size, 0)),
      },
    }),
    buildStart() {
      if (!this.meta.watchMode)
        this.emitFile({
          type: 'chunk',
          id: resolve('src/offline/worker.ts'),
          fileName: 'offline.js',
          preserveSignature: 'strict',
        })
    },
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const route = req.url?.split('?')[0] || ''
        if (!route.startsWith('/snapshots/')) return next()
        const f = route.startsWith('/' + prefix) ? files.get(route.slice(prefix.length + 1)) : undefined
        if (!f) {
          res.statusCode = 404
          res.end()
          return
        }
        res.setHeader('Cache-Control', 'no-cache')
        res.setHeader('Content-Type', route.endsWith('.gz') ? 'application/gzip' : 'application/json')
        createReadStream(f.source).on('error', next).pipe(res)
      })
    },
    async writeBundle(options) {
      const output = resolve(options.dir || 'dist')
      const root = inside(output, resolve(output, prefix))
      await copyCatalog(files, root)
      await writeFile(join(output, 'NOTICE.txt'), await notices())
      await writeFile(join(output, 'catalog.json'), JSON.stringify(id) + '\n')
      const list = [...files].map(
        ([name, f]) => [prefix + name, f.hash, f.size] as [string, string, number],
      )
      const assets = (await readdir(join(output, 'assets'))).map((name) => 'assets/' + name)
      for (const name of ['index.html', 'catalog.json', 'NOTICE.txt', ...assets]) {
        const raw = await readFile(inside(output, join(output, name)))
        list.push([name, hash(raw), raw.byteLength])
      }
      list.sort(([a], [b]) => (a < b ? -1 : a === b ? 0 : 1))
      await writeFile(join(output, 'offline.json'), JSON.stringify({ ...id, files: list }))
    },
  }
}
// Vite treats .json.gz as a pre-compressed .json response. These files are the
// pinned byte sequence consumed by the Worker and must reach it intact.
export function previewData(): Plugin {
  return {
    name: 'catalog-not-http-compression',
    configurePreviewServer(server) {
      const output = resolve(server.config.build.outDir)
      server.middlewares.use((req, res, next) => {
        const route = req.url?.split('?')[0] || ''
        if (!route.startsWith('/snapshots/')) return next()
        if (!/^\/snapshots\/[0-9a-f]{64}\/(?:[a-zA-Z0-9_-]+\/)+[\w-]+\.json\.gz$/.test(route)) {
          if (/^\/snapshots\/[0-9a-f]{64}\/manifest\.json$/.test(route)) return next()
          res.statusCode = 404
          res.end()
          return
        }
        res.setHeader('Content-Type', 'application/gzip')
        res.setHeader('Cache-Control', 'public, max-age=31536000, immutable')
        const file = createReadStream(inside(output, join(output, route)))
        file.on('error', () => {
          res.statusCode = 404
          res.end()
        })
        file.pipe(res)
      })
    },
  }
}
