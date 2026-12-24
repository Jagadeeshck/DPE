import { expect, test } from "@playwright/test";
import { api, apiOk, control, resetBackend } from "../../lib/api";
import { signInToken, spaGo } from "../../lib/console";

// Flow 3 (real backend): incident, remediation, plan, normal approval, apply, then the incident clears.
// The console lists the incident and its proposals. Selecting a proposal has no console control, so it uses the API.
test("incident to remediation to normal approval to apply, then cleared", async ({ page, request }) => {
  await resetBackend(request);
  const seed = await control<{ incident: string; env: string }>(request, "/seed/incident", { tenant: "a" });

  await page.goto("/");
  await signInToken(page, "a-approver");
  await page.getByRole("link", { name: "Incidents" }).click();
  await expect(page.getByRole("row", { name: /Broker saturated.*open/ })).toBeVisible();
  await page.getByRole("link", { name: "Broker saturated" }).click();
  await expect(page.getByRole("heading", { name: "Broker saturated" })).toBeVisible();
  await expect(page.getByText(/Agents propose changes only/)).toBeVisible();

  const proposals = await apiOk<{ remediation_id: string }[]>(request, "a-admin", "POST", `/v1/incidents/${seed.incident}/remediations`);
  expect(proposals.length).toBeGreaterThan(0);
  const selected = await apiOk<{ run: { id: string }; blueprint: { version: number } }>(
    request,
    "a-admin",
    "POST",
    `/v1/incidents/${seed.incident}/remediations/${proposals[0].remediation_id}/select`,
  );
  const planRun = selected.run.id;

  // Nothing is applied without the normal approval.
  const body = { plan_run_id: planRun, blueprint_version: selected.blueprint.version };
  expect((await api(request, "a-admin", "POST", "/v1/deployments/apply", body)).status()).toBe(409);
  await apiOk(request, "a-approver", "POST", `/v1/deployments/${planRun}/approve`, {});
  const apply = await apiOk<{ id: string }>(request, "a-admin", "POST", "/v1/deployments/apply", body);

  await spaGo(page, `/runs/${apply.id}`);
  await expect(page.getByText(`Run ${apply.id}: apply`)).toContainText(/succeeded|running/);

  await expect
    .poll(async () => (await apiOk<{ status: string }>(request, "a-admin", "GET", `/v1/deployments/${apply.id}`)).status)
    .toBe("succeeded");

  // The service recovers and the incident clears through the clearance check.
  await control(request, "/health", { resource_id: "res-1", state: "healthy" });
  await control(request, "/clock/advance", { minutes: 30 });
  const cleared = await apiOk<{ status: string; incident: { state: string } }>(
    request,
    "a-admin",
    "POST",
    `/v1/incidents/${seed.incident}/evaluate-clearance`,
  );
  expect(cleared.status).toBe("cleared");
  expect(cleared.incident.state).toBe("cleared");
  await spaGo(page, "/incidents");
  await expect(page.getByRole("row", { name: /Broker saturated.*cleared/ })).toBeVisible();
});
