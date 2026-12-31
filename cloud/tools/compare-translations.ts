/** Compare repeated PDF runs locally. Never print account data, endpoints or document text. */
import { readFileSync } from 'node:fs'
import { isObject } from '../../contracts/catalog.ts'
import { publicationSeconds, task, type Task } from '../../contracts/translation.ts'

function distribution(values: (number | null | undefined)[]) {
  const samples = values
    .filter((v): v is number => typeof v === 'number' && Number.isFinite(v))
    .sort((a, b) => a - b)
  const n = samples.length
  if (!n) return null
  const median = (samples[Math.floor(n / 2)]! + samples[Math.floor((n - 1) / 2)]!) / 2
  return { n, median, min: samples[0], max: samples[n - 1] }
}
function summarize(rows: Task[]) {
  const ready = rows.filter((j) => j.status === 'succeeded')
  const seconds = (stage: string) => distribution(ready.map((j) => j.usage.metrics?.seconds[stage]))
  const tokens = (kind: 'total_tokens' | 'prompt_tokens' | 'completion_tokens') =>
    distribution(ready.map((j) => (j.usage_state === 'known' ? j.usage[kind] : null)))
  return {
    attempts: rows.length,
    ready: ready.length,
    review: ready.filter((j) => j.quality?.level === 'review').length,
    preflightSeconds: seconds('preflight'),
    parseSeconds: seconds('parse'),
    modelSeconds: seconds('translate'),
    renderSeconds: seconds('render'),
    verifySeconds: seconds('verify'),
    acceptedToReadySeconds: distribution(ready.map(publicationSeconds)),
    requests: distribution(ready.map((j) => j.usage.model_requests)),
    repairs: distribution(
      ready.map(
        (j) =>
          j.usage.metrics &&
          Object.entries(j.usage.metrics.completed).reduce(
            (n, [kind, v]) => (kind.includes('repair') ? n + v : n),
            0,
          ),
      ),
    ),
    retries: distribution(ready.map((j) => j.usage.retries)),
    inputTokens: tokens('prompt_tokens'),
    outputTokens: tokens('completion_tokens'),
    tokens: tokens('total_tokens'),
  }
}

export function benchmark(tasks: Task[]) {
  const groups = new Map<string, Map<string, Task[]>>()
  const seen = new Set<string>()
  let excluded = 0
  for (const j of tasks) {
    if (j.kind !== 'pdf' || seen.has(j.id)) continue
    seen.add(j.id)
    if (
      !j.engine ||
      !j.profile_version ||
      j.temporary_key !== false ||
      j.resumed_from ||
      j.repair_from ||
      j.usage.reused ||
      !['succeeded', 'failed'].includes(j.status) ||
      /^0+$/.test(j.source_sha256)
    ) {
      excluded++
      continue
    }
    const { requests, input_tokens, output_tokens, seconds, max_cost_usd } = j.limits
    const key = JSON.stringify([
      j.source_sha256,
      j.source.type,
      j.source_version,
      j.source_origin,
      j.preprint_id,
      j.pages === 'all' ? 'all' : [j.pages?.first, j.pages?.last],
      j.target_language,
      j.provider_id,
      j.profile_version,
      j.model,
      [...j.outputs].sort(),
      requests,
      input_tokens,
      output_tokens,
      seconds,
      max_cost_usd,
    ])
    const versions = groups.get(key) ?? new Map<string, Task[]>()
    const rows = versions.get(j.engine) ?? []
    rows.push(j)
    versions.set(j.engine, rows)
    groups.set(key, versions)
  }
  const comparisons = []
  for (const versions of groups.values()) {
    if (versions.size < 2) continue
    const sample = [...versions.values()][0]![0]!
    comparisons.push({
      source: sample.source_sha256.slice(0, 16),
      pages: sample.pages,
      outputs: sample.outputs,
      profileVersion: sample.profile_version,
      engines: [...versions].map(([engine, rows]) => ({
        engine: engine.slice(0, 12),
        ...summarize(rows),
      })),
    })
  }
  return { excluded, unpaired: groups.size - comparisons.length, comparisons }
}
if (import.meta.main) {
  const file = process.argv[2]
  if (!file) throw Error('Usage: node tools/compare-translations.ts <account-export.json>')
  const data: unknown = JSON.parse(readFileSync(file, 'utf8'))
  if (!isObject(data) || !Array.isArray(data.tasks)) throw Error('Expected an account export.')
  console.log(
    JSON.stringify(
      benchmark(data.tasks.filter((x) => isObject(x) && x.kind === 'pdf').map(task)),
      null,
      2,
    ),
  )
}
