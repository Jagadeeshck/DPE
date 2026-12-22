import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useClient } from "../../api/client";
import type { ComponentType, DeploymentRun, Incident } from "../../api/types";
import { Badge, DataState, HealthBadge, Table, Tabs } from "../../design";
import type { DataStatus } from "../../design";
import { EvidenceText } from "./Evidence";
import { GatewayView, useGatewayData } from "./gateway";
import { Sparkline } from "./Sparkline";
import { useTimeRange } from "./TimeRangeProvider";
const DEFAULT_METRIC: Record<ComponentType, string> = {
  streaming: "consumer_lag",
  rdbms: "replica_lag_seconds",
  search: "cluster_status",
  object_storage: "request_errors",
  compute: "cpu_utilization",
  observability: "ingest_rate",
};
function MetricsTab({ id, type }: { id: string; type: ComponentType }) {
  const client = useClient();
  const { getRange } = useTimeRange();
  const metric = DEFAULT_METRIC[type] ?? "health_score";
  const state = useGatewayData(useCallback(() => client.getMetrics(id, metric, getRange()), [client, id, metric, getRange]));
  return <GatewayView state={state}>{(series) => <Sparkline series={series} />}</GatewayView>;
}
function LogsTab({ id }: { id: string }) {
  const client = useClient();
  const { getRange } = useTimeRange();
  const state = useGatewayData(useCallback(() => client.getLogs(id, getRange()), [client, id, getRange]));
  return (
    <GatewayView state={state} isEmpty={(d) => d.length === 0}>
      {(logs) => (
        <Table
          caption="Logs"
          columns={[
            { key: "ts", header: "Time", render: (l) => l.ts },
            { key: "level", header: "Level", render: (l) => l.level },
            // Log content is text from the tenant's systems. React renders it as text, never as HTML.
            { key: "msg", header: "Message", render: (l) => l.message },
          ]}
          rows={logs}
          rowKey={(l) => `${l.ts}-${l.message}`}
        />
      )}
    </GatewayView>
  );
}
function TracesTab({ id }: { id: string }) {
  const client = useClient();
  const { getRange } = useTimeRange();
  const state = useGatewayData(useCallback(() => client.getTraces(id, getRange()), [client, id, getRange]));
  return (
    <GatewayView state={state} isEmpty={(d) => d.length === 0}>
      {(traces) => (
        <Table
          caption="Traces"
          columns={[
            { key: "id", header: "Trace", render: (t) => t.trace_id },
            { key: "name", header: "Name", render: (t) => t.name },
            { key: "dur", header: "Duration (ms)", render: (t) => t.duration_ms },
            { key: "status", header: "Status", render: (t) => t.status },
          ]}
          rows={traces}
          rowKey={(t) => t.trace_id}
        />
      )}
    </GatewayView>
  );
}
function IncidentsTab({ id }: { id: string }) {
  const client = useClient();
  const [items, setItems] = useState<Incident[]>([]);
  const [status, setStatus] = useState<DataStatus>("loading");
  useEffect(() => {
    client
      .listIncidents()
      .then((all) => {
        const mine = all.filter((i) => i.resource_id === id);
        setItems(mine);
        setStatus(mine.length ? "ready" : "empty");
      })
      .catch(() => setStatus("error"));
  }, [client, id]);
  return (
    <DataState status={status} message={status === "empty" ? "No incidents for this resource." : undefined}>
      <ul>
        {items.map((i) => (
          <li key={i.id}>
            <Link to={`/incidents/${i.id}`}>{i.title}</Link> ({i.severity}, {i.state})
          </li>
        ))}
      </ul>
    </DataState>
  );
}
function RunsTab() {
  const client = useClient();
  const [items, setItems] = useState<DeploymentRun[]>([]);
  const [status, setStatus] = useState<DataStatus>("loading");
  useEffect(() => {
    client
      .listDeployments()
      .then((all) => {
        setItems(all);
        setStatus(all.length ? "ready" : "empty");
      })
      .catch(() => setStatus("error"));
  }, [client]);
  return (
    <DataState status={status} message={status === "empty" ? "No deployment runs." : undefined}>
      <ul>
        {items.map((r) => (
          <li key={r.id}>
            <Link to={`/runs/${r.id}`}>Run {r.id}</Link> ({r.action}, {r.status})
          </li>
        ))}
      </ul>
    </DataState>
  );
}
export default function ResourcePage() {
  const { id = "" } = useParams();
  const client = useClient();
  const state = useGatewayData(useCallback(() => client.listObservedResources(), [client]));
  const resource = state.data?.find((r) => r.id === id);
  return (
    <>
      <h2>{resource ? resource.name : `Resource ${id}`}</h2>
      <p>
        <Link to="/monitor">Back to inventory</Link>
      </p>
      {state.status === "loading" ? <DataState status="loading" /> : null}
      {state.status === "degraded" || state.status === "unsupported_version" ? (
        <GatewayView state={state}>{() => null}</GatewayView>
      ) : (
        <>
          <p>
            {resource ? <Badge>{resource.type}</Badge> : null} <HealthBadge health={resource?.health} />
          </p>
          <p className="dpe-field__hint">
            Evidence: <EvidenceText health={resource?.health} />
          </p>
          <Tabs
            label="Resource details"
            tabs={[
              { id: "metrics", label: "Metrics", content: <MetricsTab id={id} type={resource?.type ?? "compute"} /> },
              { id: "logs", label: "Logs", content: <LogsTab id={id} /> },
              { id: "traces", label: "Traces", content: <TracesTab id={id} /> },
              { id: "incidents", label: "Incidents", content: <IncidentsTab id={id} /> },
              { id: "runs", label: "Runs", content: <RunsTab /> },
            ]}
          />
        </>
      )}
    </>
  );
}
