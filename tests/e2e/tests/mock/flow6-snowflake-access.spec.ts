import { expect, test } from "@playwright/test";
import { signInDemo, signOut } from "../../lib/console";

// Flow 6 (mock console): access request, approval, grant, revoke. The fake Snowflake is exercised in the real suite.
test("a builder requests access, an approver approves, the grant is listed and then revoked", async ({ page }) => {
  await page.goto("/");
  await signInDemo(page, "builder");
  // The mock numbers new records from one counter that starts at 1, so the first new request would be "ar-1", the id
  // of a seeded request. Creating a plan first moves the counter past the seeded ids (frontend mock limitation).
  await page.getByRole("link", { name: "Build" }).click();
  for (let i = 0; i < 7; i++) await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("button", { name: "Create plan" }).click();
  await expect(page.getByText(/ID: run-/)).toBeVisible();
  await page.getByRole("link", { name: "Connectors" }).click();
  await page.getByRole("link", { name: /Request access/ }).first().click();
  await page.getByLabel("Scope database").fill("SALES");
  await page.getByLabel("Scope schema").fill("PUBLIC");
  await page.getByLabel("Justification").fill("Quarterly reporting");
  await page.getByRole("button", { name: "Create request" }).click();
  await expect(page.getByText(/Nothing has been granted yet/)).toBeVisible();
  await expect(page.getByLabel("Plan preview statements")).toContainText("GRANT SELECT");
  await page.getByRole("link", { name: "Confirm and open the request" }).click();
  const heading = page.getByRole("heading", { name: /^Request ar-\d+$/ });
  await expect(heading).toBeVisible();
  const requestId = (await heading.innerText()).replace("Request ", "");

  await signOut(page);
  await signInDemo(page, "approver");
  await page.getByRole("link", { name: "Connectors" }).click();
  await page.getByRole("link", { name: "Requests" }).first().click();
  await page.getByRole("link", { name: requestId, exact: true }).click();
  await expect(page.getByText("Quarterly reporting")).toBeVisible();
  await page.getByRole("button", { name: "Approve request" }).click();
  await expect(page.getByText(`Request ${requestId} approval recorded.`)).toBeVisible();

  await page.getByRole("link", { name: "Grants" }).first().click();
  const grantRow = page.getByRole("row", { name: /SALES/ });
  await expect(grantRow).toContainText("active");
  await grantRow.getByRole("button", { name: /Revoke gr-/ }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Confirm revoke" }).click();
  await expect(page.getByText(/Grant gr-\d+ revoked\./)).toBeVisible();
  await expect(page.getByRole("row", { name: /SALES/ })).toContainText("revoked");
});
