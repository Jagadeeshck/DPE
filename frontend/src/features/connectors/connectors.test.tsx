import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { expectNoAxeViolations } from "../../test/axe";
import { renderApp } from "../../test/render";
describe("connector catalog", () => {
  it("shows Snowflake capabilities and data owner", async () => {
    renderApp("/connectors", { role: "viewer", signedIn: true });
    expect(await screen.findByRole("heading", { name: "snowflake" })).toBeInTheDocument();
    expect(screen.getByText("read, write")).toBeInTheDocument();
    expect(screen.getByText("database, schema, table")).toBeInTheDocument();
    expect(screen.getByText("data-owner@acme-demo.example")).toBeInTheDocument();
  });
});
describe("access request wizard", () => {
  it("creates a Snowflake request and shows the statements without secrets", async () => {
    const { container } = renderApp("/connectors/request", { role: "builder", signedIn: true });
    await userEvent.type(await screen.findByLabelText("Scope database"), "SALES");
    await userEvent.type(screen.getByLabelText("Scope schema"), "PUBLIC");
    await userEvent.type(screen.getByLabelText("Justification"), "Reporting");
    await userEvent.click(screen.getByRole("button", { name: "Create request" }));
    expect(await screen.findByRole("heading", { name: "Exact statements DPE will run" })).toBeInTheDocument();
    const pre = screen.getByLabelText("Plan preview statements");
    expect(pre).toHaveTextContent("GRANT USAGE ON DATABASE SALES TO ROLE");
    expect(pre.textContent).not.toMatch(/password|secret|token|private_key/i);
    expect(screen.getByText(/Nothing has been granted yet/)).toBeInTheDocument();
    await expectNoAxeViolations(container);
  });
  it("validates required fields", async () => {
    renderApp("/connectors/request", { role: "builder", signedIn: true });
    await userEvent.click(await screen.findByRole("button", { name: "Create request" }));
    expect(await screen.findByText("Enter the database.")).toBeInTheDocument();
    expect(screen.getByText("Explain why you need this access.")).toBeInTheDocument();
  });
  it("warns about write mode", async () => {
    renderApp("/connectors/request", { role: "builder", signedIn: true });
    await userEvent.selectOptions(await screen.findByLabelText("Access mode"), "write");
    expect(screen.getByText(/data owner approval may be required/i)).toBeInTheDocument();
  });
  it("is read-only for a viewer and a suspended tenant", async () => {
    const { unmount } = renderApp("/connectors/request", { role: "viewer", signedIn: true });
    expect(await screen.findByRole("button", { name: "Create request" })).toBeDisabled();
    unmount();
    renderApp("/connectors/request", { role: "admin", tenantStatus: "suspended", signedIn: true });
    expect(await screen.findByRole("button", { name: "Create request" })).toBeDisabled();
    expect(screen.getAllByText(/read-only/).length).toBeGreaterThan(0);
  });
});
describe("requests and approvals", () => {
  it("lists requests and shows detail with write warning and policy results", async () => {
    renderApp("/connectors/requests/ar-2", { role: "viewer", signedIn: true });
    expect(await screen.findByRole("heading", { name: "Request ar-2" })).toBeInTheDocument();
    expect(screen.getByText(/connector.write_needs_owner: failed/)).toBeInTheDocument();
    expect(screen.getByText(/Tenant approver approver@acme-demo.example: approved/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve request" })).not.toBeInTheDocument();
  });
  it("lets an approver approve a read request", async () => {
    renderApp("/connectors/requests/ar-1", { role: "approver", signedIn: true });
    await userEvent.click(await screen.findByRole("button", { name: "Approve request" }));
    expect(await screen.findByText("Request ar-1 approval recorded.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve request" })).not.toBeInTheDocument();
  });
  it("lets an approver reject", async () => {
    renderApp("/connectors/requests/ar-1", { role: "approver", signedIn: true });
    await userEvent.click(await screen.findByRole("button", { name: "Reject request" }));
    expect(await screen.findByText("Request ar-1 rejected.")).toBeInTheDocument();
  });
  it("needs the data owner decision for a write request", async () => {
    renderApp("/connectors/requests/ar-2", { role: "admin", signedIn: true });
    await userEvent.click(await screen.findByRole("button", { name: "Approve request" }));
    expect(await screen.findByText(/Data owner .*: approved/)).toBeInTheDocument();
  });
  it("disables decisions for a suspended tenant", async () => {
    renderApp("/connectors/requests/ar-1", { role: "admin", tenantStatus: "suspended", signedIn: true });
    expect(await screen.findByRole("button", { name: "Approve request" })).toBeDisabled();
  });
});
describe("grants and reviews", () => {
  it("shows expiry, review due badge and revokes after confirmation", async () => {
    renderApp("/connectors/grants", { role: "approver", signedIn: true });
    expect(await screen.findByText("2026-04-15T10:00:00Z")).toBeInTheDocument();
    expect(screen.getAllByText("review due").length).toBe(2);
    await userEvent.click(screen.getByRole("button", { name: "Revoke gr-1" }));
    const dialog = screen.getByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Confirm revoke" }));
    expect(await screen.findByText("Grant gr-1 revoked.")).toBeInTheDocument();
  });
  it("disables revoke for builders", async () => {
    renderApp("/connectors/grants", { role: "builder", signedIn: true });
    expect(await screen.findByRole("button", { name: "Revoke gr-1" })).toBeDisabled();
  });
  it("lists only review_due grants as tasks", async () => {
    renderApp("/connectors/reviews", { role: "approver", signedIn: true });
    expect(await screen.findByRole("button", { name: "Revoke gr-2" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Revoke gr-1" })).not.toBeInTheDocument();
  });
});
describe("plugins", () => {
  it("is forbidden below admin", async () => {
    renderApp("/connectors/plugins", { role: "approver", signedIn: true });
    expect(await screen.findByRole("heading", { name: "Not permitted" })).toBeInTheDocument();
  });
  it("shows signature state and rejects an unsigned plugin", async () => {
    renderApp("/connectors/plugins", { role: "admin", signedIn: true });
    expect(await screen.findByText("signature invalid")).toBeInTheDocument();
    expect(screen.getByText("signature valid")).toBeInTheDocument();
    await userEvent.upload(screen.getByLabelText("Plugin package"), new File(["x"], "acme.tgz"));
    await userEvent.upload(screen.getByLabelText("Plugin signature"), new File([], "acme.sig"));
    await userEvent.click(screen.getByRole("button", { name: "Install plugin" }));
    expect(await screen.findByText(/plugin was rejected/)).toBeInTheDocument();
  });
  it("installs a signed plugin", async () => {
    renderApp("/connectors/plugins", { role: "admin", signedIn: true });
    await userEvent.upload(await screen.findByLabelText("Plugin package"), new File(["x"], "acme.tgz"));
    await userEvent.upload(screen.getByLabelText("Plugin signature"), new File(["sig"], "acme.sig"));
    await userEvent.click(screen.getByRole("button", { name: "Install plugin" }));
    expect(await screen.findByText("Plugin acme 1.0.0 installed.")).toBeInTheDocument();
  });
});
