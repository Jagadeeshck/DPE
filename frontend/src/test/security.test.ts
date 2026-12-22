import { describe, expect, it, vi } from "vitest";
import { createDpeClient } from "../api/dpeClient";
import dpeClientSource from "../api/dpeClient.ts?raw";
import { OPERATIONS } from "../api/generated/operations";
import oidcSource from "../auth/oidc/oidcClient.ts?raw";
const sources = import.meta.glob<string>(["../**/*.{ts,tsx,css}", "!../**/*.test.{ts,tsx}", "!../test/**"], {
  query: "?raw",
  import: "default",
  eager: true,
});
describe("API boundary", () => {
  it("never references Elasticsearch directly or a search endpoint", () => {
    const offenders = Object.entries(sources)
      .filter(([, text]) => text.includes("elasticsearch:9200") || text.includes("/_search"))
      .map(([f]) => f);
    expect(offenders).toEqual([]);
  });
  it("only calls fetch from the http client and the OIDC client, and only the former reaches /v1 paths", () => {
    const callers = Object.entries(sources).filter(([, t]) => /\bfetch\(/.test(t)).map(([f]) => f);
    expect(callers).toEqual(["../api/dpeClient.ts", "../auth/oidc/oidcClient.ts"]);
    // The OIDC client talks to the identity provider only: no API path, no tenant id.
    expect(oidcSource).not.toContain("/v1/");
    expect(oidcSource).not.toContain("tenant_id");
    const direct = [...dpeClientSource.matchAll(/(?:req|post|upload)(?:<[^>]*>)?\(\s*[`"](\/[^`"]*)/g)].map((m) => m[1]);
    const generated = Object.values(OPERATIONS).map((op) => op.path);
    expect(generated.length).toBeGreaterThan(80);
    expect(direct.length).toBeGreaterThan(5);
    expect([...direct, ...generated].filter((p) => !p.startsWith("/v1/"))).toEqual([]);
  });
  it("never sends tenant_id in any request", async () => {
    const calls: Array<{ url: string; body: unknown }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: { body?: unknown }) => {
        calls.push({ url, body: init?.body });
        return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
      }),
    );
    try {
      const client = createDpeClient("http://api.test");
      client.setToken("token-for-test");
      for (const [name, fn] of Object.entries(client)) {
        if (name === "setToken") continue;
        await (fn as (...a: unknown[]) => Promise<unknown>)("id-1", "id-2", { from: "a", to: "b" });
      }
    } finally {
      vi.unstubAllGlobals();
    }
    expect(calls.length).toBeGreaterThan(40);
    for (const c of calls) {
      expect(c.url.startsWith("http://api.test/v1/")).toBe(true);
      expect(c.url).not.toContain("tenant_id");
      expect(String(c.body ?? "")).not.toContain("tenant_id");
    }
  });
});
