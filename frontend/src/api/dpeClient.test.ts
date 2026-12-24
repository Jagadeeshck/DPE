import { afterEach, describe, expect, it, vi } from "vitest";
import { createDpeClient } from "./dpeClient";

/** Answers each request with the JSON registered for its path (query string ignored). */
function stubFetch(routes: Record<string, unknown>) {
  const calls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      calls.push(url);
      const path = url.replace("http://api.test", "").split("?")[0];
      return new Response(JSON.stringify(routes[path] ?? {}), { status: 200, headers: { "Content-Type": "application/json" } });
    }),
  );
  return calls;
}

afterEach(() => vi.unstubAllGlobals());

describe("real client: observability documents become screen shapes", () => {
  it("lists resources with their health", async () => {
    const calls = stubFetch({
      "/v1/observability/resources": {
        observability_status: "ok",
        data: [{ id: "r1", name: "web-1", component_type: "compute", environment_id: "e1" }],
      },
      "/v1/observability/health": {
        observability_status: "ok",
        data: [{ resource_id: "r1", state: "healthy", evidence: [] }],
      },
    });
    const result = await createDpeClient("http://api.test").listObservedResources();
    expect(result.data).toEqual([
      { id: "r1", name: "web-1", type: "compute", environment_id: "e1", health: { resource_id: "r1", state: "healthy", evidence: [] } },
    ]);
    expect(calls.some((c) => c.includes("/v1/observability/health?resource_id=r1"))).toBe(true);
  });

  it("maps log and trace documents, nested or dotted", async () => {
    stubFetch({
      "/v1/observability/logs": {
        observability_status: "ok",
        data: { items: [{ "@timestamp": "t1", log: { level: "error" }, message: "boom" }] },
      },
      "/v1/observability/traces": {
        observability_status: "ok",
        data: { items: [{ "@timestamp": "t2", "trace.id": "tr1", span: { name: "GET /x" }, duration_ms: 7 }] },
      },
    });
    const client = createDpeClient("http://api.test");
    expect((await client.getLogs("r1", { from: "a", to: "b" })).data).toEqual([{ ts: "t1", level: "error", message: "boom" }]);
    expect((await client.getTraces("r1", { from: "a", to: "b" })).data).toEqual([
      { trace_id: "tr1", name: "GET /x", duration_ms: 7, status: "", ts: "t2" },
    ]);
  });

  it("unwraps delivery runs and security findings", async () => {
    stubFetch({
      "/v1/delivery/runs": { observability_status: "ok", data: [{ run_id: "run-1", pipeline: "build", status: "succeeded", started_at: "t" }] },
      "/v1/security/findings": {
        observability_status: "degraded",
        data: [{ rule_id: "CVE-1", location: "lib", severity: "high", title: "bad" }],
      },
    });
    const client = createDpeClient("http://api.test");
    expect(await client.listDeliveryRuns()).toEqual([{ id: "run-1", pipeline: "build", status: "succeeded", started_at: "t", error: undefined }]);
    expect(await client.listSecurityFindings()).toEqual([{ id: "CVE-1:lib", severity: "high", title: "bad", resource_id: undefined }]);
  });

  it("returns an empty list when the backend has no data", async () => {
    stubFetch({ "/v1/delivery/runs": { observability_status: "degraded" } });
    expect(await createDpeClient("http://api.test").listDeliveryRuns()).toEqual([]);
  });
});
