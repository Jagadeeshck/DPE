import { expect, test } from "@playwright/test";
import { apiOk, control, resetBackend } from "../../lib/api";
import { signInToken, spaGo } from "../../lib/console";

interface Snowflake {
  roles: string[];
  privileges: string[][];
  members: string[][];
}

// Flow 6 (real backend): access request, approval, grant, use and revoke against a fake Snowflake. The grant and the
// revoke run on the worker side, which the test advances with /__e2e/tick.
test("access request through approval, grant, use and revoke on a fake Snowflake", async ({ page, request }) => {
  await resetBackend(request);
  await control(request, "/snowflake/integration", { tenant: "a" });
  const before = await control<Snowflake>(request, "/snowflake/state");
  expect(before.roles).toEqual([]);

  // The console's request form sends scope fields "database", "schema", "table" and "warehouse" as strings, while the
  // API expects "databases", "schemas", "tables" and "warehouses" lists (dpe_connectors.models.AccessScope), so a
  // console submission is rejected. The builder submits through the API until that is fixed (see the fixme below).
  const created = await apiOk<{ id: string; state: string; plan_preview: string[] }>(
    request,
    "a-builder",
    "POST",
    "/v1/access-requests",
    {
      platform_id: "snowflake",
      access_mode: "read",
      scope: { tables: [["SALES", "PUBLIC", "ORDERS"]], warehouses: ["REPORTING_WH"] },
      justification: "Quarterly reporting",
      duration: "P7D",
      principal: "REPORTING_SVC",
    },
  );
  const requestId = created.id;
  expect(created.state).toBe("pending_approval");
  // Nothing exists on Snowflake before approval.
  expect((await control<Snowflake>(request, "/snowflake/state")).roles).toEqual([]);

  await page.goto("/");
  await signInToken(page, "a-builder");
  await spaGo(page, `/connectors/requests/${requestId}`);
  await expect(page.getByRole("heading", { name: `Request ${requestId}` })).toBeVisible();
  await expect(page.getByLabel("Plan preview statements")).toContainText("GRANT");
  // The requester has no decision controls.
  await expect(page.getByRole("button", { name: "Approve request" })).toHaveCount(0);

  await page.getByRole("button", { name: "Sign out" }).click();
  await signInToken(page, "a-approver");
  await page.getByRole("link", { name: "Connectors" }).click();
  await page.getByRole("link", { name: "Requests" }).first().click();
  await page.getByRole("link", { name: requestId, exact: true }).click();
  await page.getByRole("button", { name: "Approve request" }).click();
  await expect(page.getByText(`Request ${requestId} approval recorded.`)).toBeVisible();
  // Approval only records the decision. The worker grants on its next tick.
  expect((await control<Snowflake>(request, "/snowflake/state")).roles).toEqual([]);
  await control(request, "/tick");

  // Use: the grant is active, the role holds privileges and the user is a member of it.
  const granted = await control<Snowflake>(request, "/snowflake/state");
  expect(granted.roles).toHaveLength(1);
  expect(granted.privileges.length).toBeGreaterThan(0);
  expect(granted.members).toHaveLength(1);
  const grants = await apiOk<{ id: string; request_id: string; state: string }[]>(request, "a-admin", "GET", "/v1/access-grants");
  expect(grants.map((g) => g.state)).toEqual(["active"]);

  await page.getByRole("link", { name: "Grants" }).first().click();
  const row = page.getByRole("row", { name: new RegExp(grants[0].id) });
  await expect(row).toContainText("active");
  await row.getByRole("button", { name: `Revoke ${grants[0].id}` }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Confirm revoke" }).click();
  await expect(page.getByText(`Grant ${grants[0].id} revoked.`)).toBeVisible();
  await control(request, "/tick");

  const after = await control<Snowflake>(request, "/snowflake/state");
  expect(after.roles).toEqual([]);
  expect(after.privileges).toEqual([]);
  expect(after.members).toEqual([]);
  const final = await apiOk<{ state: string }>(request, "a-admin", "GET", `/v1/access-requests/${requestId}`);
  expect(final.state).toBe("revoked");
});

test.fixme("a builder submits the access request from the console form", async () => {
  // Blocked by a console/API contract mismatch (frontend/src/features/connectors/RequestWizardPage.tsx sends singular
  // string scope fields; the API wants lists). Needs a frontend change, which is outside tests/e2e.
});
