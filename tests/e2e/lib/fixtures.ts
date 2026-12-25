import { test as base } from "@playwright/test";

export { expect } from "@playwright/test";

/**
 * Teardown budget for the axe specs. With trace "retain-on-failure" Playwright stops and writes the trace when the
 * browser context closes. On a loaded host (antivirus scanning test-results/) that close took 76 s in mock mode and
 * 364 s in real mode while the test body took 2 s and 11 s, so the built-in context teardown pushed a passing test
 * past its 180 s timeout. This auto fixture closes the page and the context itself, under its own timeout, so the
 * close no longer counts against the test timeout. The test timeout and every assertion stay unchanged.
 */
export const TEARDOWN_TIMEOUT_MS = 600_000;

export const test = base.extend<{ closeContext: void }>({
  closeContext: [
    async ({ page }, use) => {
      await use();
      await page.unrouteAll({ behavior: "ignoreErrors" }).catch(() => {});
      await page.close().catch(() => {});
      await page.context().close().catch(() => {});
    },
    { auto: true, timeout: TEARDOWN_TIMEOUT_MS },
  ],
});
