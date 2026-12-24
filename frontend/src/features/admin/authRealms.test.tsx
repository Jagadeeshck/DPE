import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { renderApp } from "../../test/render";
import { MOCK_TOTP_CODE } from "../../api/mockAuth";
import { expectNoAxeViolations } from "../../test/axe";

const PAGES = ["/admin/realms", "/admin/role-mappings", "/admin/local-users"];

describe("auth admin role matrix", () => {
  it.each([["viewer"], ["builder"], ["approver"]] as const)("%s cannot open the auth admin pages", async (role) => {
    for (const route of PAGES) {
      const { unmount } = renderApp(route, { role, signedIn: true });
      expect(await screen.findByRole("heading", { name: "Not permitted" })).toBeInTheDocument();
      unmount();
    }
  });
  it("lists the pages in the admin nav for admins", async () => {
    renderApp("/admin/realms", { role: "admin", signedIn: true });
    const nav = await screen.findByRole("navigation", { name: "Admin views" });
    for (const label of ["Authentication realms", "Role mappings", "Local users"]) {
      expect(within(nav).getByRole("link", { name: label })).toBeInTheDocument();
    }
  });
});

describe("authentication realms page", () => {
  const rows = () => within(screen.getByRole("table", { name: "Authentication realms" })).getAllByRole("row").slice(1);
  const names = () => rows().map((r) => within(r).getAllByRole("cell")[1].textContent);

  it("lists realms in order and reorders them", async () => {
    const { client } = renderApp("/admin/realms", { role: "admin", signedIn: true });
    await screen.findByRole("table", { name: "Authentication realms" });
    expect(names()).toEqual(["dpe-native", "local", "corp-sso"]);
    await userEvent.click(screen.getByRole("button", { name: "Move corp-sso up" }));
    await screen.findByText("corp-sso", { selector: "td" });
    expect(names()).toEqual(["dpe-native", "corp-sso", "local"]);
    expect((await client.listRealms()).map((r) => r.name)).toEqual(["dpe-native", "corp-sso", "local"]);
  });

  it("adds an OIDC realm with a secret reference only", async () => {
    const { client } = renderApp("/admin/realms", { role: "admin", signedIn: true });
    await screen.findByRole("table", { name: "Authentication realms" });
    const form = within(screen.getByRole("form", { name: "Add realm" }));
    await userEvent.type(form.getByLabelText("Realm name"), "partner-idp");
    await userEvent.type(form.getByLabelText("Issuer URL"), "https://partner.example.test");
    await userEvent.type(form.getByLabelText("Audience"), "dpe");
    await userEvent.type(form.getByLabelText("Client ID"), "dpe-web");
    await userEvent.type(form.getByLabelText("Client secret name"), "dpe/partner-client");
    expect(form.queryByLabelText(/password/i)).not.toBeInTheDocument();
    await userEvent.click(form.getByRole("button", { name: "Add realm" }));
    expect(await screen.findByText(/Realm partner-idp added/)).toBeInTheDocument();
    const created = (await client.listRealms()).find((r) => r.name === "partner-idp");
    expect(created?.config.client_secret).toEqual({ backend: "aws_secrets_manager", name: "dpe/partner-client", scope: "acme-demo" });
  });

  it("rejects a value-like secret name", async () => {
    const { client } = renderApp("/admin/realms", { role: "admin", signedIn: true });
    await screen.findByRole("table", { name: "Authentication realms" });
    const form = within(screen.getByRole("form", { name: "Add realm" }));
    await userEvent.type(form.getByLabelText("Realm name"), "bad");
    await userEvent.type(form.getByLabelText("Client secret name"), "AKIAABCDEFGHIJKLMNOP");
    await userEvent.click(form.getByRole("button", { name: "Add realm" }));
    expect(await screen.findByText(/looks like a secret value/)).toBeInTheDocument();
    expect(await client.listRealms()).toHaveLength(3);
  });

  it("shows the result of a connection test", async () => {
    renderApp("/admin/realms", { role: "admin", signedIn: true });
    await screen.findByRole("table", { name: "Authentication realms" });
    await userEvent.click(screen.getByRole("button", { name: "Test corp-sso" }));
    const result = await screen.findByRole("list", { name: "Test result for corp-sso" });
    expect(within(result).getByText("jwks: passed")).toBeInTheDocument();
    expect(within(result).getByText("Overall: passed")).toBeInTheDocument();
  });

  it("disables a realm and protects the built-in one", async () => {
    const { client } = renderApp("/admin/realms", { role: "admin", signedIn: true });
    await screen.findByRole("table", { name: "Authentication realms" });
    expect(screen.getByRole("button", { name: "Disable dpe-native" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Delete dpe-native" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Disable corp-sso" }));
    expect(await screen.findByRole("button", { name: "Enable corp-sso" })).toBeInTheDocument();
    expect((await client.listRealms()).find((r) => r.name === "corp-sso")?.enabled).toBe(false);
  });

  it("edits a realm", async () => {
    const { client } = renderApp("/admin/realms", { role: "admin", signedIn: true });
    await screen.findByRole("table", { name: "Authentication realms" });
    await userEvent.click(screen.getByRole("button", { name: "Edit corp-sso" }));
    const form = within(screen.getByRole("form", { name: "Save realm" }));
    const audience = form.getByLabelText("Audience");
    await userEvent.clear(audience);
    await userEvent.type(audience, "dpe-prod");
    await userEvent.click(form.getByRole("button", { name: "Save realm" }));
    expect(await screen.findByText(/Realm corp-sso updated/)).toBeInTheDocument();
    expect((await client.listRealms()).find((r) => r.name === "corp-sso")?.config.audience).toBe("dpe-prod");
  });

  it("is read-only for a suspended tenant", async () => {
    renderApp("/admin/realms", { role: "admin", tenantStatus: "suspended", signedIn: true });
    await screen.findByRole("table", { name: "Authentication realms" });
    expect(screen.getByText(/This page is read-only/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add realm" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Move corp-sso up" })).toBeDisabled();
  });
});

