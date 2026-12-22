import { describe, expect, it, vi } from "vitest";
import { createDpeClient } from "../api/dpeClient";
import dpeClientSource from "../api/dpeClient.ts?raw";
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
  it("only calls fetch from the http client, with /v1 paths", () => {
    const callers = Object.entries(sources).filter(([, t]) => /\bfetch\(/.test(t)).map(([f]) => f);
    expect(callers).toEqual(["../api/dpeClient.ts"]);
    const paths = [...dpeClientSource.matchAll(/(?:req|post|upload)(?:<[^>]*>)?\(\s*[`"](\/[^`"]*)/g)].map((m) => m[1]);
    expect(paths.length).toBeGreaterThan(40);
    expect(paths.filter((p) => !p.startsWith("/v1/"))).toEqual([]);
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
