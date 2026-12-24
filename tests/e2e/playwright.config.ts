import { tmpdir } from "node:os";
import { join } from "node:path";
import { defineConfig, devices } from "@playwright/test";

/**
 * Two run modes:
 *  - mock: the console built with VITE_DPE_USE_MOCK=true (in-memory mock client, no backend).
 *  - real: the console against a FastAPI process started by harness/server.py (in-memory repository, fake runner,
 *    fake Snowflake, ServiceNow and Elasticsearch gateway). Test-only wiring lives in harness/.
 * E2E_MODE=mock|real|all (default all) chooses which servers and projects start.
 */
const mode = process.env.E2E_MODE ?? "all";
const python = process.env.DPE_E2E_PYTHON ?? "python3";
// Ports can be moved with E2E_MOCK_PORT, E2E_REAL_PORT and E2E_API_PORT (the tests read E2E_API_PORT too), so
// checkouts can run side by side. A running server is reused only with E2E_REUSE_SERVER=1, so a run never
// silently tests stale code from another checkout.
const MOCK_PORT = Number(process.env.E2E_MOCK_PORT ?? 5180);
const REAL_PORT = Number(process.env.E2E_REAL_PORT ?? 5181);
const API_PORT = Number(process.env.E2E_API_PORT ?? 8010);
const REUSE = process.env.E2E_REUSE_SERVER === "1";
export const API_URL = `http://127.0.0.1:${API_PORT}`;
/**
 * Builds the console once and serves the static bundle. A dev server compiles on demand and is much slower.
 * The bundle goes to the temp directory and the config loader writes no temp file, so nothing is written into the
 * source tree (some hosts also deny background processes writes under protected folders such as ~/Desktop).
 */
const VITE = "node node_modules/vite/bin/vite.js";
const serve = (name: string, port: number) => {
  const out = JSON.stringify(join(tmpdir(), "dpe-e2e-dist", name));
  return (
    `${VITE} build --configLoader runner --emptyOutDir --outDir ${out} && ` +
    `exec ${VITE} preview --configLoader runner --outDir ${out} --host 127.0.0.1 --port ${port} --strictPort`
  );
};
const viteEnv = { ...process.env, VITE_DPE_OIDC_AUTHORITY: "", VITE_DPE_OIDC_CLIENT_ID: "" } as Record<string, string>;

const servers = [];
const projects = [];
if (mode === "mock" || mode === "all") {
  servers.push({
    command: serve("mock", MOCK_PORT),
    cwd: "../../frontend",
    url: `http://127.0.0.1:${MOCK_PORT}`,
    reuseExistingServer: REUSE,
    timeout: 300_000,
    env: { ...viteEnv, VITE_DPE_USE_MOCK: "true" },
  });
  projects.push({
    name: "mock",
    testDir: "./tests/mock",
    use: { ...devices["Desktop Chrome"], baseURL: `http://127.0.0.1:${MOCK_PORT}` },
  });
}
if (mode === "real" || mode === "all") {
  servers.push(
    {
      command: `exec ${python} harness/server.py --port ${API_PORT}`,
      url: `${API_URL}/health`,
      reuseExistingServer: REUSE,
      timeout: 120_000,
      env: {
        ...process.env,
        PYTHONPATH: "../../src",
        DPE_WORK_ROOT: join(tmpdir(), "dpe-e2e-work"),
        DPE_PLATFORM_SECRETS_DIR: join(tmpdir(), "dpe-e2e-platform-secrets"),
      } as Record<string, string>,
    },
    {
      command: serve("real", REAL_PORT),
      cwd: "../../frontend",
      url: `http://127.0.0.1:${REAL_PORT}`,
      reuseExistingServer: REUSE,
      timeout: 300_000,
      env: {
        ...viteEnv,
        VITE_DPE_USE_MOCK: "false",
        VITE_DPE_API_URL: API_URL,
        // Makes the tenant switcher available. The provider is never contacted unless a test picks a tenant.
        VITE_DPE_OIDC_AUTHORITY: `${API_URL}/__oidc`,
        VITE_DPE_OIDC_CLIENT_ID: "e2e-console",
      },
    },
  );
  projects.push({
    name: "real",
    testDir: "./tests/real",
    // The tests share one in-memory backend and reset it, so they run one at a time.
    fullyParallel: false,
    use: { ...devices["Desktop Chrome"], baseURL: `http://127.0.0.1:${REAL_PORT}` },
  });
}

export default defineConfig({
  // Generous: CI runners and shared machines can be slow. A healthy run finishes far inside these limits.
  timeout: 180_000,
  expect: { timeout: 30_000 },
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  // Traces are kept for failures only. CI uploads test-results/ and playwright-report/ on failure.
  use: { trace: "retain-on-failure", screenshot: "only-on-failure" },
  projects,
  webServer: servers,
});
