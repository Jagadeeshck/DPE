import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { ApiError, useClient } from "../api/client";
import type { LoginRequest, LoginResult, Me, Permission, Role, TokenBody } from "../api/types";
import type { OidcClient } from "./oidc/oidcClient";

export type SessionStatus = "loading" | "signedOut" | "ready" | "error";

const ROLE_RANK: Record<Role, number> = { viewer: 0, builder: 1, approver: 2, admin: 3 };

export function roleAtLeast(role: Role, min: Role): boolean {
  return ROLE_RANK[role] >= ROLE_RANK[min];
}

interface SessionValue {
  me: Me | null;
  status: SessionStatus;
  /** Sign in with an API token (held in memory) or a mock demo token such as "demo:viewer". */
  signIn: (token: string) => Promise<void>;
  /**
   * Signs in with a local account. On `complete` the access token is held in memory and refreshed before it expires.
   * Other steps (password change, MFA) come back to the caller. Failures throw ApiError.
   */
  signInWithPassword: (input: LoginRequest) => Promise<LoginResult>;
  /** Starts the session from a completed login body (after MFA). The page decides when, so it can show recovery codes first. */
  startSession: (body: TokenBody) => Promise<void>;
  /** Exchanges the refresh token for a new access token now. Ends the session when it fails. */
  refresh: () => Promise<boolean>;
  /** Ends the session. With SSO it also drops the in-memory tokens and visits the provider's end-session page. */
  signOut: () => void;
  /** True when an OIDC provider is configured. */
  ssoAvailable: boolean;
  /** Redirects to the identity provider (authorization-code flow with PKCE). `returnTo` is an in-app path. */
  signInWithSso: (returnTo?: string) => Promise<void>;
  /** Handles the redirect back from the provider. Resolves to the in-app path to open next. */
  completeSso: (search: string) => Promise<string>;
  /**
   * Signs in again at the identity provider of one of the caller's memberships. The tenant is not sent to the API:
   * the new credential decides it. Throws when the membership is unknown or has no issuer and client id.
   */
  switchTenant: (tenantId: string) => Promise<void>;
  can: (permission: Permission) => boolean;
  hasRole: (min: Role) => boolean;
  /** False for a suspended tenant (read-only) or when the user lacks write permission. */
  writable: boolean;
}

const SessionContext = createContext<SessionValue | null>(null);

