import type { Point, PageLayout } from './page-layout.ts'
import type { PdfKind } from '../../../contracts/position.ts'
import type { Task } from '../../../contracts/translation.ts'
import { localCore } from '../data/local.ts'

export type Quote = {
  id: number
  page: number
  side: 'source' | 'translation' | 'both'
  text: string
  point: Point | null
}

export type Location = Pick<Quote, 'side' | 'point'>
const encode = new TextEncoder()

function run<T>(op: string, data: object) {
  const core = localCore()
  if (!core) throw Error('Missing local reader')
  return core.scalar<T>({ op }, encode.encode(JSON.stringify(data)))
}

export function excerptFile(
  view: { task: Pick<Task, 'id' | 'source_sha256'>; kind: PdfKind },
  first: number,
  pages: number,
) {
  return {
    kind: view.kind,
    first,
    last: first + pages - 1,
    sha256: view.task.source_sha256,
    task: view.kind === 'original' ? undefined : view.task.id,
  }
}

type File = ReturnType<typeof excerptFile>

export function passage(
  file: File,
  page: number,
  content: Location & { text: string },
  edition: string,
  english: boolean,
) {
  return run<string>('pdf_passage', { file, page, ...content, edition, english })
}

export function excerpts(file: File, note: string) {
  return run<Quote[]>('pdf_excerpts', { files: [file], note })
}

// A screen midpoint can be in a different column after reflow. Invert each
// printed fragment separately, then measure the bounds in page coordinates.
export function printedLocation(
  ranges: Range[],
  surface: HTMLElement,
  layout: PageLayout,
  kind: PdfKind,
): Location | undefined {
  const box = surface.getBoundingClientRect()
  let left = 1,
    right = 0,
    top = 1,
    bottom = 0
  for (const range of ranges) {
    for (const rect of range.getClientRects()) {
      if (!rect.width || !rect.height) continue
      const start = layout.onPage({ x: rect.left - box.left, y: rect.top - box.top })
      const end = layout.onPage({ x: rect.right - box.left, y: rect.bottom - box.top })
      left = Math.min(left, start.x, end.x)
      right = Math.max(right, start.x, end.x)
      top = Math.min(top, start.y, end.y)
      bottom = Math.max(bottom, start.y, end.y)
    }
  }
  if (left >= right || top >= bottom) return
  const spread = kind === 'bilingual'
  if (spread && left < 0.5 && right > 0.5) return { side: 'both', point: null }
  const side = kind === 'original' || (spread && right <= 0.5) ? 'source' : 'translation'
  return {
    side,
    point: {
      x: spread ? left + right - (side === 'translation' ? 1 : 0) : (left + right) / 2,
      y: (top + bottom) / 2,
    },
  }
}

export function uniqueHit(point: Point | null, matches: Point[]) {
  return run<number>('pdf_excerpt_hit', { point, matches })
}
