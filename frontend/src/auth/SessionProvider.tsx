import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { ApiError, useClient } from "../api/client";
import type { Me, Permission, Role } from "../api/types";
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
    client.setToken(null);
    setMe(null);
    setStatus("signedOut");
    if (signedInWithSso.current && oidc) {
      signedInWithSso.current = false;
      void oidc.signOut();
    }
  }, [client, oidc]);

  const value = useMemo<SessionValue>(() => {
    const can = (p: Permission) => Boolean(me?.permissions.includes(p));
    return {
      me,
      status,
      signIn,
      signOut,
      ssoAvailable: oidc !== null,
      signInWithSso,
      completeSso,
      switchTenant,
      can,
      hasRole: (min) => (me ? roleAtLeast(me.role, min) : false),
      writable: me !== null && me.tenant_status === "active" && can("write"),
    };
  }, [me, status, signIn, signOut, oidc, signInWithSso, completeSso, switchTenant]);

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
