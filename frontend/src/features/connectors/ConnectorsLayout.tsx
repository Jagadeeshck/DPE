import { NavLink, Outlet } from "react-router-dom";
import { useSession } from "../../auth/SessionProvider";
export default function ConnectorsLayout() {
  const { hasRole } = useSession();
  const links = [
    { to: "/connectors", label: "Catalog", end: true },
    { to: "/connectors/request", label: "Request access" },
    { to: "/connectors/requests", label: "Requests" },
    { to: "/connectors/grants", label: "Grants" },
    { to: "/connectors/reviews", label: "Review tasks" },
    ...(hasRole("admin") ? [{ to: "/connectors/plugins", label: "Plugins" }] : []),
  ];
  return (
    <>
      <h1>External platforms</h1>
      <nav aria-label="Connector views" className="dpe-subnav">
        {links.map((l) => (
          <NavLink key={l.to} to={l.to} end={l.end}>
            {l.label}
          </NavLink>
        ))}
      </nav>
      <Outlet />
    </>
  );
}
