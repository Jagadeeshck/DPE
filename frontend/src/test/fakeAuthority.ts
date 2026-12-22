import { base64UrlEncode, createCodeChallenge } from "../auth/oidc/pkce";
import type { OidcConfig } from "../auth/oidc/config";
import type { OidcDeps } from "../auth/oidc/oidcClient";

export const ISSUER = "https://idp.test";
export const TEST_CONFIG: OidcConfig = {
  authority: ISSUER,
  clientId: "dpe-console",
  redirectUri: "https://dpe.test/auth/callback",
  postLogoutRedirectUri: "https://dpe.test/signin",
  scope: "openid profile email",
  bearer: "access_token",
};

/** Builds an unsigned JWT at run time. The browser client does not verify signatures. */
export function makeJwt(claims: Record<string, unknown>): string {
  const enc = (o: unknown) => base64UrlEncode(new TextEncoder().encode(JSON.stringify(o)));
  return `${enc({ alg: "none", typ: "JWT" })}.${enc(claims)}.${base64UrlEncode(new Uint8Array([1, 2, 3]))}`;
}

interface Grant {
  challenge: string;
  nonce: string;
  redirectUri: string;
  clientId: string;
}

export interface FakeAuthorityOptions {
  expiresIn?: number;
  /** Issue no refresh token. */
  noRefreshToken?: boolean;
  /** Put a different nonce in the identity token. */
  wrongNonce?: boolean;
  /** Report a different issuer in the identity token. */
  wrongIssuer?: boolean;
  /** Advertise an end-session endpoint. */
  endSession?: boolean;
}

/**
 * An in-process identity provider. `fetch` answers discovery and token requests. `approve` plays the user and the
 * authorization endpoint: it checks the request and returns the callback query string.
 */
export function createFakeAuthority(options: FakeAuthorityOptions = {}, clock: () => number = () => Date.now()) {
  const grants = new Map<string, Grant>();
  const refreshTokens = new Set<string>();
  const state = { counter: 0, tokenRequests: [] as URLSearchParams[], lastIdToken: "" };
  const expiresIn = options.expiresIn ?? 300;

  function issue(nonce: string | undefined, withRefresh: boolean) {
    const n = ++state.counter;
    const claims: Record<string, unknown> = {
      iss: options.wrongIssuer ? "https://other.test" : ISSUER,
      aud: TEST_CONFIG.clientId,
      sub: "user-1",
      exp: Math.floor(clock() / 1000) + expiresIn,
    };
    if (nonce !== undefined) claims.nonce = options.wrongNonce ? "not-the-nonce" : nonce;
    state.lastIdToken = makeJwt(claims);
    const body: Record<string, unknown> = {
      token_type: "Bearer",
      access_token: `access-${n}`,
      id_token: state.lastIdToken,
      expires_in: expiresIn,
    };
    if (withRefresh && !options.noRefreshToken) {
      const rt = `refresh-${n}`;
      refreshTokens.add(rt);
      body.refresh_token = rt;
    }
    return body;
  }

  const json = (body: unknown, status = 200) =>
    new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

  const fetch: OidcDeps["fetch"] = async (input, init) => {
    if (input === `${ISSUER}/.well-known/openid-configuration`) {
      return json({
        issuer: ISSUER,
        authorization_endpoint: `${ISSUER}/authorize`,
        token_endpoint: `${ISSUER}/token`,
        ...(options.endSession ? { end_session_endpoint: `${ISSUER}/logout` } : {}),
      });
    }
    if (input === `${ISSUER}/token`) {
      const form = new URLSearchParams(String(init?.body));
      state.tokenRequests.push(form);
      if (form.has("client_secret")) return json({ error: "invalid_client" }, 401);
      if (form.get("grant_type") === "authorization_code") {
        const grant = grants.get(form.get("code") ?? "");
        grants.delete(form.get("code") ?? "");
        const verifier = form.get("code_verifier") ?? "";
        if (
          !grant ||
          grant.clientId !== form.get("client_id") ||
          grant.redirectUri !== form.get("redirect_uri") ||
          (await createCodeChallenge(verifier)) !== grant.challenge
        ) {
          return json({ error: "invalid_grant" }, 400);
        }
        return json(issue(grant.nonce, true));
      }
      if (form.get("grant_type") === "refresh_token") {
        const rt = form.get("refresh_token") ?? "";
        if (!refreshTokens.delete(rt)) return json({ error: "invalid_grant" }, 400);
        return json(issue(undefined, true));
      }
    }
    return json({ error: "not_found" }, 404);
  };

  /** The user approves the request. Returns the callback query string, or an error response when the request is invalid. */
  function approve(authorizationUrl: string, mutate?: (p: URLSearchParams) => void): string {
    const url = new URL(authorizationUrl);
    const p = url.searchParams;
    if (url.origin + url.pathname !== `${ISSUER}/authorize`) throw new Error("unexpected authorization endpoint");
    if (p.get("response_type") !== "code" || p.get("code_challenge_method") !== "S256") throw new Error("bad request");
    const code = `code-${++state.counter}`;
    grants.set(code, {
      challenge: p.get("code_challenge") ?? "",
      nonce: p.get("nonce") ?? "",
      redirectUri: p.get("redirect_uri") ?? "",
      clientId: p.get("client_id") ?? "",
    });
    const out = new URLSearchParams({ code, state: p.get("state") ?? "" });
    mutate?.(out);
    return `?${out.toString()}`;
  }

  return { fetch, approve, state };
}
