import { expect, test } from "@playwright/test";
import { api, apiOk, control, resetBackend } from "../../lib/api";
import { signInToken, spaGo } from "../../lib/console";

interface Seeded {
  project: string;
  dev: string;
  run: string;
}

async function seedTenant(request: Parameters<typeof control>[0], tenant: string): Promise<Seeded> {
  const ids = await control<{ project: string; dev: string }>(request, "/seed/project", { tenant });
  const plan = await control<{ run: { id: string } }>(request, "/seed/plan", { tenant, project: ids.project, environment: ids.dev });
  return { project: ids.project, dev: ids.dev, run: plan.run.id };
}

// Flow 4 (real backend): two tenants. Another tenant's ids look exactly like missing ids, in the API and the console.
test("tenant a cannot read or change tenant b's resources", async ({ page, request }) => {
  const tenants = await resetBackend(request);
  const a = await seedTenant(request, "a");
  const b = await seedTenant(request, "b");

  // API: read, update and delete of b's ids as a all return the same 404 as an id that does not exist.
  const missing = await api(request, "a-admin", "GET", "/v1/deployments/does-not-exist");
  expect(missing.status()).toBe(404);
  for (const [method, path, body] of [
    ["GET", `/v1/deployments/${b.run}`],
    ["GET", `/v1/deployments/${b.run}/logs`],
    ["POST", `/v1/deployments/${b.run}/approve`, {}],
    ["POST", `/v1/deployments/${b.run}/cancel`],
    ["GET", `/v1/projects/${b.project}`],
    ["PUT", `/v1/projects/${b.project}`, { name: "taken over" }],
    ["DELETE", `/v1/projects/${b.project}`],
    ["GET", `/v1/environments/${b.dev}`],
    ["PUT", `/v1/environments/${b.dev}`, { name: "taken over", project_id: b.project }],
    ["DELETE", `/v1/environments/${b.dev}`],
  ] as [string, string, object?][]) {
    const res = await api(request, "a-admin", method, path, body);
    expect(res.status(), `${method} ${path}`).toBe(404);
    expect(await res.json()).toEqual(await missing.json());
  }

  // Lists contain only the caller's own data.
  const projects = await apiOk<{ id: string }[]>(request, "a-admin", "GET", "/v1/projects");
  expect(projects.map((p) => p.id)).toEqual([a.project]);
  const bProjects = await apiOk<{ id: string }[]>(request, "b-admin", "GET", "/v1/projects");
  expect(bProjects.map((p) => p.id)).toEqual([b.project]);

  // A tenant id in the body that differs from the credential's tenant is 403.
  const mismatch = await api(request, "a-admin", "POST", "/v1/projects", { name: "x", tenant_id: tenants.b });
  expect(mismatch.status()).toBe(403);

  // b is untouched by the attempts above.
  const intact = await apiOk<{ name: string }>(request, "b-admin", "GET", `/v1/projects/${b.project}`);
  expect(intact.name).not.toBe("taken over");

  // Console: tenant a's session shows b's run as unavailable and never shows b's data.
  await page.goto("/");
  await signInToken(page, "a-admin");
  await expect(page.getByText(`Tenant ${tenants.a} · admin`)).toBeVisible();
  await spaGo(page, `/runs/${a.run}`);
  await expect(page.getByText(`Run ${a.run}: plan`)).toBeVisible();
  await spaGo(page, `/runs/${b.run}`);
  await expect(page.getByText(`Run ${b.run}: plan`)).toHaveCount(0);
  await expect(page.getByRole("alert")).toContainText("Something went wrong.");
  await spaGo(page, "/governance/change-requests/not-mine");
  await expect(page.getByText("Change request not found.")).toBeVisible();
  await expect(page.locator("body")).not.toContainText(tenants.b);
});

test("a suspended tenant is read-only", async ({ page, request }) => {
  const tenants = await resetBackend(request);
  const b = await seedTenant(request, "b");
  await apiOk(request, "default-admin", "POST", `/v1/tenants/${tenants.b}/suspend`);

  const write = await api(request, "b-admin", "POST", "/v1/projects", { name: "new" });
  expect(write.status()).toBe(403);
  const approve = await api(request, "b-approver", "POST", `/v1/deployments/${b.run}/approve`, {});
  expect(approve.status()).toBe(403);
  expect((await api(request, "b-admin", "GET", `/v1/projects/${b.project}`)).status()).toBe(200);

  await page.goto("/");
  await signInToken(page, "b-admin");
  await expect(page.getByText(/This tenant is suspended/)).toBeVisible();
  await expect(page.getByText(/· suspended/)).toBeVisible();
});
