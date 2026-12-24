import { expect, test } from "@playwright/test";
import { signInDemo, signOut, spaGo } from "../../lib/console";

// Flow 1 (mock console). The console has no apply control today, so apply is covered in the real-backend suite.
test("builder creates a plan, approver approves it, and the run page refreshes", async ({ page }) => {
  await page.clock.install();
  await page.goto("/");
  await signInDemo(page, "builder");

  await page.getByRole("link", { name: "Build" }).click();
  await expect(page.getByRole("heading", { name: "DPE Guided Platform Builder" })).toBeVisible();
  for (let i = 0; i < 7; i++) await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("button", { name: "Create plan" }).click();
  await expect(page.getByText(/ID: run-/)).toBeVisible();
  const runId = (await page.getByText(/ID: run-/).innerText()).match(/run-\d+/)![0];

  // The new run starts queued. The run page refreshes on the tenant interval until it is planned.
  await spaGo(page, `/runs/${runId}`);
  await expect(page.getByRole("heading", { name: "Run status" })).toBeVisible();
  await expect(page.getByText(`Run ${runId}: plan`)).toBeVisible();
  await page.clock.runFor(16_000);
  await expect(page.getByText("planned", { exact: true })).toBeVisible();
  await expect(page.getByLabel("Run logs")).toContainText("Plan completed successfully");

  await signOut(page);
  await signInDemo(page, "approver");
  await page.getByRole("link", { name: "Approvals" }).click();
  await expect(page.getByRole("heading", { name: `Run ${runId}` })).toBeVisible();
  await page.getByRole("button", { name: `Approve ${runId}` }).click();
  await expect(page.getByText(`Run ${runId} approved.`)).toBeVisible();
  await expect(page.getByRole("heading", { name: `Run ${runId}` })).toHaveCount(0);
});

test("a viewer cannot reach the approvals page", async ({ page }) => {
  await page.goto("/");
  await signInDemo(page, "viewer");
  await expect(page.getByRole("link", { name: "Approvals" })).toHaveCount(0);
  await spaGo(page, "/approvals");
  await expect(page.getByRole("heading", { name: "Not permitted" })).toBeVisible();
});
