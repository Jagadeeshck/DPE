import { NavLink, Outlet } from "react-router-dom";
const LINKS = [
  { to: "/governance", label: "Profiles and promotion", end: true },
  { to: "/governance/change-requests", label: "Change requests" },
  { to: "/governance/freezes", label: "Freezes" },
  { to: "/governance/drift", label: "Drift" },
];
export default function GovernanceLayout() {
  return (
    <>
      <h1>Governance</h1>
      <nav aria-label="Governance views" className="dpe-subnav">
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
