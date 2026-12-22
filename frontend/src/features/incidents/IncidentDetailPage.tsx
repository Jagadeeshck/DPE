import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, useClient } from "../../api/client";
import type { AgentResult, Incident, RemediationAction } from "../../api/types";
import { useSession } from "../../auth/SessionProvider";
import { Badge, Button, Card, DataState, StatusBanner, Table } from "../../design";
import type { DataStatus } from "../../design";
import { diffRows } from "./diff";
interface EvidenceLink {
  resource_id: string;
  metric?: string;
  source?: string;
  observed_at?: string;
}
function evidenceOf(result: AgentResult): EvidenceLink[] {
  const raw = result.output.evidence;
  if (!Array.isArray(raw)) return [];
  return raw.filter((e): e is EvidenceLink => Boolean(e) && typeof (e as EvidenceLink).resource_id === "string");
}
function Analysis({ result }: { result: AgentResult }) {
  const summary = typeof result.output.summary === "string" ? result.output.summary : null;
  const evidence = evidenceOf(result);
  return (
    <>
      {result.fallback ? <Badge>Deterministic fallback analysis</Badge> : null}
      <p>{summary ?? "The analysis has no summary."}</p>
      <h3>Evidence</h3>
      {evidence.length === 0 ? (
        <p>no data</p>
      ) : (
        <ul>
          {evidence.map((e) => (
            <li key={`${e.resource_id}-${e.metric}`}>
              <Link to={`/monitor/resources/${e.resource_id}`}>{e.resource_id}</Link>
              {e.metric ? `: ${e.metric}` : ""}
              {e.source ? `, source ${e.source}` : ""}
              {e.observed_at ? `, observed ${e.observed_at}` : ""}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
function Remediation({ action, incident }: { action: RemediationAction; incident: Incident }) {
  const client = useClient();
  const { hasRole, writable } = useSession();
  const [crId, setCrId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const version = action.blueprint_diff.blueprint_version;
  const planRun = action.blueprint_diff.plan_run_id;
  const create = async () => {
    setError(null);
    if (typeof version !== "number" || typeof planRun !== "string") {
      setError("This proposal does not reference a planned run yet, so a change request cannot be created.");
      return;
    }
    try {
      const resources = await client.listObservedResources();
      const env = resources.data?.find((r) => r.id === incident.resource_id)?.environment_id;
      if (!env) {
        setError("The environment of the affected resource is unknown, so a change request cannot be created.");
        return;
      }
      const cr = await client.createChangeRequest({ environment_id: env, blueprint_version: version, plan_run_id: planRun });
      setCrId(cr.id);
    } catch (e) {
      setError(e instanceof ApiError ? `${e.code}: ${e.message}` : "Request failed.");
    }
  };
  return (
    <Card title={action.summary}>
      <p>
        <Badge>Risk: {action.risk}</Badge>
      </p>
      <p>Impact: {action.impact}</p>
      <Table
        caption={`Blueprint changes for ${action.id}`}
        columns={[
          { key: "path", header: "Setting", render: (r) => r.path },
          { key: "before", header: "Before", render: (r) => r.before },
          { key: "after", header: "After", render: (r) => r.after },
        ]}
        rows={diffRows(action.blueprint_diff)}
        rowKey={(r) => r.path}
      />
      {error ? <StatusBanner tone="error">{error}</StatusBanner> : null}
      {crId ? (
        <StatusBanner>
          Change request created. <Link to={`/governance/change-requests/${crId}`}>Open change request {crId}</Link>
        </StatusBanner>
      ) : hasRole("builder") ? (
        <Button variant="primary" disabled={!writable} onClick={create}>
          Create change request
        </Button>
      ) : null}
    </Card>
  );
}
function Timeline({ incident }: { incident: Incident }) {
  return (
    <ol aria-label="Status timeline">
      <li>Opened {incident.opened_at}</li>
      <li>Current state: {incident.state}</li>
      {incident.state === "cleared" ? <li>Cleared {incident.cleared_at ?? "(time not reported)"}</li> : null}
    </ol>
  );
}
export default function IncidentDetailPage() {
  const { id = "" } = useParams();
  const client = useClient();
  const [incident, setIncident] = useState<Incident | null>(null);
  const [status, setStatus] = useState<DataStatus>("loading");
  const [analysis, setAnalysis] = useState<AgentResult | null>(null);
  const [actions, setActions] = useState<RemediationAction[] | null>(null);
  useEffect(() => {
    let cancelled = false;
    client
      .listIncidents()
      .then((all) => {
        if (cancelled) return;
        const found = all.find((i) => i.id === id) ?? null;
        setIncident(found);
        setStatus(found ? "ready" : "empty");
      })
      .catch(() => !cancelled && setStatus("error"));
    client.analyzeIncident(id).then((r) => !cancelled && setAnalysis(r)).catch(() => undefined);
    client.proposeRemediations(id).then((r) => !cancelled && setActions(r)).catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [client, id]);
  return (
    <>
      <p>
        <Link to="/incidents">Back to incidents</Link>
      </p>
      <DataState status={status} message={status === "empty" ? "Incident not found." : undefined}>
        {incident ? (
          <>
            <h1>{incident.title}</h1>
            <p>
              <Badge>Severity: {incident.severity}</Badge> <Badge>State: {incident.state}</Badge>
            </p>
            <StatusBanner>
              Agents propose changes only. Every change goes through plan, approval and apply in the normal governance flow.
            </StatusBanner>
            <Card title="Status timeline">
              <Timeline incident={incident} />
            </Card>
            <Card title="Analysis">
              <DataState status={analysis ? "ready" : "loading"}>{analysis ? <Analysis result={analysis} /> : null}</DataState>
            </Card>
            <h2>Remediation proposals</h2>
            <DataState
              status={actions === null ? "loading" : actions.length ? "ready" : "empty"}
              message={actions && actions.length === 0 ? "No remediation proposals." : undefined}
            >
              {(actions ?? []).map((a) => (
                <Remediation key={a.id} action={a} incident={incident} />
              ))}
            </DataState>
          </>
        ) : null}
      </DataState>
    </>
  );
}
