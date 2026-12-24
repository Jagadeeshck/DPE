import { expect, test } from "@playwright/test";
import { signInDemo, signInNative, signOut } from "../../lib/console";

// Flow 7 (mock console). The tenant switcher needs an SSO provider, so it is checked in the real-backend suite.
test("sign-in page and shell show KJC InfoTech branding, the tenant badge and a working theme toggle", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/signin/);
  await expect(page.getByRole("heading", { name: "Sign in to DPE" })).toBeVisible();
  await expect(page.getByRole("img", { name: "KJC InfoTech" })).toBeVisible();
  await expect(page.getByText(/KJC InfoTech Limited\. All rights reserved/)).toBeVisible();
  await expect(page).toHaveTitle(/KJC InfoTech/);

  await signInDemo(page, "admin");
  await expect(page.getByText(/Tenant acme-demo · admin/)).toBeVisible();
  await expect(page.getByRole("img", { name: "KJC InfoTech" })).toBeVisible();

  const html = page.locator("html");
  const before = (await html.getAttribute("data-theme"))!;
  await page.getByRole("button", { name: /(Light|Dark) theme/ }).click();
  const after = (await html.getAttribute("data-theme"))!;
  expect(after).not.toBe(before);
  await expect(page.getByRole("img", { name: "KJC InfoTech" })).toHaveAttribute("data-variant", after);
  await expect(page.getByRole("button", { name: after === "dark" ? "Dark theme" : "Light theme" })).toHaveAttribute(
    "aria-pressed",
    after === "dark" ? "true" : "false",
  );

  await page.getByRole("button", { name: "About" }).click();
  await expect(page.getByRole("dialog")).toContainText("KJC InfoTech");
  await page.keyboard.press("Escape");
  await signOut(page);
});

test("native sign-in with a TOTP step", async ({ page }) => {
  await page.goto("/signin");
  // Mock-only account and code (see frontend/src/api/mockAuth.ts). No real credential is involved.
  await signInNative(page, "acme-demo", "mfa-user", "mock-password");
  await page.getByLabel("Authenticator code").fill("000000");
  await page.getByRole("button", { name: "Verify", exact: true }).click();
  await expect(page.getByText("Sign-in failed. Check your details and try again.")).toBeVisible();
  await page.getByLabel("Authenticator code").fill("123456");
  await page.getByRole("button", { name: "Verify", exact: true }).click();
  await expect(page.getByRole("link", { name: "Home" })).toBeVisible();
  await expect(page.getByText(/Tenant acme-demo/)).toBeVisible();
});

test("the sign-in page rejects an empty token", async ({ page }) => {
  await page.goto("/signin");
  await expect(page.getByRole("button", { name: "Sign in with token" })).toBeDisabled();
});
