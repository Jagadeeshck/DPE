import { expect, test } from "@playwright/test";
import { signInDemo, spaGo } from "../../lib/console";

// Flow 4 (mock console). The mock has one tenant, so cross-tenant isolation is proven in the real-backend suite.
// Here: an id that is not visible to the caller renders as not found and shows no foreign data.
test("an unknown run or request id is shown as unavailable", async ({ page }) => {
  await page.goto("/");
  await signInDemo(page, "admin");
  await expect(page.getByText(/Tenant acme-demo/)).toBeVisible();
  await spaGo(page, "/runs/run-of-another-tenant");
  await expect(page.getByText("Could not load this data.").or(page.getByRole("alert")).first()).toBeVisible();
  await expect(page.getByText("run-seed")).toHaveCount(0);
  await spaGo(page, "/connectors/requests/ar-of-another-tenant");
  await expect(page.getByText("Could not load this request.")).toBeVisible();
});
