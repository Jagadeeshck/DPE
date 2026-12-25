import { expect, test } from "../../lib/fixtures";
import { expectNoAxeViolations, signInDemo, spaGo } from "../../lib/console";

// axe on every main page, in both themes for the home page.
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

test("sign-in page has no axe violations", async ({ page }) => {
  await page.goto("/signin");
  await expect(page.getByRole("heading", { name: "Sign in to DPE" })).toBeVisible();
  await expectNoAxeViolations(page, "sign-in");
});

test("every main page has no axe violations", async ({ page }) => {
  await page.goto("/");
  await signInDemo(page, "admin");
  for (const [name, path] of PAGES) {
    await spaGo(page, path);
    await expect(page.getByRole("main")).toBeVisible();
    await expect(page.getByText("Loading", { exact: false })).toHaveCount(0, { timeout: 15_000 });
    await expectNoAxeViolations(page, name);
  }
  await spaGo(page, "/");
  await page.getByRole("button", { name: /Light theme|Dark theme/ }).click();
  await expectNoAxeViolations(page, "Home (toggled theme)");
});
