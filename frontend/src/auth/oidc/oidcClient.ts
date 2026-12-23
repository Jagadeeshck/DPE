import type { OidcConfig } from "./config";
import { base64UrlDecode, createCodeChallenge, createCodeVerifier, randomString } from "./pkce";

/**
 * OIDC authorization-code flow with PKCE for a public browser client (no client secret).
 * Tokens stay in this object's memory. Only the short-lived sign-in transaction (state, nonce, code verifier)
 * is kept in sessionStorage while the browser is away at the identity provider, and it is deleted on return.
 * This module talks to the identity provider only. It never calls the DPE API and never sends a tenant id.
 */

export const TX_KEY = "dpe.oidc.tx";
const TX_MAX_AGE_MS = 10 * 60 * 1000;
const EXPIRY_SKEW_SECONDS = 60;
const CLOCK_SKEW_SECONDS = 120;

export type OidcErrorCode =
  | "discovery_failed"
  | "no_transaction"
  | "transaction_expired"
  | "state_mismatch"
  | "provider_error"
  | "missing_code"
  | "token_exchange_failed"
  | "invalid_token_response"
  | "invalid_id_token"
  | "nonce_mismatch"
  | "refresh_failed";

/** The message never contains a code, token or verifier. */
export class OidcError extends Error {
  readonly code: OidcErrorCode;
  constructor(code: OidcErrorCode, message: string) {
    super(message);
    this.name = "OidcError";
    this.code = code;
  }
}

interface Discovery {
  issuer: string;
  authorization_endpoint: string;
  token_endpoint: string;
  end_session_endpoint?: string;
}

interface Transaction {
  state: string;
  nonce: string;
  verifier: string;
  returnTo: string;
  createdAt: number;
  /** Set when the sign-in targets another provider than the configured one (tenant selection). */
  authority?: string;
  clientId?: string;
}

/** Per-call provider settings. Both must be given. They replace the configured authority and client id. */
export interface LoginTarget {
  authority: string;
  clientId: string;
}

interface Tokens {
  accessToken: string;
  idToken?: string;
  refreshToken?: string;
  /** Epoch milliseconds. */
  expiresAt: number;
}

export interface OidcDeps {
  fetch: (input: string, init?: RequestInit) => Promise<Response>;
  storage: Pick<Storage, "getItem" | "setItem" | "removeItem">;
  /** Moves the browser to the identity provider or back to the app. */
  navigate: (url: string) => void;
  now: () => number;
}

function defaultDeps(): OidcDeps {
  return {
    fetch: (input, init) => globalThis.fetch(input, init),
    storage: window.sessionStorage,
    navigate: (url) => window.location.assign(url),
    now: () => Date.now(),
  };
}

/** Delay before the next refresh: one minute before expiry, or half the lifetime for short-lived tokens. */
export function refreshDelayMs(expiresInSeconds: number): number {
  const lead = expiresInSeconds > 2 * EXPIRY_SKEW_SECONDS ? expiresInSeconds - EXPIRY_SKEW_SECONDS : expiresInSeconds / 2;
  return Math.max(1000, lead * 1000);
}

/** A return path inside this app. Anything else (other origin, protocol-relative) becomes "/". */
export function safeReturnTo(path: string | undefined): string {
  if (!path || !path.startsWith("/") || path.startsWith("//") || path.includes("\\")) return "/";
  return path;
}

function decodeClaims(jwt: string): Record<string, unknown> {
  const parts = jwt.split(".");
  if (parts.length !== 3) throw new OidcError("invalid_id_token", "The identity token is malformed.");
  try {
    const claims: unknown = JSON.parse(new TextDecoder().decode(base64UrlDecode(parts[1])));
    if (claims && typeof claims === "object" && !Array.isArray(claims)) return claims as Record<string, unknown>;
  } catch {
    /* fall through */
  }
  throw new OidcError("invalid_id_token", "The identity token is malformed.");
}

function trimSlash(url: string): string {
  return url.replace(/\/+$/, "");
}

function isSecureEndpoint(url: string): boolean {
  try {
    const u = new URL(url);
    return u.protocol === "https:" || u.hostname === "localhost" || u.hostname === "127.0.0.1";
  } catch {
    return false;
  }
}

type Listener = (bearer: string | null) => void;

export class OidcClient {
  private readonly deps: OidcDeps;
  private discovery: Discovery | null = null;
  private authority: string;
  private clientId: string;
  private tokens: Tokens | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private refreshing: Promise<void> | null = null;
  private readonly listeners = new Set<Listener>();

  constructor(
    readonly config: OidcConfig,
    deps: Partial<OidcDeps> = {},
  ) {
    this.deps = { ...defaultDeps(), ...deps };
    this.authority = config.authority;
    this.clientId = config.clientId;
  }

