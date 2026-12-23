import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createFakeAuthority, ISSUER, TEST_CONFIG } from "../../test/fakeAuthority";
import type { FakeAuthorityOptions } from "../../test/fakeAuthority";
import { OidcClient, OidcError, refreshDelayMs, safeReturnTo, TX_KEY } from "./oidcClient";

function setup(options: FakeAuthorityOptions = {}) {
  const authority = createFakeAuthority(options);
  const navigations: string[] = [];
  const store = new Map<string, string>();
  const storage = {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
    removeItem: (k: string) => void store.delete(k),
  };
  const client = new OidcClient(TEST_CONFIG, { fetch: authority.fetch, storage, navigate: (u) => navigations.push(u) });
  const bearers: Array<string | null> = [];
  client.subscribe((b) => bearers.push(b));
  /** Runs the redirect to the provider and returns the callback query string. */
  async function login(returnTo?: string, mutate?: (p: URLSearchParams) => void) {
    await client.startLogin(returnTo);
    return authority.approve(navigations[navigations.length - 1], mutate);
  }
  return { authority, client, navigations, store, bearers, login };
}

describe("OidcClient sign-in", () => {
  it("redirects to the authorization endpoint with PKCE S256, state and nonce", async () => {
    const { client, navigations, store } = setup();
    await client.startLogin("/monitor");
    const url = new URL(navigations[0]);
    const p = url.searchParams;
    expect(url.origin + url.pathname).toBe(`${ISSUER}/authorize`);
    expect(p.get("response_type")).toBe("code");
    expect(p.get("client_id")).toBe("dpe-console");
    expect(p.get("redirect_uri")).toBe(TEST_CONFIG.redirectUri);
    expect(p.get("scope")).toBe("openid profile email");
    expect(p.get("code_challenge_method")).toBe("S256");
    expect(p.get("code_challenge")).toMatch(/^[A-Za-z0-9_-]{43}$/);
    expect(p.get("state")?.length).toBeGreaterThanOrEqual(16);
    expect(p.get("nonce")?.length).toBeGreaterThanOrEqual(16);
    expect(p.has("tenant_id")).toBe(false);
    const tx = JSON.parse(store.get(TX_KEY) ?? "{}");
    expect(url.toString()).not.toContain(tx.verifier);
    expect(tx.returnTo).toBe("/monitor");
  });

  it("exchanges the code with the verifier, keeps tokens in memory and publishes the bearer", async () => {
    const { authority, client, bearers, store, login } = setup();
    const search = await login("/runs");
    const result = await client.completeLogin(search);
    expect(result.returnTo).toBe("/runs");
    expect(client.bearer()).toBe("access-2");
    expect(bearers).toEqual(["access-2"]);
    const form = authority.state.tokenRequests[0];
    expect(form.get("grant_type")).toBe("authorization_code");
    expect(form.get("code_verifier")).toMatch(/^[A-Za-z0-9_-]{43}$/);
    expect(form.has("client_secret")).toBe(false);
    expect(form.has("tenant_id")).toBe(false);
    expect(store.has(TX_KEY)).toBe(false);
    expect(JSON.stringify([...store.entries()])).not.toContain("access-");
    expect(JSON.stringify(window.localStorage)).not.toContain("access-");
    expect(JSON.stringify(window.sessionStorage)).not.toContain("access-");
  });

  it("can send the identity token as the bearer", async () => {
    const authority = createFakeAuthority();
    const store = new Map<string, string>();
    const storage = {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
    };
    const nav: string[] = [];
    const client = new OidcClient({ ...TEST_CONFIG, bearer: "id_token" }, { fetch: authority.fetch, storage, navigate: (u) => nav.push(u) });
    await client.startLogin();
    await client.completeLogin(authority.approve(nav[0]));
    expect(client.bearer()).toBe(authority.state.lastIdToken);
  });

  it("rejects a callback whose state does not match and burns the transaction", async () => {
    const { client, login } = setup();
    const search = await login(undefined, (p) => p.set("state", "forged"));
    await expect(client.completeLogin(search)).rejects.toMatchObject({ code: "state_mismatch" });
    expect(client.bearer()).toBeNull();
    // The same callback cannot be replayed: the transaction is gone.
    await expect(client.completeLogin(search)).rejects.toMatchObject({ code: "no_transaction" });
  });

  it("rejects a callback when no sign-in was started", async () => {
    const { client } = setup();
    await expect(client.completeLogin("?code=abc&state=xyz")).rejects.toMatchObject({ code: "no_transaction" });
  });

  it("rejects an identity token with a wrong nonce or issuer", async () => {
    const a = setup({ wrongNonce: true });
    await expect(a.client.completeLogin(await a.login())).rejects.toMatchObject({ code: "nonce_mismatch" });
    expect(a.client.bearer()).toBeNull();
    const b = setup({ wrongIssuer: true });
    await expect(b.client.completeLogin(await b.login())).rejects.toMatchObject({ code: "invalid_id_token" });
  });

  it("surfaces a provider error without echoing the description", async () => {
    const { client, login } = setup();
    const search = await login(undefined, (p) => {
      p.delete("code");
      p.set("error", "access_denied");
      p.set("error_description", "secret-looking-text");
    });
    const error = await client.completeLogin(search).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(OidcError);
    expect((error as OidcError).code).toBe("provider_error");
    expect((error as OidcError).message).not.toContain("secret-looking-text");
  });

  it("fails when the provider rejects the code and leaks neither code nor verifier in the message", async () => {
    const { client, login, store } = setup();
    const search = await login();
    const verifier = JSON.parse(store.get(TX_KEY) ?? "{}").verifier as string;
    const code = new URLSearchParams(search).get("code") as string;
    const tampered = search.replace(code, "code-unknown");
    const error = (await client.completeLogin(tampered).catch((e: unknown) => e)) as OidcError;
    expect(error.code).toBe("token_exchange_failed");
    expect(error.message).not.toContain(verifier);
    expect(error.message).not.toContain("code-unknown");
  });

  it("expires a transaction after ten minutes", async () => {
    let now = 1_700_000_000_000;
    const authority = createFakeAuthority({}, () => now);
    const store = new Map<string, string>();
    const storage = {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
    };
    const nav: string[] = [];
    const client = new OidcClient(TEST_CONFIG, { fetch: authority.fetch, storage, navigate: (u) => nav.push(u), now: () => now });
    await client.startLogin();
    const search = authority.approve(nav[0]);
    now += 11 * 60 * 1000;
    await expect(client.completeLogin(search)).rejects.toMatchObject({ code: "transaction_expired" });
  });

  it("only returns to paths inside the app", async () => {
    expect(safeReturnTo("/monitor?x=1")).toBe("/monitor?x=1");
    for (const bad of ["//evil.test", "https://evil.test", "evil", "/\\evil", undefined, ""]) {
      expect(safeReturnTo(bad)).toBe("/");
    }
    const { client, login } = setup();
    expect((await client.completeLogin(await login("//evil.test"))).returnTo).toBe("/");
  });
});

