import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

async function signIn(page: Page, who = "Inbox A, operator") {
  await page.goto("");
  await page.getByRole("link", { name: who }).click();
  await expect(page.getByRole("heading", { name: "Inbox" })).toBeVisible();
}

async function run(page: Page, thread: string) {
  await page.goto(`#/threads/${thread}`);
  await page.getByRole("button", { name: "Run investigation" }).click();
  await expect(page).toHaveURL(/\/architecture/);
  await expect(page.getByRole("region", { name: "Selected step" })).toBeVisible({ timeout: 15_000 });
}

test("a real request runs through the API and links all four views", async ({ page }) => {
  await signIn(page);
  await expect(page.getByText("Local test", { exact: true })).toBeVisible();
  await run(page, "leo");
  const id = await page.locator(".context code").textContent();
  expect(id).toMatch(/^TI-[0-9A-F]{6}$/);
  await page.getByRole("link", { name: "Workspace", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(
    "Send Leo the usage report by Thursday, December 17.",
  );
  await page.getByRole("link", { name: "Observability", exact: true }).click();
  await expect(page.getByText(/^The slowest step was/)).toBeVisible();
  await page.getByRole("link", { name: "Governance", exact: true }).click();
  await page.getByRole("button", { name: "Try a cross-mailbox read" }).click();
  await expect(page.locator(".audit li")).toHaveCount(3);
  await expect(page.locator(".audit li").last()).toContainText("Denied");
  await expect(page.locator(".audit li").last()).toContainText(`linked to ${id}`);
  await expect(page.locator(".context code")).toHaveText(id ?? "");
  const { violations } = await new AxeBuilder({ page }).analyze();
  expect(violations.map((v) => v.id)).toEqual([]);
});

test("leaving while a run is pending never shows its answer elsewhere", async ({ page }) => {
  await signIn(page);
  await page.goto("#/threads/owen");
  await page.route("**/api/investigations", async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 600));
    await route.continue();
  });
  await page.getByRole("button", { name: "Run investigation" }).click();
  await page.getByRole("link", { name: /Nina Patel/ }).click();
  await page.waitForTimeout(2500);
  await expect(page).toHaveURL(/threads\/nina/);
  await expect(page.locator(".subject")).toContainText("Launch checklist");
  await expect(page.getByText("You don’t owe Owen anything.")).toHaveCount(0);
  await page.getByRole("link", { name: /Owen Ellis/ }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("You don’t owe Owen anything.");
});

test("failures stay failures", async ({ page }) => {
  await signIn(page);
  await page.route("**/api/investigations", (route) =>
    route.fulfill({ status: 429, json: { detail: "too_many_investigations" } }),
  );
  await page.goto("#/threads/sara");
  await page.getByRole("button", { name: "Run investigation" }).click();
  await expect(page.getByRole("alert")).toContainText("Too many investigations are running.");
  await page.unroute("**/api/investigations");
  await page.route("**/api/threads/sara", async (route) => {
    const reply = await route.fetch();
    const body = await reply.json();
    body.latest = {
      request_id: "11111111-1111-4111-8111-111111111111",
      thread_id: "sara",
      question: "What do I owe Sara, and when?",
      mode: "live",
      snapshot: "synthetic-v1",
      status: "unknown_outcome",
      accepted_at: 0,
      completed_at: 1,
      answer: null,
      error_code: "connection_lost",
    };
    await route.fulfill({ json: body });
  });
  await page.reload();
  await expect(page.getByRole("heading", { name: "No answer for this run" })).toBeVisible();
  await expect(page.getByText(/separately billed request/)).toBeVisible();
});

test("delayed telemetry is shown as pending, then confirmed, without a new run", async ({ page }) => {
  await signIn(page);
  await run(page, "maya");
  let matched = 3;
  let submissions = 0;
  page.on("request", (r) => {
    if (r.method() === "POST") submissions += 1;
  });
  await page.route("**/trace", async (route) => {
    const body = await (await route.fetch()).json();
    body.cloudwatch = { state: matched === 9 ? "confirmed" : "pending", expected: 9, matched };
    await route.fulfill({ json: body });
  });
  await page.getByRole("link", { name: "Observability", exact: true }).click();
  await page.reload();
  await expect(page.getByText(/CloudWatch holds 3 of 9 runtime spans/)).toBeVisible();
  matched = 9;
  await page.getByRole("button", { name: "Check again" }).click();
  await expect(page.getByText("CloudWatch holds all 9 runtime spans.")).toBeVisible();
  expect(submissions).toBe(0);
});

test("the second user sees one mailbox and no audit trail", async ({ page }) => {
  await signIn(page, "Inbox B");
  await expect(page.getByRole("link", { name: /River Lane/ })).toBeVisible();
  await expect(page.getByText("Maya Chen")).toHaveCount(0);
  await run(page, "river");
  await page.getByRole("link", { name: "Governance", exact: true }).click();
  await expect(page.getByText(/They need the operator role/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Try a cross-mailbox read" })).toHaveCount(0);
});

test("signing out returns to the identity page", async ({ page }) => {
  await signIn(page);
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Choose a test identity" })).toBeVisible();
});
