import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { expectNoAxeViolations } from "../../test/axe";
import { renderApp } from "../../test/render";
describe("incidents", () => {
  it("lists incidents with severity and state", async () => {
    renderApp("/incidents");
    const row = (await screen.findByRole("link", { name: "search-prod cluster red" })).closest("tr") as HTMLElement;
    expect(row).toHaveTextContent("high");
    expect(row).toHaveTextContent("open");
  });
  it("shows analysis with fallback label, evidence link, remediation diff and no apply control", async () => {
    const { container } = renderApp("/incidents/inc-1");
    expect(await screen.findByText("Deterministic fallback analysis")).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "res-es" })).toHaveAttribute("href", "/monitor/resources/res-es");
    expect(await screen.findByText("components.search.node_count")).toBeInTheDocument();
    expect(screen.getByText("Risk: low")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /apply/i })).not.toBeInTheDocument();
    expect(screen.getByText(/plan, approval and apply/)).toBeInTheDocument();
    expect(screen.queryByText("Cleared", { exact: false, selector: "li" })).not.toBeInTheDocument();
    await expectNoAxeViolations(container);
  });
  it("creates a change request from a remediation and links to it", async () => {
    renderApp("/incidents/inc-1", { role: "builder", signedIn: true });
    await userEvent.click(await screen.findByRole("button", { name: "Create change request" }));
    const link = await screen.findByRole("link", { name: /Open change request cr-/ });
    expect(link.getAttribute("href")).toMatch(/^\/governance\/change-requests\/cr-/);
  });
  it("hides change request creation from a viewer and disables it for a suspended tenant", async () => {
    const view = renderApp("/incidents/inc-1", { role: "viewer", signedIn: true });
    await screen.findByText("components.search.node_count");
    expect(screen.queryByRole("button", { name: "Create change request" })).not.toBeInTheDocument();
    view.unmount();
    renderApp("/incidents/inc-1", { role: "admin", tenantStatus: "suspended", signedIn: true });
    expect(await screen.findByRole("button", { name: "Create change request" })).toBeDisabled();
  });
  it("shows cleared only when the API says cleared", async () => {
    renderApp("/incidents/inc-2");
    expect(await screen.findByText(/^Cleared 2026-01-15T11:00:00Z/)).toBeInTheDocument();
  });
});
