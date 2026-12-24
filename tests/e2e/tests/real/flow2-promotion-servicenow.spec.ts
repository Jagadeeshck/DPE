import { expect, test } from "@playwright/test";
import { api, apiOk, control, resetBackend } from "../../lib/api";
import { signInToken, spaGo } from "../../lib/console";

interface Planned {
  blueprint: { version: number };
  run: { id: string };
}

// Flow 2 (real backend): promotion dev -> prod with the ServiceNow gate. Plan and approve go through the REST API
// (see flow 1). The change request page is driven in the browser.
test("production apply waits for the predecessor and a valid ServiceNow ticket", async ({ page, request }) => {
  await resetBackend(request);
  await control(request, "/servicenow/integration", { tenant: "a" });
  const ids = await control<{ project: string; dev: string; prod: string }>(request, "/seed/project", { tenant: "a" });
  await apiOk(request, "a-admin", "PUT", `/v1/projects/${ids.project}/promotion-path`, {
    ordered_environment_ids: [ids.dev, ids.prod],
  });
  const dev = await control<Planned>(request, "/seed/plan", { tenant: "a", project: ids.project, environment: ids.dev });
  const prod = await control<Planned>(request, "/seed/plan", { tenant: "a", project: ids.project, environment: ids.prod });
  await apiOk(request, "a-approver", "POST", `/v1/deployments/${prod.run.id}/approve`, {});
  const cr = await apiOk<{ id: string }>(request, "a-builder", "POST", "/v1/change-requests", {
    environment_id: ids.prod,
    plan_run_id: prod.run.id,
    blueprint_version: prod.blueprint.version,
  });

  await page.goto("/");
  await signInToken(page, "a-approver");
  await spaGo(page, `/governance/change-requests/${cr.id}`);
  await expect(page.getByRole("heading", { name: `Change request ${cr.id}` })).toBeVisible();
  await expect(page.getByText("No ticket yet")).toBeVisible();
  await expect(page.getByText(/predecessor: The previous environment/)).toBeVisible();
  await expect(page.getByText(/ticket: A valid change ticket is required/)).toBeVisible();

  const applyProd = () =>
    api(request, "a-admin", "POST", "/v1/deployments/apply", {
      plan_run_id: prod.run.id,
      blueprint_version: prod.blueprint.version,
      change_request_id: cr.id,
    });
  expect((await applyProd()).status()).toBe(409);

  // Promote the predecessor first.
  await apiOk(request, "a-approver", "POST", `/v1/deployments/${dev.run.id}/approve`, {});
  await apiOk(request, "a-admin", "POST", "/v1/deployments/apply", {
    plan_run_id: dev.run.id,
    blueprint_version: dev.blueprint.version,
  });

  // Attach a ticket number in the console. ServiceNow does not know it as approved yet, so the gate stays closed.
  await page.getByLabel(/Existing ticket number/).fill("CHG0000001");
  await page.getByRole("button", { name: "Create or attach ServiceNow ticket" }).click();
  await expect(page.getByText(`Ticket CHG0000001 is linked to ${cr.id}.`)).toBeVisible();
  const blocked = await applyProd();
  expect(blocked.status()).toBe(409);
  expect((await blocked.json()).detail.code).toBe("ticket_invalid");

  await control(request, "/servicenow/ticket", { number: "CHG0000001", state: "approved", change_request_id: cr.id });
  const applied = await applyProd();
  expect(applied.status(), await applied.text()).toBe(202);

  // The change request closes with its evidence bundle once the run has finished.
  await expect
    .poll(async () => (await api(request, "a-admin", "GET", `/v1/change-requests/${cr.id}/evidence`)).status(), {
      timeout: 30_000,
    })
    .toBe(200);
  await spaGo(page, "/governance/change-requests");
  await spaGo(page, `/governance/change-requests/${cr.id}`);
  await expect(page.getByText(/Checksum: /)).toBeVisible();
  await expect(page.getByText("CHG0000001").first()).toBeVisible();
});
