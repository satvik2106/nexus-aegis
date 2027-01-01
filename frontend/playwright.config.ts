import { defineConfig } from "@playwright/test";

// Runs against the composed stack: `docker compose up -d --wait` first.
export default defineConfig({
  testDir: "e2e",
  globalSetup: "./e2e/global-setup.ts",
  timeout: 60_000,
  // The specs share one simulated environment, which only one organization can hold at a time.
  workers: 1,
  // On CI, also report each failure as an annotation on the run page.
  reporter: process.env.CI ? [["list"], ["github"]] : "list",
  expect: { timeout: 10_000 },
  use: { baseURL: process.env.WEB_URL ?? "http://localhost:3000", viewport: { width: 1360, height: 850 }, trace: "retain-on-failure" },
});
