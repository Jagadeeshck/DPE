import { expect, test } from "@playwright/test";
import { control, resetBackend } from "../../lib/api";
import { signInToken, spaGo } from "../../lib/console";

// Monitor views against the real API: inventory with health, metrics, logs and traces of one resource, and the
// "arrives with DataObs" state for the views the Elasticsearch backend does not offer.
test("inventory, metrics, logs and traces of a resource", async ({ page, request }) => {
  await resetBackend(request);
  const seed = await control<{ resource: string; name: string }>(request, "/seed/observability", { tenant: "a" });
  await page.goto("/");
  await signInToken(page, "a-viewer");
  await page.getByRole("link", { name: "Monitor", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Monitor" })).toBeVisible();
  const row = page.getByRole("row", { name: new RegExp(`${seed.name}.*compute`) });
  await expect(row).toBeVisible();
  await expect(row).toContainText(/healthy/i);
  await page.getByRole("link", { name: seed.name }).click();
  await expect(page.getByRole("heading", { name: seed.name })).toBeVisible();
  await page.getByRole("tab", { name: "Logs" }).click();
  await expect(page.getByText("e2e disk almost full")).toBeVisible();
  await page.getByRole("tab", { name: "Traces" }).click();
  await expect(page.getByText("trace-e2e-1")).toBeVisible();
  await expect(page.getByText("GET /orders")).toBeVisible();
  await page.getByRole("tab", { name: "Metrics" }).click();
  await expect(page.getByText(/cpu_utilization|no data/i).first()).toBeVisible();
});

test("a tenant without observed resources sees no data, not another tenant's", async ({ page, request }) => {
  await resetBackend(request);
  await control(request, "/seed/observability", { tenant: "a" });
  await page.goto("/");
  await signInToken(page, "b-viewer");
  await page.getByRole("link", { name: "Monitor", exact: true }).click();
  await expect(page.getByText("No resources observed yet.")).toBeVisible();
});

test("quality and lineage arrive with DataObs", async ({ page, request }) => {
  await resetBackend(request);
  await page.goto("/");
  await signInToken(page, "a-viewer");
  await spaGo(page, "/monitor/quality");
  await expect(page.getByText(/Data quality arrives with DataObs/)).toBeVisible();
  await spaGo(page, "/monitor/lineage");
  await expect(page.getByText(/Lineage arrives with DataObs/)).toBeVisible();
});
