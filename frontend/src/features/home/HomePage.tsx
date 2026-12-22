import { useCallback, useMemo } from "react";
import { Link } from "react-router-dom";
import { useClient } from "../../api/client";
import type { HealthState, ObservedResource } from "../../api/types";
import { useRefreshInterval } from "../../auth/useRefreshInterval";
import { useSession } from "../../auth/SessionProvider";
import { NAV_ITEMS } from "../../shell/nav";
import { Badge, Card, DataState, HealthBadge, Table } from "../../design";
import { TopologyDiagram } from "../topology/TopologyDiagram";
import type { TopologyNode } from "../topology/edges";
import { useCardData } from "./useCardData";
const HEALTH_ORDER: HealthState[] = ["healthy", "degraded", "unhealthy", "unknown"];
const classifyList = (v: unknown[]) => (v.length > 0 ? "ready" : "empty");
export default function HomePage() {
  const client = useClient();
  const { me, hasRole } = useSession();
  const interval = useRefreshInterval();
  const canApprove = hasRole("approver");
  const envs = useCardData(useCallback(() => client.listEnvironments(), [client]), classifyList, interval);
  const runs = useCardData(useCallback(() => client.listDeployments(), [client]), classifyList, interval);
  const incidents = useCardData(useCallback(() => client.listIncidents("open"), [client]), classifyList, interval);
  const observed = useCardData(
    useCallback(() => client.listObservedResources(), [client]),
    (r) => (r.observability_status !== "ok" ? "no-data" : (r.data ?? []).length > 0 ? "ready" : "empty"),
    interval,
  );
  const monitorLink = NAV_ITEMS.find((i) => i.to === "/monitor" && hasRole(i.min));
  const resources: ObservedResource[] = observed.data?.data ?? [];
  const counts = useMemo(() => {
    const c: Record<HealthState, number> = { healthy: 0, degraded: 0, unhealthy: 0, unknown: 0 };
    // A resource without an observation counts as unknown, never healthy.
    for (const r of resources) c[r.health?.state ?? "unknown"] += 1;
    return c;
  }, [resources]);
  const pending = (runs.data ?? []).filter((r) => r.status === "planned" || r.status === "policy_checked");
  const pendingStatus = runs.status === "ready" && pending.length === 0 ? "empty" : runs.status;
  const nodes: TopologyNode[] = resources.map((r) => ({
    id: r.id,
    type: r.type,
    resourceId: r.id,
    provider: envs.data?.find((e) => e.id === r.environment_id)?.provider_id ?? "unspecified",
  }));
  const health = Object.fromEntries(resources.map((r) => [r.id, r.health]));
  return (
    <>
      <h1>Command center</h1>
      <p>
        Signed in to tenant <strong>{me?.tenant_id}</strong> as {me?.role}.
      </p>
      <div className="dpe-grid">
        <Card title="Quick actions">
          <div className="dpe-actions">
            {hasRole("builder") ? <Link to="/build" className="dpe-button dpe-button--primary">New platform</Link> : null}
            {monitorLink ? (
              <Link to={monitorLink.to} className="dpe-button dpe-button--secondary">
                Open monitor
              </Link>
            ) : null}
          </div>
        </Card>
        <Card title="Environments and runs">
          <DataState status={envs.status} message={envs.status === "empty" ? "No environments yet." : undefined}>
            <ul>
              {(envs.data ?? []).map((e) => (
                <li key={e.id}>
                  {e.name} <Badge>{e.provider_id}</Badge>
                </li>
              ))}
            </ul>
          </DataState>
          <DataState status={runs.status} message={runs.status === "empty" ? "No runs yet." : undefined}>
            <ul aria-label="Recent runs">
              {(runs.data ?? []).map((r) => (
                <li key={r.id}>
                  <Link to={`/runs/${r.id}`}>{r.id}</Link>: {r.action}, {r.status}
                </li>
              ))}
            </ul>
          </DataState>
        </Card>
        <Card title="Open incidents">
          <DataState status={incidents.status} message={incidents.status === "empty" ? "No open incidents." : undefined}>
            <ul>
              {(incidents.data ?? []).map((i) => (
                <li key={i.id}>
                  {i.title} <Badge>{i.severity}</Badge>
                </li>
              ))}
            </ul>
          </DataState>
        </Card>
        {canApprove ? (
          <Card title="Pending approvals">
            <DataState status={pendingStatus} message={pendingStatus === "empty" ? "Nothing waiting for approval." : undefined}>
              <p>
                <Link to="/approvals">{pending.length} run(s) waiting for approval</Link>
              </p>
            </DataState>
          </Card>
        ) : null}
        <Card title="Health summary">
          <DataState
            status={observed.status}
            message={
              observed.status === "no-data" ? "no data" : observed.status === "empty" ? "No observed resources." : undefined
            }
          >
            <ul className="dpe-health-summary" aria-label="Resources by health">
              {HEALTH_ORDER.map((s) => (
                <li key={s}>
                  <span className={`dpe-health dpe-health--${s}`}>
                    <span className="dpe-badge">{s}</span>
                  </span>{" "}
                  {counts[s]}
                </li>
              ))}
            </ul>
            <Table
              caption="Health of observed resources"
              rows={resources}
              rowKey={(r) => r.id}
              columns={[
                { key: "name", header: "Resource", render: (r) => r.name },
                { key: "type", header: "Type", render: (r) => r.type },
                { key: "health", header: "Health", render: (r) => <HealthBadge health={r.health} /> },
              ]}
            />
          </DataState>
        </Card>
        <Card title="Topology" className="dpe-card--wide">
          <DataState status={observed.status} message={observed.status === "no-data" ? "no data" : undefined}>
            <TopologyDiagram nodes={nodes} health={health} />
          </DataState>
        </Card>
      </div>
    </>
  );
}
