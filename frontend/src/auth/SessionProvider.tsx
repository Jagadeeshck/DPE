import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { ApiError, useClient } from "../api/client";
import type { Me, Permission, Role } from "../api/types";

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
  signOut: () => void;
  can: (permission: Permission) => boolean;
  hasRole: (min: Role) => boolean;
  /** False for a suspended tenant (read-only) or when the user lacks write permission. */
  writable: boolean;
}

const SessionContext = createContext<SessionValue | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const client = useClient();
  const [me, setMe] = useState<Me | null>(null);
  const [status, setStatus] = useState<SessionStatus>("loading");

  const load = useCallback(async () => {
    setStatus("loading");
    try {
      setMe(await client.getMe());
      setStatus("ready");
    } catch (e) {
      setMe(null);
      setStatus(e instanceof ApiError && e.status === 401 ? "signedOut" : "error");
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

  const signOut = useCallback(() => {
    client.setToken(null);
    setMe(null);
    setStatus("signedOut");
  }, [client]);

  const value = useMemo<SessionValue>(() => {
    const can = (p: Permission) => Boolean(me?.permissions.includes(p));
    return {
      me,
      status,
      signIn,
      signOut,
      can,
      hasRole: (min) => (me ? roleAtLeast(me.role, min) : false),
      writable: me !== null && me.tenant_status === "active" && can("write"),
    };
  }, [me, status, signIn, signOut]);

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
