import { existsSync } from 'node:fs'
import { mkdir, mkdtemp, rename, rm } from 'node:fs/promises'
import { resolve, join, dirname, basename } from 'node:path'
import { collect, copyCatalog } from './catalog.ts'

const source = process.argv[2] ?? process.env.ACP_DATA
if (!source)
  throw Error('Supply a compiled snapshot root, e.g. npm run catalog -- /path/to/confpapers/data')
const pinPath = resolve('data-version.json')
const { files, id, manifest } = await collect(resolve(source), pinPath)
if (manifest.synthetic) throw Error('Only the pinned research catalog can be staged.')
const cache = resolve('.catalog')
const target = join(cache, id.snapshot)
if (existsSync(target)) {
  await collect(target, pinPath)
} else {
  await mkdir(cache, { recursive: true })
  const temp = await mkdtemp(join(cache, 'staging-'))
  try {
    await copyCatalog(files, temp)
    await rename(temp, target)
  } finally {
    if (dirname(temp) === cache && basename(temp).startsWith('staging-'))
      await rm(temp, { force: true, recursive: true })
  }
}
console.log('Ready:', id.release, id.snapshot, manifest.records + ' records', files.size + ' files')
