export type BearerToken = "access_token" | "id_token";

export interface OidcConfig {
  /** Issuer URL of the identity provider. Discovery runs against `<authority>/.well-known/openid-configuration`. */
  authority: string;
  /** Public client id. The browser flow has no client secret. */
  clientId: string;
  redirectUri: string;
  postLogoutRedirectUri: string;
  scope: string;
  /** Which token is sent to the API as the bearer credential. */
  bearer: BearerToken;
}

type Env = Record<string, string | undefined>;

/**
 * Reads the OIDC settings from Vite env variables. Returns null in mock mode or when the authority or the client id
 * is missing, so the sign-in page offers no SSO button.
 * VITE_DPE_OIDC_AUTHORITY, VITE_DPE_OIDC_CLIENT_ID, and optionally VITE_DPE_OIDC_REDIRECT_URI (default
 * `<origin>/auth/callback`), VITE_DPE_OIDC_SCOPE (default `openid profile email`) and VITE_DPE_OIDC_BEARER.
 */
export function readOidcConfig(env: Env = import.meta.env as Env, origin: string = window.location.origin): OidcConfig | null {
  if (env.VITE_DPE_USE_MOCK === "true") return null;
  const authority = env.VITE_DPE_OIDC_AUTHORITY?.trim();
  const clientId = env.VITE_DPE_OIDC_CLIENT_ID?.trim();
  if (!authority || !clientId) return null;
  return {
    authority,
    clientId,
    redirectUri: env.VITE_DPE_OIDC_REDIRECT_URI?.trim() || `${origin}/auth/callback`,
    postLogoutRedirectUri: `${origin}/signin`,
    scope: env.VITE_DPE_OIDC_SCOPE?.trim() || "openid profile email",
    bearer: env.VITE_DPE_OIDC_BEARER === "id_token" ? "id_token" : "access_token",
  };
}
