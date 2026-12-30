import { expect, test, type Page } from "@playwright/test";

const run = Date.now().toString(36);
const shot = (page: Page, name: string) => page.screenshot({ path: `../docs/screenshots/${name}.png`, fullPage: true });
const nav = (page: Page, name: string) => page.getByRole("navigation").getByRole("link", { name }).click();
const heading = (page: Page, name: string) => expect(page.getByRole("heading", { level: 1, name })).toBeVisible();

async function inject(page: Page, fault: string, target: string) {
  await nav(page, "Command Center");
  await page.getByRole("button", { name: "Clear all" }).click();
  await expect(page.getByText(/^All faults cleared/)).toBeVisible();
  await page.locator("label", { hasText: "Fault" }).getByRole("combobox").selectOption(fault);
  await page.locator("label", { hasText: "Target" }).getByRole("combobox").selectOption(target);
  await page.locator("label", { hasText: "Duration" }).getByRole("combobox").selectOption("300");
  await page.getByRole("button", { name: "Inject fault" }).click();
}

test("outage to recovery, sandboxed code fix, and every intelligence page", async ({ page }) => {
  test.setTimeout(420_000);
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));

  await page.goto("/register");
  await page.getByLabel("Organization name").fill("Platform Ops");
  await page.getByLabel("Your name").fill("Pat Operator");
  await page.getByLabel("Work email").fill(`platform-${run}@example.com`);
  await page.getByLabel("Password").fill("Correct-horse-42");
  await page.getByRole("button", { name: "Create organization" }).click();
  await nav(page, "Command Center");
  await page.getByRole("button", { name: "Connect simulator" }).click();
  await expect(page.getByText("Live", { exact: true })).toBeVisible({ timeout: 15_000 });
  await expect(page.locator(".react-flow__node").filter({ hasText: "PostgreSQL Database" })).toContainText("Healthy", { timeout: 30_000 });
  await page.waitForTimeout(20_000); // a baseline for detection and forecasting

  // Scenario 1: database outage → incident → agents → human approval → recovery.
  await inject(page, "unavailable", "postgres");
  await nav(page, "Incidents");
  await heading(page, "Incident Management");
  const first = page.getByRole("listitem").getByRole("button").first();
  await expect(first).toBeVisible({ timeout: 45_000 });
  await first.click();
  await page.getByRole("link", { name: "Open in War Room" }).click();
  await heading(page, "AI War Room");
  await page.getByRole("button", { name: "Approve and execute" }).first().click({ timeout: 60_000 });
  await expect(page.getByText("Hypotheses")).toBeVisible();
  await expect(page.getByRole("button", { name: "Challenge" }).first()).toBeVisible({ timeout: 90_000 });
  await page.getByLabel("Follow-up question").fill("What does the runbook say about a database outage?");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByText(/^Q: What does the runbook/)).toBeVisible();
  await shot(page, "war-room");
  await nav(page, "Incidents");
  await shot(page, "incidents");

  // Scenario 4: a release with a deliberate bug is reproduced, patched and tested in the sandbox.
  await inject(page, "bad_release", "payment-service");
  await nav(page, "Remediation Lab");
  await heading(page, "Remediation Lab");
  await expect(page.getByText(/before \d+\/8 · after 8\/8/).first()).toBeVisible({ timeout: 120_000 });
  await page.getByRole("button", { name: "Approve and execute" }).click({ timeout: 60_000 });
  await expect(page.getByText(/^Deployed as release/)).toBeVisible({ timeout: 60_000 });
  await shot(page, "remediation-lab");

  // Scenario 3: simulated sign-in attack.
  await inject(page, "suspicious_logins", "auth-service");
  await nav(page, "Cyber Defense");
  await heading(page, "Cyber Defense");
  await expect(page.getByText(/MITRE T/).first()).toBeVisible({ timeout: 60_000 });
  await shot(page, "cyber-defense");
  for (const tab of ["vulnerabilities", "attack surface", "owasp", "access"]) await page.getByRole("tab", { name: tab }).click();
  await expect(page.getByRole("cell", { name: "security:read" })).toBeVisible();

  // Scenario 5: a traffic surge in the digital twin.
  await nav(page, "Digital Twin");
  await heading(page, "Digital Twin");
  await page.locator("label", { hasText: "Scenario" }).first().getByRole("combobox").selectOption("traffic");
  await page.getByRole("button", { name: "Simulate" }).click();
  await expect(page.getByText("recommended", { exact: true })).toBeVisible();
  await shot(page, "digital-twin");

  await nav(page, "Predictive Intelligence");
  await heading(page, "Predictive Intelligence");
  await expect(page.getByText(/SHA-256/)).toBeVisible();
  await shot(page, "predictive");

  await nav(page, "Knowledge Graph");
  await page.getByLabel("Search knowledge").fill("database outage recovery");
  await page.getByRole("button", { name: "Search" }).click();
  await expect(page.getByText(/^\[1\]/)).toBeVisible();
  await page.getByText(/^\[1\]/).click();
  await shot(page, "knowledge-graph");

  await nav(page, "Agent Observatory");
  await expect(page.getByRole("cell", { name: "query_metrics" }).first()).toBeVisible();
  await shot(page, "agent-observatory");

  await nav(page, "AI Governance");
  await expect(page.getByText("Evaluation of agent runs")).toBeVisible();
  await shot(page, "ai-governance");

  await nav(page, "Integrations");
  await page.getByLabel("Token name").fill("e2e client");
  await page.getByRole("button", { name: "Create token" }).click();
  await expect(page.getByText("Copy this token now")).toBeVisible();
  await page.getByRole("button", { name: "Hide" }).click();
  await page.getByRole("button", { name: "Revoke" }).click();
  await expect(page.getByText("revoked", { exact: true })).toBeVisible();
  await shot(page, "integrations");

  // No page scrolls sideways on a phone.
  await page.setViewportSize({ width: 390, height: 844 });
  for (const path of ["incidents", "war-room", "predictive", "security", "remediation", "knowledge", "digital-twin", "agents", "governance", "integrations"]) {
    await page.goto(`/${path}`);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await page.waitForTimeout(800);
    expect.soft(await page.evaluate(() => document.documentElement.scrollWidth), path).toBeLessThanOrEqual(390);
  }
  expect(errors).toEqual([]);

  const token = await page.evaluate(async () => (await (await fetch("/api/v1/auth/refresh", { method: "POST" })).json()).access_token);
  const headers = { Authorization: `Bearer ${token}` };
  await page.request.delete("/api/v1/simulation/faults", { headers });
  expect((await page.request.delete("/api/v1/simulation/connect", { headers })).status()).toBe(204);
});
