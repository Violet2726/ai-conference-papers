import { randomUUID } from 'node:crypto'
import { Sandbox, APIError } from '@vercel/sandbox'
import build from './build.json' with { type: 'json' }
import { isObject } from '../contracts/catalog.ts'
import { requireThat, Problem } from './http.ts'
import { cwd, python } from './runtime.ts'
const name = (id: string) => 'papers-' + id
const state = '/tmp/translation-state.json'

const blocked = [
  '0.0.0.0/8',
  '10.0.0.0/8',
  '100.64.0.0/10',
  '127.0.0.0/8',
  '169.254.0.0/16',
  '172.16.0.0/12',
  '192.168.0.0/16',
  '198.18.0.0/15',
  '224.0.0.0/4',
  '240.0.0.0/4',
]
export async function boot(
  id: string,
  hosts: string[],
  timeout: number,
  large: boolean,
  image = process.env.ACP_SANDBOX,
) {
  requireThat(image, 'CLOUD_UNAVAILABLE', 503)
  return Sandbox.create({
    name: name(id),
    region: 'iad1',
    source: { type: 'snapshot', snapshotId: image },
    resources: { vcpus: large ? 2 : 1 },
    persistent: false,
    timeout,
    networkPolicy: { allow: [...new Set(hosts)], subnets: { deny: blocked } },
  })
}

// A deployment may outlive its default image. Verify the version reserved
// for this job before starting a worker or sending input, URLs or credentials.
export async function verifyImage(
  box: Pick<Sandbox, 'readFileToBuffer'>,
  engine: string | undefined,
  snapshot?: string,
) {
  const read = async (file: string) =>
    (await box.readFileToBuffer({ path: cwd + '/' + file }))?.toString('utf8')
  const [code, data] = await Promise.all([
    read('engine.pin'),
    snapshot === undefined ? undefined : read('catalog.pin'),
  ])
  requireThat(
    engine && /^[0-9a-f]{64}$/.test(engine) && code === engine && data === snapshot,
    'CLOUD_IMAGE_MISMATCH',
    503,
  )
}

export async function command(box: Sandbox, engine: string | undefined, snapshot?: string) {
  await verifyImage(box, engine, snapshot)
  return box.runCommand({
    cmd: '/usr/bin/unshare',
    args: [...python, '.venv/bin/python', '-IB', '-m', 'scisvc.cloud'],
    cwd,
    sudo: true,
    stdin: true,
    detached: true,
  })
}
export async function progress(box: Sandbox) {
  const data = await box.readFileToBuffer({ path: state })
  if (!data) return
  const row: unknown = JSON.parse(data.toString('utf8'))
  requireThat(isObject(row), 'WORKER_SHUTDOWN', 503)
  return row
}
export async function lookup(id: string) {
  try {
    return await Sandbox.get({ name: name(id), resume: false })
  } catch (e) {
    if (e instanceof APIError && e.response.status === 404) return
    throw e
  }
}
export async function check(
  action: 'inspect' | 'import' | 'test' | 'models',
  data: object,
  urls: string[],
) {
  const hostnames = urls.map((url) => new URL(url).hostname)
  let box: Sandbox | undefined
  try {
    box = await boot(
      randomUUID(),
      hostnames,
      action === 'models' ? 45000 : 180000,
      action === 'inspect' || action === 'import',
    )
    const cmd = await command(box, build.engine)
    await cmd.writeStdin(JSON.stringify({ action, ...data }) + '\n')
    await cmd.closeStdin()
    const done = await cmd.wait()
    requireThat(done.exitCode === 0, 'WORKER_SHUTDOWN', 503)
    const result = await progress(box)
    requireThat(result, 'WORKER_SHUTDOWN', 503)
    if (typeof result.code === 'string' && /^[A-Z_]+$/.test(result.code))
      throw new Problem(422, result.code)
    return result
  } catch (e) {
    if (e instanceof APIError) {
      if (e.response.status === 402) throw new Problem(503, 'CLOUD_QUOTA')
      if (e.response.status === 429) throw new Problem(429, 'CLOUD_CAPACITY')
    }
    throw e
  } finally {
    await box?.stop().catch(() => {})
  }
}
