import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { mockBasicStatus, mockExpiredStatus, mockTrialStatus } from "../../api/mockClient";
import { expectNoAxeViolations } from "../../test/axe";
import { renderApp } from "../../test/render";
const VIEWS = [
  ["/monitor/pipelines", "Pipelines"],
  ["/monitor/quality", "Data quality"],
  ["/monitor/lineage", "Lineage"],
] as const;
const subnav = async () => screen.findByRole("navigation", { name: "Monitor views" });
describe("observability backend elasticsearch", () => {
  it("hides the Pipelines, Data quality and Lineage tabs", async () => {
    renderApp("/monitor");
    const nav = await subnav();
    await screen.findByRole("link", { name: "lake-raw" });
    expect(within(nav).getByRole("link", { name: "Inventory" })).toBeInTheDocument();
    expect(within(nav).getByRole("link", { name: "Streams" })).toBeInTheDocument();
    for (const [, label] of VIEWS) expect(within(nav).queryByRole("link", { name: label })).not.toBeInTheDocument();
  });
  it.each(VIEWS)("%s shows the DataObs notice", async (path, label) => {
    const { container } = renderApp(path);
    expect(await screen.findByText(`${label} arrives with DataObs.`, { exact: false })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: label, level: 2 })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Not permitted" })).not.toBeInTheDocument();
    await expectNoAxeViolations(container);
  });
  it("keeps the views hidden when the status cannot be read", async () => {
    renderApp("/monitor/quality", { signedIn: true }, { getObservabilityStatus: async () => Promise.reject(new Error("down")) });
    expect(await screen.findByText(/Data quality arrives with DataObs/)).toBeInTheDocument();
    expect(within(await subnav()).queryByRole("link", { name: "Data quality" })).not.toBeInTheDocument();
  });
});
describe("observability backend dataobs", () => {
  it("shows the Pipelines, Data quality and Lineage tabs", async () => {
    renderApp("/monitor", { signedIn: true, observabilityBackend: "dataobs" });
    const nav = await subnav();
    for (const [, label] of VIEWS) expect(await within(nav).findByRole("link", { name: label })).toBeInTheDocument();
  });
  it.each([
    ["/monitor/pipelines", "Latest run per pipeline"],
    ["/monitor/quality", "Failed"],
    ["/monitor/lineage", "orders-stream feeds billing-db"],
  ])("%s renders the view, not the notice", async (path, content) => {
    renderApp(path, { signedIn: true, observabilityBackend: "dataobs" });
    expect((await screen.findAllByText(content)).length).toBeGreaterThan(0);
    expect(screen.queryByText(/arrives with DataObs/)).not.toBeInTheDocument();
  });
});

describe("license banner", () => {
  const inDays = (n: number) => new Date(Date.now() + n * 86_400_000).toISOString();
  it("shows an active trial with days left and the pilot notice", async () => {
    const { container } = renderApp("/monitor", { signedIn: true }, { getObservabilityStatus: async () => mockTrialStatus(inDays(10)) });
    const text = await screen.findByText(/trial license active until/);
    expect(text).toHaveTextContent(`until ${inDays(10).slice(0, 10)} (10 days left). Pilot only, not for production.`);
    expect(text).toHaveAttribute("role", "status");
    await expectNoAxeViolations(container);
  });
  it("shows an alert with the expiry date and reasons when the trial expired, and keeps data visible", async () => {
    const { container } = renderApp("/monitor", { signedIn: true }, { getObservabilityStatus: async () => mockExpiredStatus("2026-01-01T00:00:00Z") });
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("license expired on 2026-01-01");
    expect(alert).toHaveTextContent("alerting: the Elasticsearch license has expired");
    expect(await screen.findByRole("link", { name: "lake-raw" })).toBeInTheDocument();
    await expectNoAxeViolations(container);
  });
  it("shows an alert with the reasons for a basic license", async () => {
    renderApp("/monitor", { signedIn: true }, { getObservabilityStatus: async () => mockBasicStatus() });
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("license is basic");
    expect(alert).toHaveTextContent("slo: the Elasticsearch license is basic");
  });
  it("shows no banner for external mode with a platinum license or for an old API status", async () => {
    const platinum = {
      ...mockTrialStatus(inDays(300)),
      mode: "external" as const,
      pilot_only: false,
      license: { type: "platinum" as const, status: "active" as const, expires_at: inDays(300) },
    };
    const first = renderApp("/monitor", { signedIn: true }, { getObservabilityStatus: async () => platinum });
    await screen.findByRole("link", { name: "lake-raw" });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByText(/license/i)).not.toBeInTheDocument();
    first.unmount();
    renderApp("/monitor");
    await screen.findByRole("link", { name: "lake-raw" });
    expect(screen.queryByText(/license/i)).not.toBeInTheDocument();
  });
});
