import { defineConfig } from '@playwright/test'
const python = process.platform === 'win32' ? 'python' : 'python3'
const baseURL = process.env.ACP_WEB_ORIGIN || 'http://127.0.0.1:4173'
// Keep the local catalog and service fixtures off HTTP proxies. Firefox on
// Linux otherwise sends even loopback requests through the environment proxy.
const bypass = new Set(['127.0.0.1', 'localhost'])
for (const name of ['no_proxy', 'NO_PROXY']) {
  for (const host of process.env[name]?.split(',') ?? []) if (host.trim()) bypass.add(host.trim())
}
process.env.no_proxy = process.env.NO_PROXY = [...bypass].join(',')
export default defineConfig({
  testDir: './tests',
  testMatch: '**/*.spec.ts',
  // Exclude integration modules before Playwright imports their server
  // dependencies. A static reader run has no cloud image or test database.
  testIgnore: [
    ...(process.env.ACP_TEST_DATABASE_URL && process.env.VITE_ACCOUNTS === '1'
      ? []
      : ['**/account.spec.ts']),
    ...(process.env.ACP_TEST_SERVICE ? [] : ['**/translation.spec.ts']),
  ],
  workers: 3,
  fullyParallel: false,
  timeout: 120000,
  expect: { timeout: 10000 },
  reporter: process.env.CI ? 'github' : 'line',
  webServer: {
    command: python + ' -B tools/serve.py --port ' + new URL(baseURL).port,
    url: baseURL,
    reuseExistingServer: false,
    timeout: 90000,
  },
  use: {
    baseURL,
    locale: 'zh-CN',
    viewport: { width: 1440, height: 900 },
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: ['chromium', 'firefox', 'webkit'].map((name) => ({
    name,
    use: { browserName: name as 'chromium' | 'firefox' | 'webkit' },
  })),
})
