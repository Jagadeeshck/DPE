import { useCallback } from "react";
import { useClient } from "../../api/client";
import type { DeliveryRun, DeploymentRun, Dora, SecurityFinding } from "../../api/types";
import { useRefreshInterval } from "../../auth/useRefreshInterval";
import { Card, DataState, Table } from "../../design";
import { useCardData } from "../home/useCardData";
import { rangeFor } from "../monitor/timeRange";
const list = (v: unknown[]) => (v.length ? ("ready" as const) : ("empty" as const));
const minutes = (s?: number) => (s === undefined ? "no data" : `${Math.round(s / 60)} min`);
function DoraCard({ dora }: { dora: Dora }) {
  return (
    <dl className="dpe-dl">
      <dt>Deployment frequency</dt>
      <dd>{dora.deployment_frequency_per_day ?? "no data"} per day</dd>
      <dt>Lead time (median)</dt>
      <dd>{minutes(dora.lead_time_seconds_median)}</dd>
      <dt>Change failure rate</dt>
      <dd>{dora.change_failure_rate === undefined ? "no data" : `${Math.round(dora.change_failure_rate * 100)}%`}</dd>
      <dt>Time to restore (median)</dt>
      <dd>{minutes(dora.time_to_restore_seconds_median)}</dd>
    </dl>
  );
}
const GATING = new Set(["critical", "high"]);
export default function DeliveryPage() {
  const client = useClient();
  const interval = useRefreshInterval();
  const deployments = useCardData<DeploymentRun[]>(useCallback(() => client.listDeployments(), [client]), list, interval);
  const pipelines = useCardData<DeliveryRun[]>(useCallback(() => client.listDeliveryRuns(), [client]), list, interval);
  const dora = useCardData<Dora>(
    useCallback(() => client.getDora(rangeFor("7d")), [client]),
    (d) => (d.status === "ok" ? "ready" : "no-data"),
    interval,
  );
  const findings = useCardData<SecurityFinding[]>(useCallback(() => client.listSecurityFindings(), [client]), list, interval);
  const gated = (findings.data ?? []).filter((f) => GATING.has(f.severity.toLowerCase()));
  return (
    <>
      <h1>Delivery</h1>
      <div className="dpe-grid">
        <Card title="Deployment state">
          <DataState status={deployments.status} message={deployments.status === "empty" ? "No deployment runs." : undefined}>
            <Table
              caption="Deployment runs"
              columns={[
                { key: "id", header: "Run", render: (r) => r.id },
                { key: "action", header: "Action", render: (r) => r.action },
                { key: "status", header: "Status", render: (r) => r.status },
                {
                  key: "err",
                  header: "Error",
                  render: (r) => (typeof r.outputs?.error === "string" ? r.outputs.error : "none"),
                },
              ]}
              rows={deployments.data ?? []}
              rowKey={(r) => r.id}
            />
          </DataState>
        </Card>
        <Card title="Pipeline runs">
          <DataState status={pipelines.status} message={pipelines.status === "empty" ? "No pipeline runs." : undefined}>
            <Table
              caption="Pipeline runs"
              columns={[
                { key: "p", header: "Pipeline", render: (r) => r.pipeline },
                { key: "s", header: "Status", render: (r) => r.status },
                // Error text comes from external CI systems: rendered as text only.
                { key: "e", header: "Error", render: (r) => r.error ?? "none" },
              ]}
              rows={pipelines.data ?? []}
              rowKey={(r) => r.id}
            />
          </DataState>
        </Card>
        <Card title="DORA metrics (last 7 days)">
          <DataState status={dora.status} message={dora.status === "no-data" ? "no data" : undefined}>
            {dora.data ? <DoraCard dora={dora.data} /> : null}
          </DataState>
        </Card>
        <Card title="Security findings and gates">
          <DataState status={findings.status} message={findings.status === "empty" ? "No findings." : undefined}>
            <p>{gated.length > 0 ? `Gate blocked: ${gated.length} high or critical finding(s).` : "Gate passed: no high or critical findings."}</p>
            <Table
              caption="Security findings"
              columns={[
                { key: "sev", header: "Severity", render: (f) => f.severity },
                { key: "title", header: "Finding", render: (f) => f.title },
                { key: "res", header: "Resource", render: (f) => f.resource_id ?? "unspecified" },
              ]}
              rows={findings.data ?? []}
              rowKey={(f) => f.id}
            />
          </DataState>
        </Card>
      </div>
    </>
  );
}
