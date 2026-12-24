import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { createDpeClient } from "../../api/dpeClient";
import type { Me } from "../../api/types";
import { expectNoAxeViolations } from "../../test/axe";
import { renderApp } from "../../test/render";
import { DEGRADED_TEXT, UNSUPPORTED_TEXT } from "./gateway";
import { rangeFor } from "./timeRange";
describe("time range", () => {
  it("maps presets to from and to ISO parameters", () => {
    const now = new Date("2026-01-15T12:00:00.000Z");
    expect(rangeFor("15m", now)).toEqual({ from: "2026-01-15T11:45:00.000Z", to: "2026-01-15T12:00:00.000Z" });
    expect(rangeFor("1h", now).from).toBe("2026-01-15T11:00:00.000Z");
    expect(rangeFor("24h", now).from).toBe("2026-01-14T12:00:00.000Z");
    expect(rangeFor("7d", now).from).toBe("2026-01-08T12:00:00.000Z");
  });
  it("sends the range as from and to query parameters", async () => {
    const urls: string[] = [];
    vi.stubGlobal("fetch", async (url: string) => {
      urls.push(url);
      return new Response("{}", { status: 200 });
    });
    await createDpeClient("http://api.test").getStreams({ from: "2026-01-01T00:00:00Z", to: "2026-01-02T00:00:00Z" });
    vi.unstubAllGlobals();
    expect(urls[0]).toBe("http://api.test/v1/observability/streams?from=2026-01-01T00%3A00%3A00Z&to=2026-01-02T00%3A00%3A00Z");
  });
});
describe("http client", () => {
  it("only builds /v1 paths", async () => {
    const urls: string[] = [];
    vi.stubGlobal("fetch", async (url: string) => {
      urls.push(url);
      return new Response("{}", { status: 200 });
    });
    const client = createDpeClient("http://api.test");
    const args = ["x", "y", { from: "a", to: "b" }];
    for (const [name, fn] of Object.entries(client)) {
      if (name === "setToken") continue;
      try {
        await (fn as (...a: unknown[]) => Promise<unknown>)(...args);
      } catch {
        /* only the URL matters */
      }
    }
    vi.unstubAllGlobals();
    expect(urls.length).toBeGreaterThan(20);
    for (const u of urls) expect(u.startsWith("http://api.test/v1/")).toBe(true);
    expect(urls.some((u) => /elasticsearch|kibana|:9200/i.test(u))).toBe(false);
  });
});
describe("monitor inventory", () => {
  it("shows a resource without observation as unknown, never healthy, and shows evidence", async () => {
    renderApp("/monitor");
    const row = (await screen.findByRole("link", { name: "lake-raw" })).closest("tr") as HTMLElement;
    expect(within(row).getByText("unknown")).toBeInTheDocument();
    expect(within(row).queryByText("healthy")).not.toBeInTheDocument();
    expect(within(row).getAllByText("no data").length).toBeGreaterThan(0);
    const kafka = screen.getByRole("link", { name: "orders-stream" }).closest("tr") as HTMLElement;
    expect(within(kafka).getByText(/source dataobs, observed 2026-01-15T10:00:00Z/)).toBeInTheDocument();
  });
  it("filters by type", async () => {
    renderApp("/monitor");
    await screen.findByRole("link", { name: "lake-raw" });
    await userEvent.selectOptions(screen.getByLabelText("Type"), "rdbms");
    expect(screen.queryByRole("link", { name: "lake-raw" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "billing-db" })).toBeInTheDocument();
  });
  it("shows a banner and no resources when the gateway is degraded", async () => {
    renderApp("/monitor", { signedIn: true, gateway: "degraded" });
    expect(await screen.findByText(DEGRADED_TEXT)).toBeInTheDocument();
    expect(screen.queryByText("healthy")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "orders-stream" })).not.toBeInTheDocument();
  });
  it("shows the version banner and no views when unsupported", async () => {
    renderApp("/monitor/streams", { signedIn: true, gateway: "unsupported_version" });
    expect(await screen.findByText(UNSUPPORTED_TEXT)).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
  it("hides the registration form from a viewer and shows it to a builder", async () => {
    const view = renderApp("/monitor", { role: "viewer", signedIn: true });
    await screen.findByRole("link", { name: "lake-raw" });
    expect(screen.queryByRole("button", { name: "Register" })).not.toBeInTheDocument();
    view.unmount();
    renderApp("/monitor", { role: "builder", signedIn: true });
    expect(await screen.findByRole("button", { name: "Register" })).toBeEnabled();
  });
  it("registers existing infrastructure with a secret reference only", async () => {
    const registerResource = vi.fn(async () => ({ id: "res-new", name: "x", type: "compute" as const }));
    renderApp("/monitor", { role: "builder", signedIn: true }, { registerResource });
    await userEvent.type(await screen.findByLabelText("Account"), "000000000001");
    await userEvent.type(screen.getByLabelText("Resource identifiers"), "vm-1, vm-2");
    await userEvent.type(screen.getByLabelText("Secret reference name"), "dpe/read-only");
    await userEvent.type(screen.getByLabelText("Secret reference scope"), "acme-demo");
    await userEvent.click(screen.getByRole("button", { name: "Register" }));
    await waitFor(() => expect(registerResource).toHaveBeenCalledTimes(1));
    expect(registerResource).toHaveBeenCalledWith({
      provider_id: "aws",
      account_id: "000000000001",
      resource_identifiers: ["vm-1", "vm-2"],
      secret_ref: { backend: "aws_secrets_manager", name: "dpe/read-only", scope: "acme-demo" },
    });
  });
  it("disables registration for a suspended tenant", async () => {
    renderApp("/monitor", { role: "admin", tenantStatus: "suspended", signedIn: true });
    expect(await screen.findByRole("button", { name: "Register" })).toBeDisabled();
  });
  it("refreshes on the tenant interval", async () => {
    const calls = vi.fn();
    const me: Me = {
      tenant_id: "t",
      user_id: "u",
      role: "admin",
      tenant_status: "active",
      permissions: ["read", "write", "approve", "admin"],
      refresh_interval: 1,
    };
    renderApp("/monitor", { signedIn: true }, {
      getMe: async () => me,
      listObservedResources: async () => {
        calls();
        return { observability_status: "ok", data: [] };
      },
    });
    await waitFor(() => expect(calls.mock.calls.length).toBeGreaterThanOrEqual(2), { timeout: 4000 });
  });
  it("has no axe violations", async () => {
    const { container } = renderApp("/monitor");
    await screen.findByRole("link", { name: "lake-raw" });
    await expectNoAxeViolations(container);
  });
});
describe("monitor views", () => {
  it("shows streams, quality and lineage with a text alternative", async () => {
    const streams = renderApp("/monitor/streams");
    expect(await screen.findByText("orders")).toBeInTheDocument();
    streams.unmount();
    const quality = renderApp("/monitor/quality", { signedIn: true, observabilityBackend: "dataobs" });
    expect(await screen.findByText("Failed")).toBeInTheDocument();
    quality.unmount();
    renderApp("/monitor/lineage", { signedIn: true, observabilityBackend: "dataobs" });
    expect(await screen.findByText("orders-stream feeds billing-db")).toBeInTheDocument();
  });
  it("shows no data for a stream list that is empty", async () => {
    renderApp("/monitor/streams", { signedIn: true }, { getStreams: async () => ({ observability_status: "ok", data: [] }) });
    expect(await screen.findByText(/no data/)).toBeInTheDocument();
  });
  it("resource detail shows evidence beside health, metrics with a table fallback, and no data for a bare resource", async () => {
    const { container } = renderApp("/monitor/resources/res-es");
    expect(await screen.findByRole("heading", { name: "search-prod" })).toBeInTheDocument();
    expect(await screen.findByText(/Evidence:/)).toHaveTextContent("source dataobs, observed 2026-01-15T10:00:00Z");
    expect(await screen.findByRole("img", { name: /cluster_status/ })).toBeInTheDocument();
    await expectNoAxeViolations(container);
    await userEvent.click(screen.getByRole("tab", { name: "Logs" }));
    // Log text is rendered as text, not parsed as HTML.
    expect(await screen.findByText("<b>cluster state changed to red</b>")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "Incidents" }));
    expect(await screen.findByRole("link", { name: "search-prod cluster red" })).toBeInTheDocument();
  });
  it("resource without observations shows unknown and no data", async () => {
    renderApp("/monitor/resources/res-s3");
    expect(await screen.findByRole("heading", { name: "lake-raw" })).toBeInTheDocument();
    expect(screen.getByText("unknown")).toBeInTheDocument();
    expect(await screen.findByText("no data", { selector: '[role="status"]' })).toBeInTheDocument();
    expect(screen.queryByText("healthy")).not.toBeInTheDocument();
  });
});
