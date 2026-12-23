import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiError } from "../api/client";
import { createMockClient } from "../api/mockClient";
import { createFakeAuthority, ISSUER, TEST_CONFIG } from "../test/fakeAuthority";
import { renderApp } from "../test/render";
import { OidcClient } from "./oidc/oidcClient";
import { roleAtLeast } from "./SessionProvider";

describe("session", () => {
  it("orders roles", () => {
    expect(roleAtLeast("admin", "approver")).toBe(true);
    expect(roleAtLeast("viewer", "builder")).toBe(false);
  });

  it("sign out returns to the sign-in page", async () => {
    renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("heading", { name: "Sign in to DPE" })).toBeInTheDocument();
  });

  it("mock rejects writes from a suspended tenant with tenant_suspended", async () => {
    const client = createMockClient({ role: "admin", tenantStatus: "suspended", signedIn: true });
    await expect(client.createProject("x")).rejects.toMatchObject({ status: 403, code: "tenant_suspended" });
    await expect(client.createProject("x")).rejects.toBeInstanceOf(ApiError);
  });

  it("mock rejects writes from a viewer", async () => {
    const client = createMockClient({ role: "viewer", signedIn: true });
    await expect(client.createProject("x")).rejects.toMatchObject({ status: 403, code: "forbidden" });
  });
});

describe("tenant selection", () => {
  const others = [
    { tenant_id: "globex", name: "Globex", role: "viewer" as const, tenant_status: "active" as const, oidc_issuer: ISSUER, oidc_client_id: "globex-web" },
    { tenant_id: "initech", name: "Initech", role: "builder" as const, tenant_status: "active" as const, oidc_issuer: null, oidc_client_id: null },
  ];

  function fixture() {
    const authority = createFakeAuthority();
    const navigations: string[] = [];
    const store = new Map<string, string>();
    const storage = {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
    };
    const oidc = new OidcClient(TEST_CONFIG, { fetch: authority.fetch, storage, navigate: (u) => navigations.push(u) });
    return { navigations, oidc };
  }

  it("starts the OIDC flow against the chosen membership's issuer and client id", async () => {
    const f = fixture();
    renderApp("/", { signedIn: true, otherMemberships: others }, {}, { oidc: f.oidc });
    const select = await screen.findByRole("combobox", { name: "Switch tenant" });
    expect(screen.getByRole("option", { name: "initech (builder)" })).toBeDisabled();
    await userEvent.selectOptions(select, "globex");
    await waitFor(() => expect(f.navigations).toHaveLength(1));
    const url = new URL(f.navigations[0]);
    expect(url.origin).toBe(ISSUER);
    expect(url.searchParams.get("client_id")).toBe("globex-web");
    expect(url.searchParams.has("tenant_id")).toBe(false);
  });

  it("offers no switch without SSO", async () => {
    renderApp("/", { signedIn: true, otherMemberships: others });
    await screen.findByText(/Tenant acme-demo/);
    expect(screen.queryByRole("combobox", { name: "Switch tenant" })).not.toBeInTheDocument();
  });
});
