import { NavLink, Outlet } from "react-router";
import { LicenseBanner } from "./LicenseBanner";
import { TimeRangeProvider, TimeRangeSelect } from "./TimeRangeProvider";
import { useObservabilityStatus } from "./useObservabilityStatus";
import type { DataObsView } from "./useObservabilityStatus";
const LINKS: Array<{ to: string; label: string; end?: boolean; needs?: DataObsView }> = [
  { to: "/monitor", label: "Inventory", end: true },
  { to: "/monitor/streams", label: "Streams" },
  { to: "/monitor/pipelines", label: "Pipelines", needs: "pipelines" },
  { to: "/monitor/quality", label: "Data quality", needs: "quality" },
  { to: "/monitor/lineage", label: "Lineage", needs: "lineage" },
];
export default function MonitorLayout() {
  const obs = useObservabilityStatus();
  return (
    <TimeRangeProvider>
      <h1>Monitor</h1>
      <nav aria-label="Monitor views" className="dpe-subnav">
        {LINKS.filter((l) => !l.needs || obs.has(l.needs)).map((l) => (
          <NavLink key={l.to} to={l.to} end={l.end}>
            {l.label}
          </NavLink>
        ))}
      </nav>
      <LicenseBanner status={obs.status} />
      <TimeRangeSelect />
      <Outlet />
    </TimeRangeProvider>
  );
}
