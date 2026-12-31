/** Build a credential-free image from one committed, reviewed source tree. */
import { createHash } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import { Sandbox } from '@vercel/sandbox'
import { cwd, python } from '../runtime.ts'
import { identity, files, root } from './identity.ts'

const git = (...args: string[]) => execFileSync('git', args, { cwd: root, maxBuffer: 32 * 1024 ** 2 })
const revision = git('rev-parse', 'HEAD').toString().trim()
const services = identity((name) => git('show', revision + ':translation/' + name))
if (services !== identity()) throw Error('Commit the translation runtime before building the image.')
const archive = (dir: string, entries: string[]) =>
  git('archive', '--format=tar.gz', revision + ':' + dir, '--', ...entries)
const code = archive('translation', [...files, 'README.md', 'LICENSE'])
const pin = JSON.parse(git('show', revision + ':paperdata/pin.json').toString())
const raw = git('show', revision + ':paperdata/release/manifest.json')
if (createHash('sha256').update(raw).digest('hex') !== pin.snapshot)
  throw Error('Catalog manifest mismatch')
const manifest = JSON.parse(raw.toString())
const locators: string[] = manifest.files
  .filter((f: { role: string }) => f.role === 'locator')
  .map((f: { path: string }) => f.path)
if (!locators.length || locators.some((name) => !/^lookup\/[a-z0-9/_-]+\.json\.gz$/i.test(name)))
  throw Error('Invalid locator paths')
const indexes = archive('paperdata/release', ['manifest.json', ...locators])
const box = await Sandbox.create({
  persistent: false,
  region: 'iad1',
  resources: { vcpus: 2 },
  timeout: 900_000,
})
let saved = false
try {
  await box.writeFiles([
    { path: '/tmp/services.tgz', content: code },
    { path: '/tmp/locator.tgz', content: indexes },
    { path: cwd + '/engine.pin', content: Buffer.from(services) },
    { path: cwd + '/catalog.pin', content: Buffer.from(pin.snapshot) },
  ])
  const install = await box.runCommand('bash', [
    '-euc',
    `
    mkdir -p /vercel/sandbox/catalog
    cd /vercel/sandbox
    tar xf /tmp/services.tgz
    tar xf /tmp/locator.tgz -C catalog
    rm /tmp/services.tgz /tmp/locator.tgz
    sudo apt-get update -qq
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -yq bubblewrap fontconfig libgl1 libglib2.0-0t64
    uv sync --locked --no-dev --extra pdf --python 3.12
    # Bubblewrap binds the physical base interpreter directory, not uv's alias.
    ln -sfn "$(readlink -f .venv/bin/python)" .venv/bin/python
    .venv/bin/babeldoc --warmup >/dev/null
    uv cache clean
    .venv/bin/python -IB -c 'import scisvc.cloud'
  `,
  ])
  if (install.exitCode !== 0) throw Error('Image setup failed. ' + (await install.stderr()).slice(-600))
  const check = await box.runCommand({
    cwd,
    sudo: true,
    cmd: '/usr/bin/unshare',
    args: [
      ...python,
      'CATALOG_DIR=catalog',
      'SNAPSHOT=' + pin.snapshot,
      '.venv/bin/scisvc',
      'doctor',
      '--render',
    ],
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
  const snapshot = await box.snapshot({ expiration: 0 })
  saved = true
  console.log(
    JSON.stringify({
      revision,
      services,
      catalog: pin.snapshot,
      report,
      ACP_SANDBOX: snapshot.snapshotId,
    }),
  )
} finally {
  if (!saved) await box.stop()
}
