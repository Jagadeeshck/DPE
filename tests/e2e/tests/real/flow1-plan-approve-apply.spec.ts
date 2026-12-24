import { expect, test } from "@playwright/test";
import { api, apiOk, control, resetBackend } from "../../lib/api";
import { signInToken, spaGo } from "../../lib/console";

// Flow 1 (real backend): plan, approve, apply with the fake runner. The console has no approve or apply control that
// works against the backend today (the approvals list needs GET /v1/deployments, and there is no apply button), so
// those two steps go through the REST API. The run page is driven in the browser and must refresh logs by itself.
test("plan, approve and apply on the fake runner, with the run page refreshing", async ({ page, request }) => {
  await resetBackend(request);
  const ids = await control<{ project: string; dev: string }>(request, "/seed/project", { tenant: "a" });
  const { blueprint, run } = await control<{ blueprint: { version: number }; run: { id: string } }>(request, "/seed/plan", {
    tenant: "a",
    project: ids.project,
    environment: ids.dev,
  });

  // Apply is refused before an approval exists.
  const early = await api(request, "a-admin", "POST", "/v1/deployments/apply", {
    plan_run_id: run.id,
    blueprint_version: blueprint.version,
  });
  expect(early.status()).toBe(409);

  await page.clock.install();
  await page.goto("/");
  await signInToken(page, "a-builder");
  await spaGo(page, `/runs/${run.id}`);
  await expect(page.getByText(`Run ${run.id}: plan`)).toBeVisible();
  await expect(page.getByLabel("Run logs")).toContainText("plan completed");

  await apiOk(request, "a-approver", "POST", `/v1/deployments/${run.id}/approve`, { comment: "ok" });
  await control(request, "/runner", { delay: 3 });
  const apply = await apiOk<{ id: string; action: string }>(request, "a-admin", "POST", "/v1/deployments/apply", {
    plan_run_id: run.id,
    blueprint_version: blueprint.version,
  });
  expect(apply.action).toBe("apply");

  await spaGo(page, `/runs/${apply.id}`);
  await expect(page.getByText(`Run ${apply.id}: apply`)).toBeVisible();
  await expect(page.getByLabel("Run logs")).toContainText("starting apply");
  await expect(page.getByLabel("Run logs")).not.toContainText("apply completed");

  // The fake runner finishes after its delay. The page picks it up on its next refresh, with no reload.
  await page.waitForTimeout(3500);
  await page.clock.runFor(16_000);
  await expect(page.getByLabel("Run logs")).toContainText("apply completed");
  await expect(page.getByText(`Run ${apply.id}: apply`)).toContainText("succeeded");
});
