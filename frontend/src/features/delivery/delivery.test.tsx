import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { expectNoAxeViolations } from "../../test/axe";
import { renderApp } from "../../test/render";
describe("delivery", () => {
  it("shows deployments, pipeline runs, DORA and findings with the gate", async () => {
    const { container } = renderApp("/delivery");
    expect(await screen.findByText("Gate passed: no high or critical findings.")).toBeInTheDocument();
    expect(await screen.findByText("2.5 per day")).toBeInTheDocument();
    expect(await screen.findByText("build-and-test")).toBeInTheDocument();
    // CI error text stays text.
    expect(await screen.findByText(/<script>alert\(1\)<\/script> terraform plan failed/)).toBeInTheDocument();
    expect(container.querySelector("script")).toBeNull();
    await expectNoAxeViolations(container);
  });
  it("shows no data when DORA has none", async () => {
    renderApp("/delivery", { signedIn: true }, { getDora: async () => ({ status: "no_data" }) });
    const card = (await screen.findByRole("heading", { name: /DORA metrics/ })).closest("section, div") as HTMLElement;
    await waitFor(() => expect(within(card.parentElement as HTMLElement).getAllByText("no data").length).toBeGreaterThan(0));
    expect(screen.queryByText("2.5 per day")).not.toBeInTheDocument();
  });
});
describe("sre", () => {
  it("shows SLOs with burn rate, anomalies, Alert_Zero, on-call and handover as text", async () => {
    const { container } = renderApp("/sre");
    expect(await screen.findByText("2.4")).toBeInTheDocument();
    expect(await screen.findByText("search latency")).toBeInTheDocument();
    expect(await screen.findByText("62.0%")).toBeInTheDocument();
    expect(await screen.findByText(/Escalation: sre-lead, eng-manager/)).toBeInTheDocument();
    expect(await screen.findByText(/<img src=x onerror=alert\(1\)> restarted consumer/)).toBeInTheDocument();
    expect(container.querySelector("main img")).toBeNull();
  });
  it("requires an expiry for a standing approval and creates it", async () => {
    renderApp("/sre", { role: "approver", signedIn: true });
    await userEvent.click(await screen.findByRole("button", { name: "Create standing approval" }));
    expect(await screen.findByText("Expiry is required.")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/Expires at/), "2999-01-01T00:00");
    await userEvent.type(screen.getByLabelText("Environment ids"), "env-dev");
    await userEvent.click(screen.getByRole("button", { name: "Create standing approval" }));
    expect(await screen.findByText("Standing approval created.")).toBeInTheDocument();
    expect(await screen.findByText("0 of 1")).toBeInTheDocument();
  });
  it("hides the create form from a viewer and builder", async () => {
    for (const role of ["viewer", "builder"] as const) {
      const view = renderApp("/sre", { role, signedIn: true });
      await screen.findByText("search latency");
      expect(screen.queryByRole("button", { name: "Create standing approval" })).not.toBeInTheDocument();
      view.unmount();
    }
  });
  it("disables creation for a suspended tenant", async () => {
    renderApp("/sre", { role: "admin", tenantStatus: "suspended", signedIn: true });
    expect(await screen.findByRole("button", { name: "Create standing approval" })).toBeDisabled();
  });
});
