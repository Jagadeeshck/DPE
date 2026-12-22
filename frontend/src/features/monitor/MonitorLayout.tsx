import { NavLink, Outlet } from "react-router-dom";
import { TimeRangeProvider, TimeRangeSelect } from "./TimeRangeProvider";
const LINKS = [
  { to: "/monitor", label: "Inventory", end: true },
  { to: "/monitor/streams", label: "Streams" },
  { to: "/monitor/pipelines", label: "Pipelines" },
  { to: "/monitor/quality", label: "Data quality" },
  { to: "/monitor/lineage", label: "Lineage" },
];
export default function MonitorLayout() {
  return (
    <TimeRangeProvider>
      <h1>Monitor</h1>
      <nav aria-label="Monitor views" className="dpe-subnav">
        {LINKS.map((l) => (
          <NavLink key={l.to} to={l.to} end={l.end}>
            {l.label}
          </NavLink>
        ))}
      </nav>
      <TimeRangeSelect />
      <Outlet />
    </TimeRangeProvider>
  );
}
