/** Build a credential-free translator image from one committed tree. */
import { createHash } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { cwd, python } from '../runtime.ts'
import { identity, files, root } from './identity.ts'

const git = (...args: string[]) => execFileSync('git', args, { cwd: root, maxBuffer: 32 * 1024 ** 2 })

function inputs() {
  const revision = git('rev-parse', 'HEAD').toString().trim()
  // A deleted module disappears from the directory walk. Compare the
  // complete committed allowlist before hashing the corresponding bytes.
  const tracked = git(
    'ls-tree',
    '-rz',
    '--name-only',
    revision + ':translation',
    '--',
    'src/scisvc',
    'uv.lock',
    'pyproject.toml',
  )
    .toString()
    .split('\0')
    .filter(Boolean)
    .sort()
  if (tracked.length !== files.length || tracked.some((file, i) => files[i] !== file))
    throw Error('The translation runtime file list differs from its commit.')
  const engine = identity((name) => git('show', revision + ':translation/' + name))
  if (engine !== identity()) throw Error('Commit the translation runtime before building the image.')
  const archive = (dir: string, entries: string[]) =>
    // A tree object has no timestamp. Don't stamp archives with the builder clock.
    git(
      'archive',
      '--format=tar.gz',
      '--mtime=2000-01-01T00:00:00Z',
      revision + ':' + dir,
      '--',
      ...entries,
    )
  const code = archive('translation', [...files, 'README.md', 'LICENSE'])
  const { snapshot } = JSON.parse(git('show', revision + ':paperdata/pin.json').toString())
  const raw = git('show', revision + ':paperdata/release/manifest.json')
  if (createHash('sha256').update(raw).digest('hex') !== snapshot)
    throw Error('Catalog manifest mismatch')
  const manifest = JSON.parse(raw.toString())
  const locators: string[] = manifest.files
    .filter((f: { role: string }) => f.role === 'locator')
    .map((f: { path: string }) => f.path)
  if (!locators.length || locators.some((name) => !/^lookup\/[a-z]+\/[0-9]{4}\.json\.gz$/.test(name)))
    throw Error('Invalid locator paths')
  const indexes = archive('paperdata/release', ['manifest.json', ...locators])
  return {
    revision,
    engine,
    snapshot,
    payload: {
      'translation.tgz': code,
      'locator.tgz': indexes,
      'engine.pin': Buffer.from(engine),
      'catalog.pin': Buffer.from(snapshot),
    },
  }
}

export const install = `
  cd /vercel/sandbox
  mkdir catalog
  tar xf translation.tgz
  tar xf locator.tgz -C catalog
  rm translation.tgz locator.tgz
  sudo apt-get update -qq
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -yq --no-install-recommends bubblewrap fontconfig libgl1 libglib2.0-0t64
  uv sync --locked --no-dev --extra pdf --python 3.12
  # Bubblewrap binds the physical base interpreter directory, not uv's alias.
  ln -sfn "$(readlink -f .venv/bin/python)" .venv/bin/python
  .venv/bin/babeldoc --warmup >/dev/null
  uv cache clean
  .venv/bin/python -IB -c 'import scisvc.cloud'
`

export const preflight = (snapshot: string) => [
  ...python,
  'CATALOG_DIR=catalog',
  'SNAPSHOT=' + snapshot,
  '.venv/bin/scisvc',
  'doctor',
  '--render',
]

async function publish({ revision, engine, snapshot, payload }: ReturnType<typeof inputs>) {
  const { Sandbox } = await import('@vercel/sandbox')
  const box = await Sandbox.create({
    persistent: false,
    region: 'iad1',
    resources: { vcpus: 2 },
    timeout: 900_000,
  })
  let saved = false
  try {
    await box.writeFiles(
      Object.entries(payload).map(([file, content]) => ({ path: cwd + '/' + file, content })),
    )
    const setup = await box.runCommand('bash', ['-euc', install])
    if (setup.exitCode !== 0) throw Error('Image setup failed. ' + (await setup.stderr()).slice(-600))
    const check = await box.runCommand({
      cwd,
      sudo: true,
      cmd: '/usr/bin/unshare',
      args: preflight(snapshot),
    })
    const report = JSON.parse(await check.stdout())
    if (
      check.exitCode !== 0 ||
      report.pdf !== 'ready' ||
      report.render !== 'passed' ||
      report.catalog !== 'verified' ||
      report.providers !== 0
    )
      throw Error('Preflight failed. ' + JSON.stringify(report))
    const image = await box.snapshot({ expiration: 0 })
    saved = true
    console.log(
      JSON.stringify({ revision, engine, catalog: snapshot, report, ACP_SANDBOX: image.snapshotId }),
    )
  } finally {
    if (!saved) await box.stop()
  }
}

if (import.meta.main) {
  const [flag, dir, ...rest] = process.argv.slice(2)
  if (flag === '--prepare' && dir && !rest.length) {
    const { payload } = inputs()
    mkdirSync(dir)
    for (const [file, bytes] of Object.entries(payload))
      writeFileSync(join(dir, file), bytes, { flag: 'wx' })
  } else if (flag === undefined) {
    await publish(inputs())
  } else throw Error('Expected no arguments or --prepare <new directory>')
}
