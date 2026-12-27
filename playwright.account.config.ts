import { defineConfig } from "@playwright/test";
import { existsSync } from "node:fs";
if (
  process.env.BIS_AUTH_MODE !== "account" ||
  !process.env.STROYSVOD_DB ||
  process.env.BIS_ACCOUNT_E2E !== "isolated"
) {
  throw new Error(
    "Use scripts/test_account_browser.py (isolated synthetic DB only)",
  );
}
export default defineConfig({
  testDir: "tests/account-e2e",
  workers: 1,
  timeout: 90000,
  expect: { timeout: 20000 },
  use: {
    baseURL: "http://127.0.0.1:3101",
    viewport: { width: 1366, height: 768 },
    trace: "off",
    screenshot: "off",
    video: "off",
    launchOptions: {
      executablePath:
        process.env.CHROMIUM_PATH ||
        (existsSync("/usr/bin/chromium") ? "/usr/bin/chromium" : undefined),
    },
  },
  webServer: {
    command:
      "python -m uvicorn server.main:app --host 127.0.0.1 --port 3101 --no-access-log --no-proxy-headers",
    url: "http://127.0.0.1:3101",
    reuseExistingServer: false,
  },
});
