import { defineConfig } from '@playwright/test'
import { existsSync } from 'node:fs'
export default defineConfig({
  testDir: 'tests/e2e',
  timeout: 90000,
  expect: { timeout: 20000 },
  workers: 2,
  use: {
    baseURL: 'http://127.0.0.1:3100',
    viewport: { width: 1366, height: 768 },
    launchOptions: {
      executablePath:
        process.env.CHROMIUM_PATH || (existsSync('/usr/bin/chromium') ? '/usr/bin/chromium' : undefined),
    },
  },
  webServer: {
    command: 'python -m uvicorn server.main:app --host 127.0.0.1 --port 3100 --no-access-log --no-proxy-headers',
    env: { STROYSVOD_DB: process.env.BIS_E2E_DB || '.data/e2e.sqlite3' },
    url: 'http://127.0.0.1:3100',
  },
})