describe("role mappings page", () => {
  it("previews a mapping without saving it", async () => {
    const { client } = renderApp("/admin/role-mappings", { role: "admin", signedIn: true });
    await screen.findByRole("table", { name: "Role mappings" });
    const form = within(screen.getByRole("form", { name: "Preview mapping" }));
    await userEvent.click(form.getByLabelText("Preview claims (JSON)"));
    await userEvent.clear(form.getByLabelText("Preview claims (JSON)"));
    await userEvent.paste('{"groups": ["dpe-admins"]}');
    await userEvent.click(form.getByRole("button", { name: "Preview" }));
    const result = await screen.findByRole("status", { name: "Preview result" });
    expect(within(result).getByText("Resulting role: admin")).toBeInTheDocument();
    expect(within(result).getByText("Matched: platform-admins")).toBeInTheDocument();
    expect(await client.listRoleMappings()).toHaveLength(1);
  });

  it("explains an identity that matches nothing", async () => {
    renderApp("/admin/role-mappings", { role: "admin", signedIn: true });
    await screen.findByRole("table", { name: "Role mappings" });
    await userEvent.click(screen.getByRole("button", { name: "Preview" }));
    expect(await screen.findByText(/would be denied/)).toBeInTheDocument();
  });

  it("rejects claims that are not a JSON object", async () => {
    renderApp("/admin/role-mappings", { role: "admin", signedIn: true });
    await screen.findByRole("table", { name: "Role mappings" });
    const claims = screen.getByLabelText("Preview claims (JSON)");
    await userEvent.clear(claims);
    await userEvent.type(claims, "nope");
    await userEvent.click(screen.getByRole("button", { name: "Preview" }));
    expect(await screen.findByText("Claims must be a JSON object.")).toBeInTheDocument();
  });

  it("saves an all-of rule with an exclusion", async () => {
    const { client } = renderApp("/admin/role-mappings", { role: "admin", signedIn: true });
    await screen.findByRole("table", { name: "Role mappings" });
    const form = within(screen.getByRole("form", { name: "Add mapping" }));
    await userEvent.type(form.getByLabelText("Mapping name"), "builders");
    await userEvent.selectOptions(form.getByLabelText("Role to grant"), "builder");
    await userEvent.selectOptions(form.getByLabelText("Match"), "all");
    await userEvent.clear(form.getByLabelText("Field 1"));
    await userEvent.type(form.getByLabelText("Field 1"), "email");
    await userEvent.selectOptions(form.getByLabelText("Operator 1"), "glob");
    await userEvent.type(form.getByLabelText("Value 1"), "*@acme-demo.example");
    await userEvent.click(form.getByRole("button", { name: "Add condition" }));
    await userEvent.click(form.getByLabelText("Exclude condition 2"));
    await userEvent.clear(form.getByLabelText("Field 2"));
    await userEvent.type(form.getByLabelText("Field 2"), "username");
    await userEvent.selectOptions(form.getByLabelText("Operator 2"), "equals");
    await userEvent.type(form.getByLabelText("Value 2"), "contractor");
    await userEvent.click(form.getByRole("button", { name: "Save mapping" }));
    expect(await screen.findByText(/Mapping builders saved/)).toBeInTheDocument();
    const saved = (await client.listRoleMappings()).find((m) => m.name === "builders");
    expect(saved?.roles).toEqual(["builder"]);
    expect(saved?.rules).toEqual({
      all: [{ field: { name: "email", glob: "*@acme-demo.example" } }, { except: { field: { name: "username", equals: "contractor" } } }],
    });
  });

  it("deletes a mapping", async () => {
    const { client } = renderApp("/admin/role-mappings", { role: "admin", signedIn: true });
    await screen.findByRole("table", { name: "Role mappings" });
    await userEvent.click(screen.getByRole("button", { name: "Delete mapping platform-admins" }));
    expect(await screen.findByText(/Mapping platform-admins deleted/)).toBeInTheDocument();
    expect(await client.listRoleMappings()).toHaveLength(0);
  });
});

