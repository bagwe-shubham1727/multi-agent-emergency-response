import { expect, test } from "@playwright/test";

// Smoke tests against a deployed (or locally running) site with real data behind it.
const REPLAY = "/runs/surge-full-llm-assist-gpt-4.1-mini-s1004-r0";

test("overview runs the simulator live", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Six agents dispatch one city’s ambulances.");
  await page.getByRole("button", { name: "Run", exact: true }).click();
  const survival = page.locator(".run-panel dd").first();
  await expect(survival).toHaveText(/^\d\.\d{3}$/, { timeout: 30_000 });
  await expect(page.locator(".run-panel__foot")).toContainText("surge-full-offline-s7380-r0");
});

test("explorer filters through the URL", async ({ page }) => {
  await page.goto("/runs?backend=llm-assist-gpt-4.1-mini");
  await expect(page.locator(".filters__count")).toHaveText(/^\d+ runs$/);
  await page.getByLabel("Scenario").selectOption("surge");
  await expect(page).toHaveURL(/scenario=surge/);
  await expect(page.locator(".filters__count")).toHaveText(/^[1-9]\d* runs$/);
});

test("replay scrubs through a recorded run", async ({ page }) => {
  await page.goto(REPLAY);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("surge-full-llm-assist-gpt-4.1-mini-s1004-r0");
  const slider = page.getByLabel("Simulated minute");
  await expect(slider).toBeVisible({ timeout: 30_000 });
  await slider.fill("75");
  await expect(page.locator(".replay__clock")).toHaveText("t 075 / 180 min");
  await expect(page.getByRole("img", { name: /^Minute 75: \d+ open incidents/ })).toBeVisible();
  await expect(page.locator(".replay__trail li").first()).toBeVisible();
});

test("playground reports a rejected key without echoing it", async ({ page }) => {
  // Fails the server's key pattern, so no deploy ever sends a request to OpenAI.
  const key = "sk-e2e-not-a-key";
  await page.goto("/playground");
  await expect(page.getByLabel("Decision")).toBeEnabled({ timeout: 30_000 });
  await page.getByLabel("Your OpenAI API key").fill(key);
  await page.getByRole("button", { name: "Ask the agent" }).click();
  const rejected = page.getByRole("alert").filter({ hasText: "does not look like an OpenAI API key" });
  await expect(rejected).toBeVisible({ timeout: 30_000 });
  await expect(page.locator("body")).not.toContainText(key);
});
