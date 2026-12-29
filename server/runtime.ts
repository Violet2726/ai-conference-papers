// The image is built by tools/translation-image.ts. Never run a reader job in the builder.
export const cwd = '/vercel/sandbox'
export const python = [
  '--mount',
  '--pid',
  '--fork',
  '--kill-child',
  '--mount-proc',
  '/usr/bin/setpriv',
  '--reuid=ubuntu',
  '--regid=ubuntu',
  '--clear-groups',
  '--bounding-set=-all',
  '--inh-caps=-all',
  '--ambient-caps=-all',
  '--no-new-privs',
  '/usr/bin/env',
  '-i',
  'HOME=/vercel',
  'LANG=C.UTF-8',
  'PATH=/usr/local/bin:/usr/bin:/bin',
  'PDF_ENABLED=true',
  'ASSETS_DIR=/vercel/.cache/babeldoc',
]
