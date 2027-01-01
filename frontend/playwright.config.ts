import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './e2e',
  workers: 1,
  // Separate temporary backends keep suites independent of each other's login window.
  projects: [
    { name: 'reports', testMatch: '**/reports.spec.ts' },
    { name: 'workbench', testIgnore: '**/reports.spec.ts' },
  ],
  retries: 0,
  timeout: 45_000,
  expect: { timeout: 12_000 },
  use: {
    browserName: 'chromium',
    channel: process.platform === 'win32' ? 'msedge' : undefined,
    locale: 'zh-CN',
    viewport: { width: 1440, height: 900 },
    screenshot: 'only-on-failure',
  },
})
