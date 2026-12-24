import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { SecretRefField, validateSecretName } from "../../design";
import { render } from "@testing-library/react";
import { expectNoAxeViolations } from "../../test/axe";
import { renderApp } from "../../test/render";
const ROUTES = ["/admin", "/admin/connections", "/admin/policies", "/admin/usage", "/admin/settings", "/admin/audit"];
describe("admin role matrix", () => {
  it.each([["viewer"], ["builder"], ["approver"]] as const)("%s is forbidden on every admin route", async (role) => {
    for (const route of ROUTES) {
      const { unmount } = renderApp(route, { role, signedIn: true });
      expect(await screen.findByRole("heading", { name: "Not permitted" })).toBeInTheDocument();
      unmount();
    }
  });
  it("hides Admin from the nav for non-admins and shows it for admin", async () => {
    const { unmount } = renderApp("/", { role: "approver", signedIn: true });
    await screen.findByRole("link", { name: "Governance" });
    expect(screen.queryByRole("link", { name: "Admin" })).not.toBeInTheDocument();
    unmount();
    renderApp("/", { role: "admin", signedIn: true });
    expect(await screen.findByRole("link", { name: "Admin" })).toBeInTheDocument();
  });
  it("shows the identity provider note instead of a user list", async () => {
    renderApp("/admin", { role: "admin", signedIn: true });
    expect(await screen.findByText(/managed by your identity provider/)).toBeInTheDocument();
  });
});
describe("admin screens", () => {
  it("shows connections and verify results", async () => {
    renderApp("/admin/connections", { role: "admin", signedIn: true });
    expect(await screen.findByText("aws_secrets_manager:dpe/aws-role")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Verify conn-2" }));
    expect(await screen.findByText(/secret_resolves: failed/)).toBeInTheDocument();
  });
  it("marks unvalidated providers as Preview in the connection lists", async () => {
    renderApp("/admin/connections", { role: "admin", signedIn: true, validatedProviders: ["aws"] });
    await screen.findByText("aws_secrets_manager:dpe/aws-role");
    const rows = screen.getByRole("table", { name: "Cloud connections" }).querySelectorAll("tbody tr");
    const badge = (i: number) => within(rows[i] as HTMLElement).queryByRole("img", { name: "Preview: not yet validated on a real account" });
    expect(badge(0)).not.toBeInTheDocument();
    expect(badge(1)).toBeInTheDocument();
    expect(screen.getAllByRole("option", { name: "gcp (Preview)" }).length).toBeGreaterThan(0);
    expect(screen.getAllByRole("option", { name: "aws" }).length).toBeGreaterThan(0);
  });
  it("creates a connection from a reference with the tenant as scope", async () => {
    const { client } = renderApp("/admin/connections", { role: "admin", signedIn: true });
    await screen.findByText("aws_secrets_manager:dpe/aws-role");
    expect(screen.getByLabelText("Connection secret scope")).toHaveValue("acme-demo");
    expect(screen.getByLabelText("Connection secret scope")).toHaveAttribute("readonly");
    await userEvent.selectOptions(screen.getByLabelText("Connection provider"), "azure");
    await userEvent.type(screen.getByLabelText("Connection secret name"), "dpe/azure-sp");
    await userEvent.click(screen.getByRole("button", { name: "Create connection" }));
    expect(await screen.findByText(/Connection created/)).toBeInTheDocument();
    expect((await client.listConnections()).some((c) => c.secret_ref.name === "dpe/azure-sp")).toBe(true);
  });
  it("rejects a value-like secret name", async () => {
    const { client } = renderApp("/admin/connections", { role: "admin", signedIn: true });
    await screen.findByText("aws_secrets_manager:dpe/aws-role");
    await userEvent.selectOptions(screen.getByLabelText("Connection provider"), "aws");
    await userEvent.type(screen.getByLabelText("Connection secret name"), "AKIAABCDEFGHIJKLMNOP");
    await userEvent.click(screen.getByRole("button", { name: "Create connection" }));
    expect(await screen.findByText(/looks like a secret value/)).toBeInTheDocument();
    expect(await client.listConnections()).toHaveLength(2);
  });
  it("disables writes for a suspended tenant", async () => {
    renderApp("/admin/connections", { role: "admin", tenantStatus: "suspended", signedIn: true });
    expect(await screen.findByRole("button", { name: "Create connection" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Register account" })).toBeDisabled();
    expect(screen.getByText(/This page is read-only/)).toBeInTheDocument();
  });
  it("shows policies with the lock text", async () => {
    renderApp("/admin/policies", { role: "admin", signedIn: true });
    expect(await screen.findAllByText(/Locked: platform rule/)).toHaveLength(2);
    expect(screen.getByText("Tenant can override")).toBeInTheDocument();
  });
  it("shows usage for the session tenant only", async () => {
    renderApp("/admin/usage", { role: "admin", signedIn: true });
    expect(await screen.findByText(/Quotas and usage for tenant acme-demo/)).toBeInTheDocument();
    expect(screen.getByText("deployment_runs_per_month")).toBeInTheDocument();
  });
  it("shows observability mode and notification note", async () => {
    renderApp("/admin/settings", { role: "admin", signedIn: true });
    expect(await screen.findByText(/Mode: not reported/)).toBeInTheDocument();
    expect(screen.getByText(/not configurable through API v1/)).toBeInTheDocument();
  });
  it("shows audit hash chain fields as text", async () => {
    renderApp("/admin/audit", { role: "admin", signedIn: true });
    expect(await screen.findByText("h4d5e6")).toBeInTheDocument();
    expect(screen.getAllByText("h1a2b3").length).toBeGreaterThan(0);
    expect(screen.getByText("none (first event)")).toBeInTheDocument();
  });
});
describe("secret safety", () => {
  it("validateSecretName rejects values and accepts names", () => {
    expect(validateSecretName("dpe/aws-role")).toBeNull();
    expect(validateSecretName("")).not.toBeNull();
    expect(validateSecretName("AKIAABCDEFGHIJKLMNOP")).not.toBeNull();
    expect(validateSecretName("ghp_abcdefghijklmnop")).not.toBeNull();
    expect(validateSecretName("pass word")).not.toBeNull();
    expect(validateSecretName("a=b")).not.toBeNull();
    expect(validateSecretName("x".repeat(200))).not.toBeNull();
  });
  it("SecretRefField has no password input", () => {
    const { container } = render(
      <SecretRefField label="Secret" value={{ backend: "aws_secrets_manager", name: "" }} scope="t" onChange={() => undefined} />,
    );
    expect(container.querySelector('input[type="password"]')).toBeNull();
  });
  it.each(ROUTES)("%s renders no password input", async (route) => {
    const { container } = renderApp(route, { role: "admin", signedIn: true });
    await screen.findByRole("heading", { name: "Administration" });
    await new Promise((r) => setTimeout(r, 20));
    expect(container.querySelector('input[type="password"]')).toBeNull();
  });
  it("has no axe violations on connections", async () => {
    const { container } = renderApp("/admin/connections", { role: "admin", signedIn: true });
    await screen.findByText("aws_secrets_manager:dpe/aws-role");
    await expectNoAxeViolations(container);
  });
});
