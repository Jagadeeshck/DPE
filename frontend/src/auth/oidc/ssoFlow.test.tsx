import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../api/client";
import type { DpeClient } from "../../api/client";
import { createMockClient } from "../../api/mockClient";
import { createFakeAuthority, TEST_CONFIG } from "../../test/fakeAuthority";
import type { FakeAuthorityOptions } from "../../test/fakeAuthority";
import { renderApp } from "../../test/render";
import { OidcClient } from "./oidcClient";

function fixture(options: FakeAuthorityOptions = {}) {
  const authority = createFakeAuthority(options);
  const store = new Map<string, string>();
  const storage = {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
    removeItem: (k: string) => void store.delete(k),
  };
  const navigations: string[] = [];
  const oidc = new OidcClient(TEST_CONFIG, { fetch: authority.fetch, storage, navigate: (u) => navigations.push(u) });
  const tokens: Array<string | null> = [];
  const base = createMockClient({ role: "approver", signedIn: false });
  // Every method of one mock instance, so that setToken and getMe share the same session state.
  const overrides: Partial<DpeClient> = {
    ...base,
    setToken: (t) => {
      tokens.push(t);
      base.setToken(t);
    },
  };
  return { authority, oidc, navigations, tokens, base, overrides, store };
}

afterEach(() => vi.restoreAllMocks());

describe("SSO sign-in and sign-out with a fake authority", () => {
  it("signs in through the provider redirect, returns to the requested page, then signs out", async () => {
    const f = fixture({ endSession: true });
    // 1. Unauthenticated visit to a protected page lands on the sign-in page.
    const first = renderApp("/approvals", { signedIn: false }, f.overrides, { oidc: f.oidc });
    await userEvent.click(await screen.findByRole("button", { name: "Sign in with SSO" }));
    await waitFor(() => expect(f.navigations).toHaveLength(1));
    expect(new URL(f.navigations[0]).searchParams.get("code_challenge_method")).toBe("S256");
    first.unmount();
    // 2. The provider sends the browser back. The page loads fresh.
    const search = f.authority.approve(f.navigations[0]);
    renderApp(`/auth/callback${search}`, { signedIn: false }, f.overrides, { oidc: f.oidc, strict: true });
    expect(await screen.findByRole("heading", { name: "Approvals" })).toBeInTheDocument();
    expect(screen.getByText(/Tenant acme-demo · approver/)).toBeInTheDocument();
    expect(f.tokens).toContain("access-2");
    expect(f.authority.state.tokenRequests).toHaveLength(1);
    // 3. Sign out drops the tokens and visits the end-session endpoint.
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("heading", { name: "Sign in to DPE" })).toBeInTheDocument();
    expect(f.tokens.slice(-1)[0]).toBeNull();
    expect(f.oidc.bearer()).toBeNull();
    await waitFor(() => expect(new URL(f.navigations.slice(-1)[0] as string).pathname).toBe("/logout"));
  });

  it("shows an error and a way back when the callback state does not match", async () => {
    const f = fixture();
    await f.oidc.startLogin();
    const search = f.authority.approve(f.navigations[0], (p) => p.set("state", "forged"));
    renderApp(`/auth/callback${search}`, { signedIn: false }, f.overrides, { oidc: f.oidc });
    expect(await screen.findByText(/did not match this browser session/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to sign in" })).toHaveAttribute("href", "/signin");
    expect(f.tokens).not.toContain("access-2");
    expect(f.authority.state.tokenRequests).toHaveLength(0);
  });

  it("drops the tokens when the API does not accept the sign-in", async () => {
    const f = fixture();
    await f.oidc.startLogin();
    const search = f.authority.approve(f.navigations[0]);
    const overrides: Partial<DpeClient> = {
      ...f.overrides,
      getMe: async () => {
        throw new ApiError(401, "unauthorized");
      },
    };
    renderApp(`/auth/callback${search}`, { signedIn: false }, overrides, { oidc: f.oidc });
    expect(await screen.findByText(/did not accept this sign-in/)).toBeInTheDocument();
    expect(f.oidc.bearer()).toBeNull();
  });

  it("offers SSO only when a provider is configured", async () => {
    renderApp("/signin", { signedIn: false });
    await screen.findByRole("heading", { name: "Sign in to DPE" });
    expect(screen.queryByRole("button", { name: "Sign in with SSO" })).not.toBeInTheDocument();
  });

  it("ends the session when the provider session expires", async () => {
    const f = fixture({ noRefreshToken: true, expiresIn: 1 });
    await f.oidc.startLogin();
    const search = f.authority.approve(f.navigations[0]);
    renderApp(`/auth/callback${search}`, { signedIn: false }, f.overrides, { oidc: f.oidc });
    expect(await screen.findByRole("button", { name: "Sign out" })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Sign in to DPE" })).toBeInTheDocument();
  });
});
