import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdir, mkdtemp, readFile, rename, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { resolve, join, dirname, basename } from 'node:path'
import { collect, copyCatalog } from './catalog.ts'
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

// Git provides the source revision. The manifest pins the exact bytes the reader consumes.
async function stagePinned() {
  const pin: unknown = JSON.parse(await readFile(pinPath, 'utf8'))
  if (
    !isObject(pin) ||
    !isPin(pin.snapshot) ||
    typeof pin.commit !== 'string' ||
    !/^[0-9a-f]{40}$/.test(pin.commit)
  )
    throw Error('Expected a full SDK commit and manifest SHA-256 in data-version.json.')
  // Vite will validate the manifest and every block before using this cache.
  if (existsSync(resolve('.catalog', pin.snapshot))) return
  const temp = await mkdtemp(join(tmpdir(), 'confpapers-'))
  const git = (...args: string[]) =>
    execFileSync('git', ['-c', 'core.autocrlf=false', ...args], {
      cwd: temp,
      timeout: 180_000,
      env: { ...process.env, GIT_TERMINAL_PROMPT: '0' },
      encoding: 'utf8',
    })
  try {
    git('init', '--quiet')
    git(
      'fetch',
      '--quiet',
      '--depth=1',
      '--no-tags',
      '--no-recurse-submodules',
      'https://github.com/Violet2726/ai-conference-papers.git',
      pin.commit,
    )
    if (git('rev-parse', 'FETCH_HEAD').trim() !== pin.commit) throw Error('Unexpected SDK commit')
    git(
      'checkout',
      'FETCH_HEAD',
      '--',
      'confpapers/data',
      'confpapers/pin.json',
      'confpapers/withdrawn.json',
    )
    const root = join(temp, 'confpapers')
    const sdk: unknown = JSON.parse(await readFile(join(root, 'pin.json'), 'utf8'))
    const withdrawn: unknown = JSON.parse(await readFile(join(root, 'withdrawn.json'), 'utf8'))
    if (
      !isObject(sdk) ||
      sdk.snapshot !== pin.snapshot ||
      sdk.release !== pin.release ||
      !isObject(withdrawn) ||
      !Array.isArray(withdrawn.snapshots) ||
      withdrawn.snapshots.includes(pin.snapshot)
    )
      throw Error('SDK revision does not select an active copy of this catalog.')
    await stage(join(root, 'data'))
  } finally {
    await rm(temp, { recursive: true, force: true })
  }
}

if (process.argv[2]) await stage(process.argv[2])
else if (!process.env.ACP_DATA) await stagePinned()
