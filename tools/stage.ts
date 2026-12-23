import { createHash } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdir, mkdtemp, readFile, rename, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { resolve, join, dirname, basename } from 'node:path'
import { collect, copyCatalog } from './catalog.ts'
import { readLimited } from '../src/data/snapshot.ts'
import { isObject, isPin } from '../src/data/types.ts'

const pinPath = resolve('data-version.json')

async function stage(source: string) {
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
}

// Network access is explicit. Verify the whole archive before extraction, then
// reuse the local staging checks for the manifest and every browser data block.
async function stageRelease() {
  const pin: unknown = JSON.parse(await readFile(pinPath, 'utf8'))
  if (
    !isObject(pin) ||
    !isPin(pin.archiveSha256) ||
    typeof pin.release !== 'string' ||
    !/^data-\d{4}\.\d{2}\.\d{2}$/.test(pin.release)
  )
    throw Error('Expected a dated release and an archive SHA-256 in data-version.json.')
  const repo = 'https://github.com/Violet2726/ai-conference-papers/releases/download'
  const url = `${repo}/${pin.release}/confpapers-${pin.release}.zip`
  const response = await fetch(url, { signal: AbortSignal.timeout(180_000) })
  if (!response.ok || !response.body || !response.url.startsWith('https://'))
    throw Error(`Catalog download failed for ${pin.release} (HTTP ${response.status})`)
  // The enriched catalog contains source-derived abstracts and is larger than the metadata-only release.
  const bytes = await readLimited(response.body, 256 * 1024 * 1024)
  if (createHash('sha256').update(bytes).digest('hex') !== pin.archiveSha256)
    throw Error('Release archive digest mismatch.')
  const temp = await mkdtemp(join(tmpdir(), 'confpapers-'))
  try {
    const archive = join(temp, 'catalog.zip')
    const files = join(temp, 'data')
    await writeFile(archive, bytes, { flag: 'wx' })
    execFileSync(process.platform === 'win32' ? 'python' : 'python3', [
      '-I',
      '-m',
      'zipfile',
      '-e',
      archive,
      files,
    ])
    await stage(files)
  } finally {
    await rm(temp, { recursive: true, force: true })
  }
}

const source = process.argv[2] ?? process.env.ACP_DATA
if (!source) throw Error('Supply a compiled snapshot root or use npm run catalog -- --release')
if (source === '--release') await stageRelease()
else await stage(source)
