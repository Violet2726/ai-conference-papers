/** Files allowed into an empty translator image. No working-tree archives or credentials. */
import { createHash } from 'node:crypto'
import { readFileSync, readdirSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'

export const root = resolve(import.meta.dirname, '../..')
const translation = join(root, 'translation')
export const files = [
  'pyproject.toml',
  'uv.lock',
  ...readdirSync(join(translation, 'src/scisvc'), { recursive: true, withFileTypes: true })
    .filter((f) => f.isFile() && f.name.endsWith('.py'))
    .map((f) =>
      join(f.parentPath, f.name)
        .slice(translation.length + 1)
        .replaceAll('\\', '/'),
    ),
].sort()

// Source content and dependency resolution identify an engine, independently
// of unrelated commits and of the catalog installed beside it.
export function identity(
  read: (name: string) => Buffer = (name) => readFileSync(join(translation, name)),
) {
  const hash = createHash('sha256')
  for (const file of files) {
    const bytes = read(file)
    hash.update(JSON.stringify([file, bytes.byteLength]) + '\n').update(bytes)
  }
  return hash.digest('hex')
}
if (import.meta.main) {
  writeFileSync(join(root, 'cloud/build.json'), JSON.stringify({ engine: identity() }) + '\n')
}
