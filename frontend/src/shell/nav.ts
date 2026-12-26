import type { Role } from "../api/types";

export interface NavItem {
  to: string;
  label: string;
  /** Minimum role that sees the entry. The server still enforces access. */
  min: Role;
}

/** Only routes that exist. Later features append their entries here. */
export const NAV_ITEMS: NavItem[] = [
  { to: "/", label: "Home", min: "viewer" },
  { to: "/build", label: "Build", min: "builder" },
  { to: "/monitor", label: "Monitor", min: "viewer" },
  { to: "/delivery", label: "Delivery", min: "viewer" },
  { to: "/sre", label: "SRE", min: "viewer" },
  { to: "/incidents", label: "Incidents", min: "viewer" },
  { to: "/connectors", label: "Connectors", min: "viewer" },
  { to: "/approvals", label: "Approvals", min: "approver" },
  { to: "/governance", label: "Governance", min: "approver" },
  { to: "/admin", label: "Admin", min: "admin" },
  { to: "/profile", label: "Profile", min: "viewer" },
];
