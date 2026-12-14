import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

const RUN = "#/investigations/demo-maya-001";
const VIEWS = ["", "/architecture", "/observability", "/governance"];
const ANSWER = "Send Maya the revised pricing sheet by Tuesday, December 15.";

const noOverflow = (page: Page) =>
  expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth))
    .toBeLessThanOrEqual(0);

for (const width of [390, 768, 1440]) {
  test(`all four views fit and pass accessibility checks at ${width}px`, async ({ page }) => {
    const problems: string[] = [];
    page.on("console", (m) => m.type() === "error" && problems.push(m.text()));
    page.on("pageerror", (e) => problems.push(e.message));
    await page.setViewportSize({ width, height: 900 });
    for (const [id, label] of [
      ["demo-maya-001", "Simulated"],
      ["recorded-maya-001", "Recorded"],
    ] as const) {
      for (const view of VIEWS) {
        await page.goto(RUN.replace("demo-maya-001", id) + view);
        await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
        await expect(page.locator(".context code")).toHaveText(id);
        await expect(page.getByText(label, { exact: true })).toBeVisible();
        await noOverflow(page);
        const { violations } = await new AxeBuilder({ page }).analyze();
        expect(violations.map((v) => `${v.id}: ${v.nodes[0]?.target}`)).toEqual([]);
      }
    }
    expect(problems).toEqual([]);
  });
}

test("the replay only ever loads its own static files", async ({ page }) => {
  const outside: string[] = [];
  page.on("request", (r) => {
    const { pathname, hostname } = new URL(r.url());
    if (hostname !== "localhost" || !/^\/demo\/(assets\/.*)?$/.test(pathname)) outside.push(r.url());
  });
  await page.goto("");
  await page.getByRole("button", { name: "Run investigation" }).click();
  await page.getByRole("link", { name: "Governance" }).click();
  await page.getByRole("button", { name: "Try a cross-mailbox read" }).click();
  await expect(page.locator(".verdict")).toHaveText("Denied 0 messages returned.");
  expect(outside.filter((u) => !u.startsWith("data:"))).toEqual([]);
});

test("a citation opens its message and focus returns to the citation", async ({ page }) => {
  await page.goto(RUN);
  await expect(page.getByRole("heading", { name: ANSWER })).toBeVisible();
  const cite = page.getByRole("button", { name: "Message 3" });
  await cite.focus();
  await page.keyboard.press("Enter");
  const message = page.locator('[data-message="maya-03"]');
  await expect(message).toBeFocused();
  await expect(message).toContainText("Our review moved up");
  await page.keyboard.press("Escape");
  await expect(cite).toBeFocused();
});

test("running plays the request and ends on the answer", async ({ page }) => {
  await page.clock.install();
  await page.goto("");
  await page.getByRole("radio", { name: "What is Maya still waiting on?" }).check({ force: true });
  await page.getByRole("button", { name: "Run investigation" }).click();
  await expect(page).toHaveURL(/demo-maya-002\/architecture/);
  const inspector = page.getByRole("region", { name: "Selected step" });
  await expect(inspector).toContainText("Step 1 of 12");
  await page.clock.runFor(1000);
  await expect(inspector).toContainText("Step 2 of 12");
  await page.getByRole("button", { name: "Pause" }).click();
  await page.clock.runFor(5000);
  await expect(inspector).toContainText("Step 2 of 12");
  await page.getByRole("button", { name: "Next step" }).click();
  await expect(inspector).toContainText("Step 3 of 12");
  await page.getByRole("button", { name: "Play" }).click();
  await page.clock.runFor(12_000);
  await expect(inspector).toContainText(ANSWER);
});

test("reduced motion shows the full path without playing it", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("");
  await page.getByRole("button", { name: "Run investigation" }).click();
  await expect(page.getByRole("region", { name: "Selected step" })).toContainText("Step 12 of 12");
  await expect(page.locator('[data-state="future"]')).toHaveCount(0);
});

test("a span links to the same step on the map and back", async ({ page }) => {
  await page.goto(`${RUN}/observability`);
  await page.getByRole("button", { name: /Mailbox/ }).click();
  await page.getByRole("link", { name: "Show it in the journey" }).click();
  await expect(page.locator('[aria-current="step"]')).toContainText("Mailbox");
  await page.getByRole("link", { name: "Find it in the trace" }).click();
  await expect(page.locator("li.open")).toContainText("Mailbox");
});

test("the selected request survives every view, reload and the back button", async ({ page }) => {
  await page.goto("#/threads/leo");
  for (const name of ["Architecture", "Observability", "Governance"]) {
    await page.getByRole("link", { name, exact: true }).click();
    await expect(page.locator(".context code")).toHaveText("demo-leo-001");
  }
  await page.reload();
  await expect(page.locator(".context code")).toHaveText("demo-leo-001");
  await page.goBack();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Request trace");
});

test("phones go from list to detail and back, keeping the search", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 700 });
  await page.goto("");
  await page.getByRole("searchbox").fill("sara");
  await page.getByRole("link", { name: /Sara Kim/ }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Send Sara two workshop dates.");
  await expect(page.getByText("Not stated")).toBeVisible();
  await page.getByRole("link", { name: "← Inbox" }).click();
  await expect(page.getByRole("searchbox")).toHaveValue("sara");
  await page.getByRole("searchbox").fill("zzz");
  await expect(page.getByText("No threads match “zzz”.")).toBeVisible();
});

test("an unknown request ID explains itself", async ({ page }) => {
  await page.goto("#/investigations/nope-nope/observability");
  await expect(page.getByRole("heading", { name: "Can’t open this investigation" })).toBeVisible();
});

test("uncertain and resolved threads don’t invent a task", async ({ page }) => {
  await page.goto("#/threads/nina");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("It’s unclear who owns this.");
  await page.goto("#/threads/alex");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("You don’t owe Alex anything.");
});
