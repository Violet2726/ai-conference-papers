import { readFile, readdir, writeFile } from 'node:fs/promises'
import { createReadStream } from 'node:fs'
import { join, resolve } from 'node:path'
import type { Plugin } from 'vite'
import { ensure, isObject, isPin } from '../../contracts/catalog.ts'
import {
  collect,
  publish,
  wasm,
  hash,
  inside,
  releaseRoot,
  releasePin,
} from '../../paperdata/publish.ts'
const readJSON = async (path: string): Promise<unknown> => JSON.parse(await readFile(path, 'utf8'))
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
    const base = join('..', 'node_modules', name)
    const content = (await readFile(join(base, 'LICENSE'), 'utf8')).trim()
    const pkg = await readJSON(join(base, 'package.json'))
    ensure(isObject(pkg) && typeof pkg.version === 'string', 'package metadata')
    groups.set(content, [...(groups.get(content) ?? []), name + ' ' + pkg.version])
  }
  const text = [
    (await readFile('../core/NOTICES.txt', 'utf8')).trim(),
    (await readFile('docs/third-party-notices.md', 'utf8')).trim(),
    (await readFile('../docs/data-disclaimer.md', 'utf8')).trim(),
  ]
  for (const [license, names] of groups) text.push(names.join(', ') + '\n\n' + license)
  text.push('KaTeX fonts\n\n' + (await readFile('docs/katex-fonts-LICENSE.txt', 'utf8')).trim())
  return text.join('\n\n----------------------------------------\n\n') + '\n'
}
export async function snapshotPlugin(mode: string): Promise<Plugin> {
  const release = await readJSON(releasePin)
  ensure(isObject(release) && isPin(release.snapshot), 'invalid release')
  const wasmHash = hash(await readFile(wasm))
  const demo = mode === 'demo'
  const source = demo ? '../.checks/example' : process.env.ACP_DATA || releaseRoot
  const pinPath = demo ? '../.checks/example.json' : process.env.ACP_PIN || releasePin
  const catalog = await collect(resolve(source), resolve(pinPath))
  const { files, id, manifest, prefix, packVersion } = catalog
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
        __CORE_SHA__: JSON.stringify(wasmHash),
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
      const list = await publish(catalog, output)
      await writeFile(join(output, 'NOTICE.txt'), await notices())
      const assets = (await readdir(join(output, 'assets'))).map((name) => 'assets/' + name)
      for (const name of ['index.html', 'catalog.json', 'NOTICE.txt', ...assets]) {
        const raw = await readFile(inside(output, join(output, name)))
        list.push([name, hash(raw), raw.byteLength])
      }
      list.sort(([a], [b]) => (a < b ? -1 : a === b ? 0 : 1))
      await writeFile(
        join(output, 'offline.json'),
        JSON.stringify({ ...id, packs: packVersion, files: list }),
      )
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
        // The Vite static server handles byte ranges for binary packs.
        if (/^\/snapshots\/[0-9a-f]{64}\/(?:[\w-]+\/)+p[0-9]+-[0-9]+\.bin$/.test(route)) return next()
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