describe("local users page", () => {
  it("creates a user and shows the one-time password once", async () => {
    const { client } = renderApp("/admin/local-users", { role: "admin", signedIn: true });
    await screen.findByRole("table", { name: "Local users" });
    const form = within(screen.getByRole("form", { name: "Create local user" }));
    await userEvent.type(form.getByLabelText("Username"), "carol");
    await userEvent.type(form.getByLabelText("Email"), "carol@acme-demo.example");
    await userEvent.click(form.getByRole("button", { name: "Create user" }));
    expect(await screen.findByText(/One-time password for carol/)).toBeInTheDocument();
    expect((await client.listLocalUsers()).some((u) => u.username === "carol")).toBe(true);
    await userEvent.click(screen.getByRole("button", { name: "Disable carol" }));
    expect(await screen.findByRole("button", { name: "Enable carol" })).toBeInTheDocument();
    expect(screen.queryByText(/One-time password for carol/)).not.toBeInTheDocument();
  });

  it("disables, unlocks and force-resets a user", async () => {
    renderApp("/admin/local-users", { role: "admin", signedIn: true });
    await screen.findByRole("table", { name: "Local users" });
    expect(screen.getByRole("button", { name: "Unlock alice" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Unlock bob" }));
    expect(await screen.findByText(/User bob unlocked/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Unlock bob" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Force password reset for bob" }));
    expect(await screen.findByText(/One-time password for bob/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Disable bob" }));
    expect(await screen.findByRole("button", { name: "Enable bob" })).toBeInTheDocument();
  });

  it("enrols MFA and shows the key and recovery codes only until dismissed", async () => {
    renderApp("/admin/local-users", { role: "admin", signedIn: true });
    await screen.findByRole("table", { name: "Local users" });
    await userEvent.click(screen.getByRole("button", { name: "Set up authenticator" }));
    expect(await screen.findByText(/Setup key/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Authenticator code to confirm"), MOCK_TOTP_CODE);
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    const codes = await screen.findByRole("list", { name: "Recovery codes" });
    expect(within(codes).getAllByRole("listitem").length).toBeGreaterThan(0);
    expect(screen.queryByText(/Setup key/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "I have saved these codes" }));
    expect(screen.queryByRole("list", { name: "Recovery codes" })).not.toBeInTheDocument();
  });

  it("shows a generic message for a wrong enrolment code", async () => {
    renderApp("/admin/local-users", { role: "admin", signedIn: true });
    await screen.findByRole("table", { name: "Local users" });
    await userEvent.click(screen.getByRole("button", { name: "Set up authenticator" }));
    await userEvent.type(await screen.findByLabelText("Authenticator code to confirm"), "000000");
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText(/code was not accepted/)).toBeInTheDocument();
  });
});

describe("auth pages accessibility", () => {
  it.each(PAGES)("%s has no axe violations", async (route) => {
    const { container } = renderApp(route, { role: "admin", signedIn: true });
    await screen.findByRole("heading", { name: "Administration" });
    await screen.findAllByRole("table");
    await expectNoAxeViolations(container);
  });
});
