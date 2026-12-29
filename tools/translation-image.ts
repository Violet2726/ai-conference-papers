/** Build an empty, verified image from two Git trees. Never copy the operator's working directory. */
import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { Sandbox } from '@vercel/sandbox'
import { cwd, python } from '../server/runtime.ts'

const services = process.argv[2]
const pin = JSON.parse(readFileSync('data-version.json', 'utf8'))
if (!services || !/^[0-9a-f]{40}$/.test(services) || !/^[0-9a-f]{40}$/.test(pin.commit))
  throw Error('Pass the full Services commit. The SDK commit comes from data-version.json.')
function archive(commit: string, files: string[]) {
  return execFileSync('git', ['archive', '--format=tar.gz', commit, '--', ...files], {
    maxBuffer: 32 * 1024 ** 2,
  })
}
const code = archive(services, ['src/scisvc', 'README.md', 'LICENSE', 'pyproject.toml', 'uv.lock'])
const root = 'confpapers/data/'
const manifest = JSON.parse(
  execFileSync('git', ['show', pin.commit + ':' + root + 'manifest.json'], { encoding: 'utf8' }),
)
const indexes = archive(pin.commit, [
  root + 'manifest.json',
  ...manifest.files
    .filter((f: { role: string }) => f.role === 'locator')
    .map((f: { path: string }) => root + f.path),
])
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
    { path: '/tmp/pin', content: Buffer.from(pin.snapshot) },
  ])
  const install = await box.runCommand('bash', [
    '-euc',
    `
    mkdir -p /vercel/sandbox/catalog
    cd /vercel/sandbox
    tar xf /tmp/services.tgz
    tar xf /tmp/locator.tgz -C catalog --strip-components=2
    mv /tmp/pin catalog.pin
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
    JSON.stringify({ services, catalog: pin.snapshot, report, ACP_SANDBOX: snapshot.snapshotId }),
  )
} finally {
  if (!saved) await box.stop()
}
