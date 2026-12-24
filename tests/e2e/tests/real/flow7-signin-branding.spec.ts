import { randomBytes } from "node:crypto";
import { expect, test } from "@playwright/test";
import { control, resetBackend } from "../../lib/api";
import { signInNative, signInToken, signOut } from "../../lib/console";

/** Generated per run, sent only to the test backend and typed into the form. Never logged. */
const password = () => `e2e-${randomBytes(18).toString("base64url")}`;

// Flow 7 (real backend): realm sign-in, tenant badge and switcher, theme toggle, KJC InfoTech branding.
test("native sign-in with forced MFA enrolment for an admin, then branding, tenant badge and theme toggle", async ({
  page,
  request,
}) => {
  const tenants = await resetBackend(request);
  const secret = password();
  await control(request, "/seed/user", { tenant: "a", username: "ada", password: secret, role: "admin" });

  await page.goto("/");
  await expect(page).toHaveURL(/\/signin/);
  await expect(page.getByRole("img", { name: "KJC InfoTech" })).toBeVisible();
  await expect(page.getByText(/KJC InfoTech Limited\. All rights reserved/)).toBeVisible();

  // A wrong password gives the generic failure.
  await signInNative(page, "acme-e2e", "ada", `${secret}-wrong`);
  await expect(page.getByText("Sign-in failed. Check your details and try again.")).toBeVisible();

  // Admins must enrol a second factor. The harness stands in for the authenticator app.
  await page.getByLabel("Password", { exact: true }).fill(secret);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  const setupKey = page.getByText(/^Setup key:/).locator("code");
  await expect(setupKey).toBeVisible();
  const { code } = await control<{ code: string }>(request, "/totp", { secret: await setupKey.innerText() });
  await page.getByLabel("Authenticator code").fill(code);
  await page.getByRole("button", { name: "Verify and continue" }).click();
  await expect(page.getByRole("list", { name: "Recovery codes" }).getByRole("listitem").first()).toBeVisible();
  await page.getByRole("button", { name: "I have saved these codes" }).click();

  await expect(page.getByRole("link", { name: "Home" })).toBeVisible();
  await expect(page.getByText(`Tenant ${tenants.a} · admin`)).toBeVisible();
  await expect(page.getByRole("img", { name: "KJC InfoTech" })).toBeVisible();

  const html = page.locator("html");
  const before = (await html.getAttribute("data-theme"))!;
  await page.getByRole("button", { name: /(Light|Dark) theme/ }).click();
  const after = (await html.getAttribute("data-theme"))!;
  expect(after).not.toBe(before);
  await expect(page.getByRole("img", { name: "KJC InfoTech" })).toHaveAttribute("data-variant", after);
  await expect(page.getByText(/KJC InfoTech Limited\. All rights reserved/)).toBeVisible();
  await signOut(page);
});

test("a person in two tenants sees the tenant switcher with both memberships", async ({ page, request }) => {
  const tenants = await resetBackend(request);
  await page.goto("/");
  // "multi" is a test-only API token for one person who is admin in tenant a and viewer in tenant b.
  await signInToken(page, "multi");
  await expect(page.getByText(`Tenant ${tenants.a} · admin`)).toBeVisible();
  const switcher = page.getByLabel("Switch tenant");
  await expect(switcher).toBeVisible();
  await expect(switcher.getByRole("option")).toHaveCount(2);
  await expect(switcher.getByRole("option", { name: `${tenants.a} (admin)` })).toBeEnabled();
  await expect(switcher.getByRole("option", { name: `${tenants.b} (viewer)` })).toBeEnabled();
});

test("a builder signs in natively and has no Approvals, Governance or Admin entries", async ({ page, request }) => {
  await resetBackend(request);
  const secret = password();
  await control(request, "/seed/user", { tenant: "a", username: "bea", password: secret, role: "builder" });
  await page.goto("/");
  await signInNative(page, "bea@acme-e2e.test.invalid", "bea@acme-e2e.test.invalid", secret);
  await expect(page.getByRole("link", { name: "Build" })).toBeVisible();
  for (const name of ["Approvals", "Governance", "Admin"]) {
    await expect(page.getByRole("link", { name, exact: true })).toHaveCount(0);
  }
});
