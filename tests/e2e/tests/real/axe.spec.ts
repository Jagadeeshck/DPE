import { expect, test } from "../../lib/fixtures";
import { resetBackend } from "../../lib/api";
import { expectNoAxeViolations, signInToken, spaGo } from "../../lib/console";

// axe on every main page of the console running against the real backend.
const PAGES: [string, string][] = [
  ["Home", "/"],
  ["Build", "/build"],
  ["Monitor", "/monitor"],
  ["Delivery", "/delivery"],
  ["SRE", "/sre"],
  ["Incidents", "/incidents"],
  ["Connectors", "/connectors"],
  ["Approvals", "/approvals"],
  ["Governance", "/governance"],
  ["Admin", "/admin"],
];

test("every main page has no axe violations against the real backend", async ({ page, request }) => {
  await resetBackend(request);
  await page.goto("/signin");
  await expect(page.getByRole("heading", { name: "Sign in to DPE" })).toBeVisible();
  await expectNoAxeViolations(page, "sign-in");
  await signInToken(page, "a-admin");
  for (const [name, path] of PAGES) {
    await spaGo(page, path);
    await expect(page.getByRole("main")).toBeVisible();
    await expect(page.getByText("Loading", { exact: false })).toHaveCount(0, { timeout: 15_000 });
    await expectNoAxeViolations(page, name);
  }
});
