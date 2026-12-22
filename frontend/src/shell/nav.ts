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
  { to: "/approvals", label: "Approvals", min: "approver" },
];
