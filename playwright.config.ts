import { defineConfig } from '@playwright/test'
const python = process.platform === 'win32' ? 'python' : 'python3'
const baseURL = process.env.ACP_WEB_ORIGIN || 'http://127.0.0.1:4173'
export default defineConfig({
  testDir: './tests',
  testMatch: '**/*.spec.ts',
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
