import { defineConfig } from "@playwright/test";

// E2E_BASE_URL targets a running site (local dev by default, or a Vercel preview);
// VERCEL_AUTOMATION_BYPASS_SECRET gets past Vercel Authentication on previews.
const bypass = process.env.VERCEL_AUTOMATION_BYPASS_SECRET;

export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["list"]] : "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000",
    extraHTTPHeaders: bypass ? { "x-vercel-protection-bypass": bypass, "x-vercel-set-bypass-cookie": "true" } : {},
    // Local only: reuse an already-downloaded Chromium instead of installing another.
    launchOptions: process.env.PW_CHROMIUM_PATH ? { executablePath: process.env.PW_CHROMIUM_PATH } : {},
    // Traces record request headers, including the bypass secret: never in CI, where they become artifacts.
    trace: process.env.CI ? "off" : "retain-on-failure",
    screenshot: "only-on-failure",
  },
});
