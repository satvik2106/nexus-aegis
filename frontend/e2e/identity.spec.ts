import { expect, test, type Page } from "@playwright/test";
import { mailedLink } from "./mail";

const run = Date.now().toString(36);
const owner = `owner-${run}@example.com`;
const viewer = `viewer-${run}@example.com`;
const password = "Correct-horse-42";

async function signIn(page: Page, email: string, secret: string) {
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(secret);
  await page.getByRole("button", { name: "Sign in" }).click();
}

test("register, invite, join with limited role, reset password", async ({ page, browser, request }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));

  await page.goto("/users");
  await expect(page).toHaveURL(/\/login$/);
  await page.screenshot({ path: "../docs/screenshots/login.png" });

  await page.getByRole("link", { name: "Create an organization" }).click();
  await page.getByLabel("Organization name").fill("Orbital Systems");
  await page.getByLabel("Your name").fill("Olive Owner");
  await page.getByLabel("Work email").fill(owner);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Create organization" }).click();
  await expect(page.getByRole("heading", { name: "Command Center" })
    .or(page.getByRole("heading", { name: "Connect the local simulated environment" }))).toBeVisible();
  await page.getByRole("link", { name: "User Management" }).click();
  await expect(page.getByRole("heading", { name: "User Management" })).toBeVisible();

  // The session survives a reload through the refresh cookie.
  await page.reload();
  await expect(page.getByRole("cell", { name: owner })).toBeVisible();

  await page.getByLabel("Email").fill(viewer);
  await page.getByRole("button", { name: "Send invitation" }).click();
  await expect(page.getByText("Invitation sent")).toBeVisible();
  await expect(page.getByRole("listitem").filter({ hasText: viewer })).toBeVisible();
  await page.screenshot({ path: "../docs/screenshots/user-management.png", fullPage: true });

  const guest = await (await browser.newContext()).newPage();
  await guest.goto(await mailedLink(request, viewer, "accept-invite"));
  await guest.getByLabel("Your name").fill("Victor Viewer");
  await guest.getByLabel("Choose a password").fill(password);
  await guest.getByRole("button", { name: "Accept invitation" }).click();
  await guest.getByRole("link", { name: "User Management" }).click();
  await expect(guest.getByRole("heading", { name: "User Management" })).toBeVisible();
  await expect(guest.getByText("Invite a member")).toHaveCount(0);
  await guest.getByRole("link", { name: "Settings" }).click();
  await expect(guest.getByText("only admins can change")).toBeVisible();
  await expect(guest.getByText("Audit log")).toHaveCount(0);

  await page.getByRole("link", { name: "Settings" }).click();
  await expect(page.getByRole("cell", { name: "member.joined" })).toBeVisible();
  await page.screenshot({ path: "../docs/screenshots/settings.png", fullPage: true });

  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page).toHaveURL(/\/login$/);
  await page.getByRole("link", { name: "Forgot password?" }).click();
  // The sign-in page also has an "Email" field, so wait for the new page before filling.
  await expect(page.getByRole("heading", { name: "Reset your password" })).toBeVisible();
  await page.getByLabel("Email").fill(owner);
  await page.getByRole("button", { name: "Send reset link" }).click();
  await expect(page.getByRole("status")).toBeVisible();
  await page.goto(await mailedLink(request, owner, "reset-password"));
  await page.getByLabel("New password").fill("Brand-new-pass-7");
  await page.getByRole("button", { name: "Update password" }).click();
  await expect(page.getByText("Password updated")).toBeVisible();
  await page.goto("/login");
  await signIn(page, owner, "Brand-new-pass-7");
  await page.getByRole("link", { name: "User Management" }).click();
  await expect(page.getByRole("heading", { name: "User Management" })).toBeVisible();

  // Narrow screens get a toggle instead of a sidebar, and no horizontal scroll.
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("button", { name: "Toggle navigation" }).click();
  await expect(page.getByRole("link", { name: "Settings" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Command Center" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);

  expect(errors).toEqual([]);
});

test("a client cannot forge its address in the audit log", async ({ request }) => {
  const forged = "203.0.113.99";
  const registered = await request.post("/api/v1/auth/register", {
    headers: { "X-Forwarded-For": forged },
    data: { email: `spoof-${run}@example.com`, password, full_name: "Spoof Check", organization_name: "Spoof" },
  });
  expect(registered.status()).toBe(201);
  const { access_token } = await registered.json();
  const log = await (await request.get("/api/v1/organizations/current/audit-logs", {
    headers: { Authorization: `Bearer ${access_token}` },
  })).json();
  expect(log.items[0].ip_address).toBeTruthy();
  expect(log.items[0].ip_address).not.toBe(forged);
});
