import { AxeBuilder } from "@axe-core/playwright";
import { expect } from "@playwright/test";
import type { Page } from "@playwright/test";

export type Role = "viewer" | "builder" | "approver" | "admin";

/** Mock mode: sign in with the demo role picker. */
export async function signInDemo(page: Page, role: Role) {
  await expect(page.getByRole("heading", { name: "Sign in to DPE" })).toBeVisible();
  await page.getByLabel("Demo role").selectOption(role);
  await page.getByRole("button", { name: "Continue in demo mode" }).click();
  await expect(page.getByRole("link", { name: "Home" })).toBeVisible();
}

/** Real mode: sign in with an API token. */
export async function signInToken(page: Page, token: string) {
  await expect(page.getByRole("heading", { name: "Sign in to DPE" })).toBeVisible();
  await page.getByLabel("API token").fill(token);
  await page.getByRole("button", { name: "Sign in with token" }).click();
  await expect(page.getByRole("link", { name: "Home" })).toBeVisible();
}

/** Realm sign-in: identify by email or tenant, then the native username and password form. */
export async function signInNative(page: Page, identity: string, username: string, password: string) {
  await expect(page.getByRole("heading", { name: "Sign in to DPE" })).toBeVisible();
  await page.getByLabel("Email or tenant").fill(identity);
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await page.getByLabel("Username").fill(username);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
}

export async function signOut(page: Page) {
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Sign in to DPE" })).toBeVisible();
}

/**
 * Client-side navigation. The mock client keeps its state in memory, so a full page load would reset it.
 * React Router listens to popstate.
 */
export async function spaGo(page: Page, path: string) {
  await page.evaluate((p) => {
    window.history.pushState({}, "", p);
    window.dispatchEvent(new PopStateEvent("popstate"));
  }, path);
}

/**
 * Known console findings, each limited to one rule and one element pattern, so every other node still fails.
 * - label-content-name-mismatch on topology nodes (frontend/src/features/topology/TopologyDiagram.tsx): each node is a
 *   focusable SVG group named "<type> on <provider>, health <state>" while its visible text is split across separate
 *   <text> elements, which axe cannot match as one label (WCAG 2.5.3). Owned by the frontend workstream.
 */
const KNOWN_ISSUES: { rule: string; html: RegExp }[] = [
  { rule: "label-content-name-mismatch", html: /^<g\b[^>]*aria-label="[^"]+ on [^"]+, health [^"]+"/ },
];

function isKnownIssue(rule: string, html: string): boolean {
  return KNOWN_ISSUES.some((k) => k.rule === rule && k.html.test(html));
}

/**
 * Fails on any axe violation of the current page. Uses axe's default rule set (every stable rule, experimental rules
 * off), the same set as the console's unit tests, plus color-contrast, which only a real browser can check.
 */
export async function expectNoAxeViolations(page: Page, label: string) {
  const results = await new AxeBuilder({ page }).analyze();
  const summary = results.violations
    .map((v) => ({ ...v, nodes: v.nodes.filter((n) => !isKnownIssue(v.id, n.html)) }))
    .filter((v) => v.nodes.length > 0)
    .map((v) => `${v.id}: ${v.help} (${v.nodes.map((n) => n.target.join(" ")).join("; ")})`);
  expect(summary, `axe violations on ${label}`).toEqual([]);
}
