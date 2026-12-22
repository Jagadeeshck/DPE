import type { Role } from "../api/types";
import { StatusBanner } from "../design";
import { useSession } from "./SessionProvider";
export interface WriteGate {
  allowed: boolean;
  /** Why writes are disabled, or null when allowed. */
  reason: string | null;
}
/** Write controls need an active tenant and at least role `min`. The server still enforces both. */
export function useWriteGate(min: Role = "builder"): WriteGate {
  const { me, hasRole } = useSession();
  if (!me) return { allowed: false, reason: "Sign in to make changes." };
  if (me.tenant_status === "suspended") return { allowed: false, reason: "Your tenant is suspended. This page is read-only." };
  if (!hasRole(min)) return { allowed: false, reason: `Changes here need the ${min} role.` };
  return { allowed: true, reason: null };
}
/** Explains disabled write controls. Renders nothing when writes are allowed. */
export function WriteNotice({ gate }: { gate: WriteGate }) {
  return gate.reason ? <StatusBanner tone="warning">{gate.reason}</StatusBanner> : null;
}
