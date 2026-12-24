import { expect, test } from "@playwright/test";
import { signInDemo, spaGo } from "../../lib/console";

// Flow 2 (mock console): production promotion waits on approvals and a ServiceNow ticket.
test("promotion to production is gated until a ServiceNow ticket is linked", async ({ page }) => {
  await page.goto("/");
  await signInDemo(page, "approver");
  await page.getByRole("link", { name: "Governance" }).click();
  await expect(page.getByRole("heading", { name: /Governance|Profiles/i }).first()).toBeVisible();

  await spaGo(page, "/governance/change-requests/cr-1");
  await expect(page.getByRole("heading", { name: "Change request cr-1" })).toBeVisible();
  await expect(page.getByText("No ticket yet")).toBeVisible();
  const unmet = page.getByRole("list").filter({ hasText: "ticket:" });
  await expect(unmet).toContainText("ticket: A valid change ticket is required");
  await expect(unmet).toContainText("approvals: More approvals are needed");

  await page.getByRole("button", { name: "Create or attach ServiceNow ticket" }).click();
  await expect(page.getByText(/Ticket CHG\d+ is linked to cr-1/)).toBeVisible();
  await expect(page.getByText("CHG0010099", { exact: true })).toBeVisible();
  await expect(page.getByText(/ticket: A valid change ticket is required/)).toHaveCount(0);
  // Approvals are still missing, so the change is still gated.
  await expect(page.getByText(/approvals: More approvals are needed/)).toBeVisible();
});

test("break-glass needs a reason and is recorded", async ({ page }) => {
  await page.goto("/");
  await signInDemo(page, "approver");
  await spaGo(page, "/governance/change-requests/cr-1");
  await page.getByRole("button", { name: "Break-glass" }).click();
  await page.getByRole("button", { name: "Confirm break-glass" }).click();
  await expect(page.getByText("A reason is required for break-glass.")).toBeVisible();
  await page.getByLabel("Reason").fill("Customer outage, approver unreachable");
  await page.getByRole("button", { name: "Confirm break-glass" }).click();
  await expect(page.getByText(/Break-glass recorded for cr-1/)).toBeVisible();
  await expect(page.getByText("break-glass", { exact: true })).toBeVisible();
});
