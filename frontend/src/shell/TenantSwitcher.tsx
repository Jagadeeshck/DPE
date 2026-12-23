import { useId } from "react";
import type { Role, TenantStatus } from "../api/types";
import { Badge } from "../design";

export interface TenantOption {
  tenant_id: string;
  role: Role;
  tenant_status: TenantStatus;
  /** False when the tenant has no sign-in provider, so it is listed but cannot be chosen. Default true. */
  selectable?: boolean;
}

function describe(t: TenantOption): string {
  return `${t.tenant_id} (${t.role}${t.tenant_status === "suspended" ? ", suspended" : ""})`;
}

/**
 * Shows the active tenant badge from GET /v1/me. When the caller belongs to several tenants and the host supplies
 * `onSelect`, it also offers a tenant list. A selection is a request to sign in again as that tenant. It is never
 * sent to the API to choose scope: the tenant always comes from the credential.
 */
export function TenantSwitcher({
  active,
  tenants = [],
  onSelect,
}: {
  active: TenantOption;
  tenants?: TenantOption[];
  onSelect?: (tenantId: string) => void;
}) {
  const id = useId();
  const options = tenants.some((t) => t.tenant_id === active.tenant_id) ? tenants : [active, ...tenants];
  const canSwitch = Boolean(onSelect) && options.length > 1;
  return (
    <span className="dpe-tenant">
      <Badge tone="info">
        Tenant {active.tenant_id} · {active.role}
        {active.tenant_status === "suspended" ? " · suspended" : ""}
      </Badge>
      {canSwitch ? (
        <>
          <label className="dpe-sr-only" htmlFor={id}>
            Switch tenant
          </label>
          <select id={id} value={active.tenant_id} onChange={(e) => onSelect?.(e.target.value)}>
            {options.map((t) => (
              <option key={t.tenant_id} value={t.tenant_id} disabled={t.selectable === false}>
                {describe(t)}
              </option>
            ))}
          </select>
        </>
      ) : null}
    </span>
  );
}
