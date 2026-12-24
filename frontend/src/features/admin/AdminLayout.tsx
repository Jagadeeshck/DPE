import { NavLink, Outlet } from "react-router";
const LINKS = [
  { to: "/admin", label: "Users and roles", end: true },
  { to: "/admin/realms", label: "Authentication realms" },
  { to: "/admin/role-mappings", label: "Role mappings" },
  { to: "/admin/local-users", label: "Local users" },
  { to: "/admin/connections", label: "Connections and accounts" },
  { to: "/admin/policies", label: "Policies" },
  { to: "/admin/usage", label: "Quotas and usage" },
  { to: "/admin/settings", label: "Notifications and observability" },
  { to: "/admin/audit", label: "Audit log" },
];
export default function AdminLayout() {
  return (
    <>
      <h1>Administration</h1>
      <nav aria-label="Admin views" className="dpe-subnav">
        {LINKS.map((l) => (
          <NavLink key={l.to} to={l.to} end={l.end}>
            {l.label}
          </NavLink>
        ))}
      </nav>
      <Outlet />
    </>
  );
}
