import { expect, test } from "@playwright/test";

const run = Date.now().toString(36);

test("live outage: inject, watch it cascade over the websocket, recover", async ({ page }) => {
  test.setTimeout(150_000);
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const frames: string[] = [];
  page.on("websocket", (socket) => socket.on("framereceived", (f) => frames.push(String(f.payload))));

  await page.goto("/register");
  await page.getByLabel("Organization name").fill("Live Ops");
  await page.getByLabel("Your name").fill("Lee Operator");
  await page.getByLabel("Work email").fill(`ops-${run}@example.com`);
  await page.getByLabel("Password").fill("Correct-horse-42");
  await page.getByRole("button", { name: "Create organization" }).click();
  await page.getByRole("link", { name: "Command Center" }).click();

  await page.getByRole("button", { name: "Connect simulator" }).click();
  await expect(page.getByText("Live", { exact: true })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText("Simulated environment")).toBeVisible();
  await page.getByRole("button", { name: "Clear all" }).click();

  const postgres = page.locator(".react-flow__node").filter({ hasText: "PostgreSQL Database" });
  await expect(postgres).toContainText("Healthy", { timeout: 30_000 });

  await page.getByRole("combobox").filter({ hasText: "Service unavailable" }).selectOption("unavailable");
  await page.locator("label", { hasText: "Target" }).getByRole("combobox").selectOption("postgres");
  await page.getByRole("button", { name: "Inject fault" }).click();
  await expect(postgres).toContainText("Down", { timeout: 20_000 });
  await expect(page.locator(".react-flow__node").filter({ hasText: "User Service" })).toContainText("Degraded", { timeout: 20_000 });
  await expect(page.locator(".react-flow__node").filter({ hasText: "Notification Service" })).toContainText("Healthy");
  await expect(page.getByText("PostgreSQL Database is down").first()).toBeVisible();
  expect(frames.some((f) => f.includes('"type": "tick"'))).toBe(true);
  await page.waitForTimeout(6000); // let a few charts and heatmap cells fill in
  await page.screenshot({ path: "../docs/screenshots/command-center-outage.png", fullPage: true });

  await page.locator(".react-flow__node").filter({ hasText: "User Service" }).click();
  await expect(page).toHaveURL(/infrastructure\?service=user-service/);
  await page.getByRole("checkbox", { name: "Failed only" }).check();
  await page.getByRole("button", { name: /failed/ }).first().click();
  await expect(page.getByText(/^Trace /)).toBeVisible();
  await expect(page.getByText("PostgreSQL Database").first()).toBeVisible();
  await page.screenshot({ path: "../docs/screenshots/infrastructure-map.png", fullPage: true });

  await page.getByRole("link", { name: "Command Center" }).click();
  await page.getByRole("button", { name: "Clear all" }).click();
  await expect(postgres).toContainText("Healthy", { timeout: 60_000 });
  await expect(page.getByText("PostgreSQL Database is healthy again").first()).toBeVisible();

  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  expect(errors).toEqual([]);

  // Release the shared simulator for the next run.
  const token = await page.evaluate(async () => (await (await fetch("/api/v1/auth/refresh", { method: "POST" })).json()).access_token);
  const released = await page.request.delete("/api/v1/simulation/connect", { headers: { Authorization: `Bearer ${token}` } });
  expect(released.status()).toBe(204);
});