  /** Called with the bearer token after sign-in and each refresh, and with null when the session ends. */
  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  bearer(): string | null {
    if (!this.tokens) return null;
    return (this.config.bearer === "id_token" ? this.tokens.idToken : this.tokens.accessToken) ?? null;
  }

  /** Stores a fresh transaction and sends the browser to the authorization endpoint. */
  async startLogin(returnTo = "/", target?: LoginTarget): Promise<void> {
    if (target) this.useProvider(target.authority, target.clientId);
    const discovery = await this.discover();
    const verifier = createCodeVerifier();
    const tx: Transaction = {
      state: randomString(16),
      nonce: randomString(16),
      verifier,
      returnTo: safeReturnTo(returnTo),
      createdAt: this.deps.now(),
      ...(target ? { authority: target.authority, clientId: target.clientId } : {}),
    };
    this.deps.storage.setItem(TX_KEY, JSON.stringify(tx));
    const url = new URL(discovery.authorization_endpoint);
    url.search = new URLSearchParams({
      response_type: "code",
      client_id: this.clientId,
      redirect_uri: this.config.redirectUri,
      scope: this.config.scope,
      state: tx.state,
      nonce: tx.nonce,
      code_challenge: await createCodeChallenge(verifier),
      code_challenge_method: "S256",
    }).toString();
    this.deps.navigate(url.toString());
  }

  /**
   * Finishes the flow from the callback query string: checks state, exchanges the code with the PKCE verifier,
   * validates the identity token (issuer, audience, expiry, nonce) and keeps the tokens in memory.
   * The stored transaction is single use. It is removed before anything else happens.
   */
  async completeLogin(search: string): Promise<{ returnTo: string }> {
    const params = new URLSearchParams(search);
    const tx = this.takeTransaction();
    if (tx.authority && tx.clientId) this.useProvider(tx.authority, tx.clientId);
    if (params.get("state") !== tx.state) throw new OidcError("state_mismatch", "The sign-in response did not match this browser session.");
    const providerError = params.get("error");
    if (providerError) {
      throw new OidcError("provider_error", `The identity provider refused the sign-in (${providerError.slice(0, 64)}).`);
    }
    const code = params.get("code");
    if (!code) throw new OidcError("missing_code", "The sign-in response had no authorization code.");
    const body = new URLSearchParams({
      grant_type: "authorization_code",
      code,
      redirect_uri: this.config.redirectUri,
      client_id: this.clientId,
      code_verifier: tx.verifier,
    });
    const response = await this.tokenRequest(body, "token_exchange_failed");
    if (typeof response.id_token !== "string") {
      throw new OidcError("invalid_token_response", "The identity provider returned no identity token.");
    }
    const claims = this.checkIdToken(response.id_token);
    if (claims.nonce !== tx.nonce) throw new OidcError("nonce_mismatch", "The identity token did not match this sign-in.");
    this.setTokens(response);
    return { returnTo: tx.returnTo };
  }

  /** Exchanges the refresh token for new tokens. Safe to call while a refresh is running. */
  refresh(): Promise<void> {
    if (!this.refreshing) {
      this.refreshing = this.doRefresh().finally(() => {
        this.refreshing = null;
      });
    }
    return this.refreshing;
  }

  /** Drops the tokens and timers without leaving the app. */
  discardSession(): void {
    this.clear();
  }

  /** Drops the tokens. When the provider has an end-session endpoint the browser is sent there. */
  async signOut(): Promise<void> {
    const idToken = this.tokens?.idToken;
    this.clear();
    try {
      const discovery = await this.discover();
      if (discovery.end_session_endpoint && isSecureEndpoint(discovery.end_session_endpoint)) {
        const url = new URL(discovery.end_session_endpoint);
        url.searchParams.set("client_id", this.clientId);
        url.searchParams.set("post_logout_redirect_uri", this.config.postLogoutRedirectUri);
        if (idToken) url.searchParams.set("id_token_hint", idToken);
        this.deps.navigate(url.toString());
      }
    } catch {
      /* Local sign-out already happened. */
    }
  }

  private async doRefresh(): Promise<void> {
    const refreshToken = this.tokens?.refreshToken;
    if (!refreshToken) {
      this.clear();
      throw new OidcError("refresh_failed", "The session cannot be refreshed.");
    }
    try {
      const response = await this.tokenRequest(
        new URLSearchParams({ grant_type: "refresh_token", refresh_token: refreshToken, client_id: this.clientId }),
        "refresh_failed",
      );
      if (typeof response.id_token === "string") this.checkIdToken(response.id_token);
      this.setTokens(response, this.tokens ?? undefined);
    } catch (e) {
      this.clear();
      throw e instanceof OidcError ? e : new OidcError("refresh_failed", "The session could not be refreshed.");
    }
  }

