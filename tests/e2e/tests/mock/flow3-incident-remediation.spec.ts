import { expect, test } from "@playwright/test";
import { signInDemo } from "../../lib/console";

// Flow 3 (mock console): incident, remediation proposal, change request, then the normal approval.
test("an incident remediation goes through a change request and a normal approval", async ({ page }) => {
  await page.goto("/");
  await signInDemo(page, "approver");
  await page.getByRole("link", { name: "Incidents" }).click();
  await expect(page.getByRole("row", { name: /orders-stream consumer lag.*cleared/ })).toBeVisible();
  await page.getByRole("link", { name: "search-prod cluster red" }).click();

  await expect(page.getByRole("heading", { name: "search-prod cluster red" })).toBeVisible();
  await expect(page.getByText(/Agents propose changes only/)).toBeVisible();
  await expect(page.getByText("Cluster status is red because a data node left the cluster.")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Add one data node to search-prod" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "components.search.node_count" })).toBeVisible();

  await page.getByRole("button", { name: "Create change request" }).click();
  const link = page.getByRole("link", { name: /Open change request cr-/ });
  await expect(link).toBeVisible();
  await link.click();
  await expect(page.getByRole("heading", { name: /Change request cr-/ })).toBeVisible();

  // The change still needs the normal approval of the plan run.
  await page.getByRole("link", { name: "Approvals" }).click();
  await page.getByRole("button", { name: "Approve run-seed" }).click();
  await expect(page.getByText("Run run-seed approved.")).toBeVisible();
});
