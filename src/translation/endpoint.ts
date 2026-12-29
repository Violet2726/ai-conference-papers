// One reviewed Services tree for the image builder and the reader's source link.
export const serviceCommit = 'f4bc3e3d911a30035b92114019381d12ef24d9b0'

// The server repeats this validation. Services additionally pins each connection to a
// public DNS answer, preserves TLS SNI and disallows redirects.
export function apiBase(value: unknown): string | undefined {
  if (
    typeof value !== 'string' ||
    value.length > 512 ||
    !/^https:\/\/[a-z\d.-]+(?::443)?(?:\/[a-z\d._~/-]*)?$/i.test(value) ||
    value.includes('..')
  )
    return
  try {
    const { hostname, pathname, origin } = new URL(value)
    if (
      !/^(?:[a-z\d](?:[a-z\d-]{0,61}[a-z\d])?\.)+[a-z]{2,63}$/.test(hostname) ||
      /\.(?:localhost|local|internal|home\.arpa)$/.test(hostname) ||
      hostname.length > 253 ||
      /\/\.(?:\/|$)/.test(value)
    )
      return
    const path = pathname.replace(/\/+$/, '')
    if (path.includes('//') || /\/(?:chat\/completions|models)$/i.test(path)) return
    return origin + path
  } catch {
    return
  }
}

export type CloudModel = {
  id: string
  base_url: string
  model: string
  reasoning: boolean
  legacy_max_tokens?: boolean
  json_mode?: boolean
}