describe("OidcClient refresh and sign-out", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("computes the refresh delay one minute before expiry", () => {
    expect(refreshDelayMs(300)).toBe(240_000);
    expect(refreshDelayMs(60)).toBe(30_000);
    expect(refreshDelayMs(0.5)).toBe(1000);
  });

  it("refreshes before expiry and publishes the new bearer", async () => {
    const { authority, client, bearers, login } = setup({ expiresIn: 300 });
    await client.completeLogin(await login());
    expect(bearers).toEqual(["access-2"]);
    await vi.advanceTimersByTimeAsync(239_000);
    expect(authority.state.tokenRequests).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(2_000);
    const refreshRequest = authority.state.tokenRequests[1];
    expect(refreshRequest.get("grant_type")).toBe("refresh_token");
    expect(refreshRequest.has("client_secret")).toBe(false);
    expect(client.bearer()).toBe("access-3");
    expect(bearers).toEqual(["access-2", "access-3"]);
  });

  it("ends the session at expiry when there is no refresh token", async () => {
    const { client, bearers, login } = setup({ expiresIn: 120, noRefreshToken: true });
    await client.completeLogin(await login());
    await vi.advanceTimersByTimeAsync(121_000);
    expect(client.bearer()).toBeNull();
    expect(bearers.slice(-1)[0]).toBeNull();
  });

  it("ends the session when the refresh is refused", async () => {
    const { authority, client, bearers, login } = setup({ expiresIn: 300 });
    await client.completeLogin(await login());
    const realFetch = authority.fetch;
    const refused = vi.fn(async (input: string, init?: RequestInit) =>
      input.endsWith("/token") ? new Response("{}", { status: 400 }) : realFetch(input, init),
    );
    Object.assign(client, { deps: { ...(client as unknown as { deps: object }).deps, fetch: refused } });
    await vi.advanceTimersByTimeAsync(241_000);
    expect(client.bearer()).toBeNull();
    expect(bearers.slice(-1)[0]).toBeNull();
  });

  it("signs out: drops tokens, stops the timer and visits the end-session endpoint with the hint", async () => {
    const { authority, client, bearers, navigations, login } = setup({ endSession: true });
    await client.completeLogin(await login());
    await client.signOut();
    expect(client.bearer()).toBeNull();
    expect(bearers.slice(-1)[0]).toBeNull();
    const logout = new URL(navigations.slice(-1)[0] as string);
    expect(logout.origin + logout.pathname).toBe(`${ISSUER}/logout`);
    expect(logout.searchParams.get("id_token_hint")).toBe(authority.state.lastIdToken);
    expect(logout.searchParams.get("post_logout_redirect_uri")).toBe(TEST_CONFIG.postLogoutRedirectUri);
    const calls = authority.state.tokenRequests.length;
    await vi.advanceTimersByTimeAsync(600_000);
    expect(authority.state.tokenRequests).toHaveLength(calls);
  });

  it("signs out locally when the provider has no end-session endpoint", async () => {
    const { client, navigations, login } = setup();
    await client.completeLogin(await login());
    const before = navigations.length;
    await client.signOut();
    expect(client.bearer()).toBeNull();
    expect(navigations).toHaveLength(before);
  });
});

describe("OidcClient provider override (tenant selection)", () => {
  it("uses the given authority and client id for the redirect and the code exchange, and keeps the return path safe", async () => {
    const { authority, client, navigations, store } = setup();
    await client.startLogin("//evil.example", { authority: ISSUER, clientId: "tenant-two-web" });
    const url = new URL(navigations[0]);
    expect(url.searchParams.get("client_id")).toBe("tenant-two-web");
    const tx = JSON.parse(store.get(TX_KEY) ?? "{}");
    expect(tx.returnTo).toBe("/");
    expect(tx.clientId).toBe("tenant-two-web");
    // A fresh page load builds a new client from the configured defaults. The transaction restores the override.
    const fresh = new OidcClient(TEST_CONFIG, {
      fetch: authority.fetch,
      storage: { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => void store.set(k, v), removeItem: (k) => void store.delete(k) },
      navigate: () => undefined,
    });
    await expect(fresh.completeLogin(authority.approve(navigations[0]))).rejects.toMatchObject({ code: "invalid_id_token" });
  });

  it("does not change the configured provider when no override is given", async () => {
    const { client, navigations } = setup();
    await client.startLogin("/", undefined);
    expect(new URL(navigations[0]).searchParams.get("client_id")).toBe("dpe-console");
  });
});
