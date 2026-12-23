import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useClient } from "../../api/client";
import { describeError } from "../../api/errors";
import type { AccessRequest, ConnectorInfo } from "../../api/types";
import { useWriteGate, WriteNotice } from "../../auth/useWriteGate";
import { Button, Card, DataState, Field, StatusBanner } from "../../design";
import type { DataStatus } from "../../design";
import { PlanPreview } from "./PlanPreview";
export const DURATIONS = [
  { value: "P1D", label: "1 day" },
  { value: "P7D", label: "7 days" },
  { value: "P30D", label: "30 days" },
  { value: "P90D", label: "90 days" },
  { value: "P180D", label: "180 days" },
];
export default function RequestWizardPage() {
  const client = useClient();
  const gate = useWriteGate("builder");
  const [params] = useSearchParams();
  const [status, setStatus] = useState<DataStatus>("loading");
  const [connectors, setConnectors] = useState<ConnectorInfo[]>([]);
  const [platform, setPlatform] = useState(params.get("platform") ?? "");
  const [mode, setMode] = useState<"read" | "write">("read");
  const [scope, setScope] = useState<Record<string, string>>({});
  const [justification, setJustification] = useState("");
  const [duration, setDuration] = useState("P30D");
  const [showErr, setShowErr] = useState(false);
  const [created, setCreated] = useState<AccessRequest | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    client
      .listConnectors()
      .then((c) => {
        setConnectors(c);
        setPlatform((p) => p || c[0]?.platform_id || "");
        setStatus(c.length ? "ready" : "empty");
      })
      .catch(() => setStatus("error"));
  }, [client]);
  const connector = connectors.find((c) => c.platform_id === platform);
  const scopeTypes = connector?.capabilities.scope_types ?? [];
  const modes = connector?.capabilities.access_modes ?? ["read"];
  const firstScope = scopeTypes[0];
  const scopeError = firstScope && !scope[firstScope]?.trim() ? `Enter the ${firstScope}.` : undefined;
  const justError = justification.trim() ? undefined : "Explain why you need this access.";
  const submit = async () => {
    setShowErr(true);
    setError(null);
    if (!connector || scopeError || justError) return;
    const cleaned: Record<string, string> = {};
    for (const t of scopeTypes) if (scope[t]?.trim()) cleaned[t] = scope[t].trim();
    try {
      setCreated(await client.createAccessRequest({ platform_id: platform, access_mode: mode, scope: cleaned, justification: justification.trim(), duration }));
    } catch (e) {
      setError(describeError(e));
    }
  };
  if (created) {
    return (
      <Card title={`Request ${created.id} created`}>
        <StatusBanner tone="info">
          {`Nothing has been granted yet. The request is ${created.state.replace(/_/g, " ")} and waits for approval.`}
        </StatusBanner>
        <PlanPreview statements={created.plan_preview ?? undefined} />
        <p>
          <Link to={`/connectors/requests/${created.id}`}>Confirm and open the request</Link>
        </p>
      </Card>
    );
  }
  return (
    <DataState status={status} message={status === "empty" ? "No connectors are installed." : undefined}>
      <WriteNotice gate={gate} />
      {error ? <StatusBanner tone="error">{error}</StatusBanner> : null}
      <Card title="Request access">
        <Field label="Platform">
          <select value={platform} disabled={!gate.allowed} onChange={(e) => { setPlatform(e.target.value); setScope({}); }}>
            {connectors.map((c) => (
              <option key={c.platform_id} value={c.platform_id}>
                {c.platform_id}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Access mode">
          <select value={mode} disabled={!gate.allowed} onChange={(e) => setMode(e.target.value as "read" | "write")}>
            {modes.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
        </Field>
        {mode === "write" ? (
          <StatusBanner tone="warning">
            Write access can change data in the external platform. Data owner approval may be required.
          </StatusBanner>
        ) : null}
        {scopeTypes.map((t, i) => (
          <Field key={t} label={`Scope ${t}`} error={i === 0 && showErr ? scopeError : undefined}>
            <input type="text" value={scope[t] ?? ""} disabled={!gate.allowed} onChange={(e) => setScope({ ...scope, [t]: e.target.value })} />
          </Field>
        ))}
        <Field label="Justification" error={showErr ? justError : undefined}>
          <textarea rows={3} value={justification} disabled={!gate.allowed} onChange={(e) => setJustification(e.target.value)} />
        </Field>
        <Field label="Duration">
          <select value={duration} disabled={!gate.allowed} onChange={(e) => setDuration(e.target.value)}>
            {DURATIONS.map((d) => (
              <option key={d.value} value={d.value}>
                {d.label}
              </option>
            ))}
          </select>
        </Field>
        <p>DPE shows the exact statements it will run after you create the request. Nothing runs before approval.</p>
        <Button variant="primary" disabled={!gate.allowed} onClick={submit}>
          Create request
        </Button>
      </Card>
    </DataState>
  );
}