  /** Points the client at another provider. Discovery is repeated for it. */
  private useProvider(authority: string, clientId: string): void {
    if (authority !== this.authority) this.discovery = null;
    this.authority = authority;
    this.clientId = clientId;
  }

  private takeTransaction(): Transaction {
    const raw = this.deps.storage.getItem(TX_KEY);
    this.deps.storage.removeItem(TX_KEY);
    if (!raw) throw new OidcError("no_transaction", "No sign-in is in progress. Start again from the sign-in page.");
    let tx: Transaction;
    try {
      tx = JSON.parse(raw) as Transaction;
    } catch {
      throw new OidcError("no_transaction", "No sign-in is in progress. Start again from the sign-in page.");
    }
    if (!tx.state || !tx.nonce || !tx.verifier) throw new OidcError("no_transaction", "No sign-in is in progress. Start again from the sign-in page.");
    if (this.deps.now() - tx.createdAt > TX_MAX_AGE_MS) throw new OidcError("transaction_expired", "The sign-in took too long. Start again.");
    return tx;
  }

  private async discover(): Promise<Discovery> {
    if (this.discovery) return this.discovery;
    const authority = trimSlash(this.authority);
    let doc: Partial<Discovery>;
    try {
      const response = await this.deps.fetch(`${authority}/.well-known/openid-configuration`, {
        headers: { Accept: "application/json" },
      });
      if (!response.ok) throw new Error(String(response.status));
      doc = (await response.json()) as Partial<Discovery>;
    } catch {
      throw new OidcError("discovery_failed", "Could not reach the identity provider.");
    }
    const valid =
      typeof doc.issuer === "string" &&
      trimSlash(doc.issuer) === authority &&
      typeof doc.authorization_endpoint === "string" &&
      typeof doc.token_endpoint === "string" &&
      isSecureEndpoint(doc.authorization_endpoint) &&
      isSecureEndpoint(doc.token_endpoint);
    if (!valid) throw new OidcError("discovery_failed", "The identity provider settings are not valid.");
    this.discovery = doc as Discovery;
    return this.discovery;
  }

  private async tokenRequest(body: URLSearchParams, failure: OidcErrorCode): Promise<Record<string, unknown>> {
    const discovery = await this.discover();
    let json: Record<string, unknown>;
    try {
      const response = await this.deps.fetch(discovery.token_endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
        body: body.toString(),
      });
      if (!response.ok) {
        throw new OidcError(failure, `The identity provider rejected the request (HTTP ${response.status}).`);
      }
      json = (await response.json()) as Record<string, unknown>;
    } catch (e) {
      throw e instanceof OidcError ? e : new OidcError(failure, "Could not reach the identity provider.");
    }
    if (typeof json.access_token !== "string" || String(json.token_type ?? "").toLowerCase() !== "bearer") {
      throw new OidcError("invalid_token_response", "The identity provider returned an unusable token response.");
    }
    return json;
  }

  private checkIdToken(idToken: string): Record<string, unknown> {
    const claims = decodeClaims(idToken);
    const aud = Array.isArray(claims.aud) ? claims.aud : [claims.aud];
    const nowSeconds = this.deps.now() / 1000;
    const issuerOk = typeof claims.iss === "string" && trimSlash(claims.iss) === trimSlash(this.authority);
    const audOk = aud.includes(this.clientId) && (aud.length === 1 || claims.azp === this.clientId);
    const expOk = typeof claims.exp === "number" && claims.exp + CLOCK_SKEW_SECONDS > nowSeconds;
    if (!issuerOk || !audOk || !expOk) throw new OidcError("invalid_id_token", "The identity token was not issued for this application.");
    return claims;
  }

  private setTokens(response: Record<string, unknown>, previous?: Tokens): void {
    const expiresIn = typeof response.expires_in === "number" && response.expires_in > 0 ? response.expires_in : 300;
    this.tokens = {
      accessToken: response.access_token as string,
      idToken: typeof response.id_token === "string" ? response.id_token : previous?.idToken,
      refreshToken: typeof response.refresh_token === "string" ? response.refresh_token : previous?.refreshToken,
      expiresAt: this.deps.now() + expiresIn * 1000,
    };
    this.schedule(expiresIn);
    this.emit(this.bearer());
  }

  /** Refresh ahead of expiry. Without a refresh token the session ends at expiry. */
  private schedule(expiresIn: number): void {
    if (this.timer) clearTimeout(this.timer);
    if (this.tokens?.refreshToken) {
      this.timer = setTimeout(() => void this.refresh().catch(() => undefined), refreshDelayMs(expiresIn));
    } else {
      this.timer = setTimeout(() => this.clear(), expiresIn * 1000);
    }
  }

  private clear(): void {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    this.tokens = null;
    this.emit(null);
  }

  private emit(bearer: string | null): void {
    for (const l of this.listeners) l(bearer);
  }
}
