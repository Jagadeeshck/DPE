import { expect, test } from "@playwright/test";
import { api, apiOk, control, resetBackend } from "../../lib/api";
import { signInToken } from "../../lib/console";

// Flow 5 (real backend): standing approval for the night shift, and the handover report as text.
// SRE records live in process memory in this version, and the API has no list routes for standing approvals or
// on-call schedules, so those two cards cannot load. Creation, the server-side environment rules and the handover
// are checked here.
test("an approver creates a standing approval and reads the handover", async ({ page, request }) => {
  await resetBackend(request);
  const seed = await control<{ dev: string; prod: string }>(request, "/seed/project", { tenant: "a" });
  await apiOk(request, "a-admin", "PUT", `/v1/governance/profiles/${seed.dev}`, { allow_standing_approvals: true });
  await control(request, "/seed/handover", { tenant: "a", action: "<img src=x onerror=alert(1)> restarted consumer" });

  await page.goto("/");
  await signInToken(page, "a-approver");
  await page.getByRole("link", { name: "SRE" }).click();
  await expect(page.getByRole("heading", { name: "SRE" })).toBeVisible();
  await page.getByRole("button", { name: "Create standing approval" }).click();
  await expect(page.getByText("Expiry is required.")).toBeVisible();

  // The console form sends only environment ids, and the API also requires resource types and runbook ids
  // (see Known gaps in the README), so the approval is created through the API.
  const created = await apiOk<{ id: string; max_uses: number }>(request, "a-approver", "POST", "/v1/standing-approvals", {
    scope: { environment_ids: [seed.dev], resource_types: ["compute"], runbook_ids: ["restart-consumer"] },
    risk_ceiling: "low",
    expires_at: "2999-01-01T00:00:00Z",
    max_uses: 3,
  });
  expect(created.max_uses).toBe(3);
  const audit = await apiOk<Array<{ action: string }>>(request, "a-admin", "GET", "/v1/audit/events?resource_type=standing_approval");
  expect(audit.map((e) => e.action)).toContain("standing_approval.created");

  // Handover content is plain text, never markup.
  await expect(page.getByText("<img src=x onerror=alert(1)> restarted consumer")).toBeVisible();
  await expect(page.locator("main img")).toHaveCount(0);
  await expect(page.getByRole("main").getByText(/KJC InfoTech Limited/)).toBeVisible();
});

test("a standing approval is refused for a production environment, and for other roles", async ({ page, request }) => {
  await resetBackend(request);
  const seed = await control<{ dev: string; prod: string }>(request, "/seed/project", { tenant: "a" });
  await apiOk(request, "a-admin", "PUT", `/v1/governance/profiles/${seed.dev}`, { allow_standing_approvals: true });
  const body = (env: string) => ({
    scope: { environment_ids: [env], resource_types: ["compute"], runbook_ids: ["restart-consumer"] },
    risk_ceiling: "low",
    expires_at: "2999-01-01T00:00:00Z",
    max_uses: 1,
  });
  const prod = await api(request, "a-approver", "POST", "/v1/standing-approvals", body(seed.prod));
  expect(prod.status()).toBe(409);
  expect((await prod.json()).code ?? (await prod.json()).detail?.code).toBe("standing_approval_prohibited");
  expect((await api(request, "a-builder", "POST", "/v1/standing-approvals", body(seed.dev))).status()).toBe(403);
  // Another tenant's environment looks like a missing one.
  const other = await api(request, "b-approver", "POST", "/v1/standing-approvals", body(seed.dev));
  expect(other.status()).toBe(409);

  await page.goto("/");
  await signInToken(page, "a-builder");
  await page.getByRole("link", { name: "SRE" }).click();
  await expect(page.getByRole("heading", { name: "SRE" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Create standing approval" })).toHaveCount(0);
});