export function SessionProvider({ children, oidc = null }: { children: ReactNode; oidc?: OidcClient | null }) {
  const client = useClient();
  const signedInWithSso = useRef(false);
  // Refresh token and timer of a password session. Memory only: never written to storage.
  const refreshToken = useRef<string | null>(null);
  const refreshTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const refreshRef = useRef<() => Promise<boolean>>(async () => false);
  const [me, setMe] = useState<Me | null>(null);
  const [status, setStatus] = useState<SessionStatus>("loading");

  const load = useCallback(async (): Promise<boolean> => {
    setStatus("loading");
    try {
      setMe(await client.getMe());
      setStatus("ready");
      return true;
    } catch (e) {
      setMe(null);
      setStatus(e instanceof ApiError && e.status === 401 ? "signedOut" : "error");
      return false;
    }
  }, [client]);

  useEffect(() => {
    void load();
  }, [load]);

  const signIn = useCallback(
    async (token: string) => {
      client.setToken(token);
      await load();
    },
    [client, load],
  );

  useEffect(() => {
    if (!oidc) return undefined;
    // Refreshed tokens replace the bearer in memory. A null means the session ended (expiry or a failed refresh).
    return oidc.subscribe((bearer) => {
      client.setToken(bearer);
      if (bearer === null && signedInWithSso.current) {
        signedInWithSso.current = false;
        setMe(null);
        setStatus("signedOut");
      }
    });
  }, [oidc, client]);
  const clearPasswordSession = useCallback(() => {
    if (refreshTimer.current) clearTimeout(refreshTimer.current);
    refreshTimer.current = null;
    refreshToken.current = null;
  }, []);
  useEffect(() => clearPasswordSession, [clearPasswordSession]);
  const applyTokens = useCallback(
    (body: TokenBody) => {
      client.setToken(body.access_token);
      refreshToken.current = body.refresh_token;
      if (refreshTimer.current) clearTimeout(refreshTimer.current);
      // Refresh at 80% of the access token lifetime, never sooner than 5 seconds.
      const delay = Math.max(5, Math.floor(body.expires_in * 0.8)) * 1000;
      refreshTimer.current = setTimeout(() => void refreshRef.current(), delay);
    },
    [client],
  );
  const refresh = useCallback(async (): Promise<boolean> => {
    const current = refreshToken.current;
    if (!current) return false;
    try {
      applyTokens(await client.authRefresh(current));
      return true;
    } catch {
      clearPasswordSession();
      client.setToken(null);
      setMe(null);
      setStatus("signedOut");
      return false;
    }
  }, [client, applyTokens, clearPasswordSession]);
  refreshRef.current = refresh;
  const signInWithPassword = useCallback(
    async (input: LoginRequest): Promise<LoginResult> => {
      const result = await client.authLogin(input);
      if (result.step === "complete") {
        applyTokens(result);
        await load();
      }
      return result;
    },
    [client, applyTokens, load],
  );
  const startSession = useCallback(
    async (body: TokenBody) => {
      applyTokens(body);
      await load();
    },
    [applyTokens, load],
  );
  const signInWithSso = useCallback(
    async (returnTo?: string) => {
      if (!oidc) throw new Error("SSO is not configured");
      await oidc.startLogin(returnTo);
    },
    [oidc],
  );
  const completeSso = useCallback(
    async (search: string) => {
      if (!oidc) throw new Error("SSO is not configured");
      const { returnTo } = await oidc.completeLogin(search);
      signedInWithSso.current = true;
      client.setToken(oidc.bearer());
      if (!(await load())) {
        signedInWithSso.current = false;
        oidc.discardSession();
        throw new Error("DPE did not accept this sign-in. Ask a tenant admin whether your account has access.");
      }
      return returnTo;
    },
    [oidc, client, load],
  );
  const switchTenant = useCallback(
    async (tenantId: string) => {
      if (!oidc) throw new Error("SSO is not configured");
      const target = me?.memberships?.find((m) => m.tenant_id === tenantId);
      if (!target?.oidc_issuer || !target.oidc_client_id) throw new Error("This tenant has no sign-in provider.");
      await oidc.startLogin("/", { authority: target.oidc_issuer, clientId: target.oidc_client_id });
    },
    [oidc, me],
  );
  const signOut = useCallback(() => {
    const ending = refreshToken.current;
    clearPasswordSession();
    if (ending) void client.authLogout(ending).catch(() => undefined);
    client.setToken(null);
    setMe(null);
    setStatus("signedOut");
    if (signedInWithSso.current && oidc) {
      signedInWithSso.current = false;
      void oidc.signOut();
    }
  }, [client, oidc, clearPasswordSession]);

  const value = useMemo<SessionValue>(() => {
    const can = (p: Permission) => Boolean(me?.permissions.includes(p));
    return {
      me,
      status,
      signIn,
      signOut,
      signInWithPassword,
      startSession,
      refresh,
      ssoAvailable: oidc !== null,
      signInWithSso,
      completeSso,
      switchTenant,
      can,
      hasRole: (min) => (me ? roleAtLeast(me.role, min) : false),
      writable: me !== null && me.tenant_status === "active" && can("write"),
    };
  }, [me, status, signIn, signOut, signInWithPassword, startSession, refresh, oidc, signInWithSso, completeSso, switchTenant]);

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionValue {
  const ctx = useContext(SessionContext);
  if (!ctx) throw new Error("useSession must be used inside SessionProvider");
  return ctx;
}

/** True when the signed-in user may write and the tenant is not suspended. */
export function useWritable(): boolean {
  return useSession().writable;
}
