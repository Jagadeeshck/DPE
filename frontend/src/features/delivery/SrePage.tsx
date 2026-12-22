import { useCallback, useState } from "react";
import type { FormEvent } from "react";
import { ApiError, useClient } from "../../api/client";
import type { AlertZeroMetrics, AnomalyJob, HandoverReport, OncallSchedule, Slo, StandingApproval } from "../../api/types";
import { useRefreshInterval } from "../../auth/useRefreshInterval";
import { useSession } from "../../auth/SessionProvider";
import { Button, Card, DataState, Field, StatusBanner, Table } from "../../design";
import { useCardData } from "../home/useCardData";
import { rangeFor } from "../monitor/timeRange";
const list = (v: unknown[]) => (v.length ? ("ready" as const) : ("empty" as const));
const pct = (v?: number) => (v === undefined ? "no data" : `${(v * 100).toFixed(1)}%`);
function StandingApprovals({ interval }: { interval: number }) {
  const client = useClient();
  const { hasRole, writable } = useSession();
  const [reload, setReload] = useState(0);
  const load = useCallback(() => client.listStandingApprovals(), [client, reload]); // eslint-disable-line react-hooks/exhaustive-deps
  const items = useCardData<StandingApproval[]>(load, list, interval);
  const [envs, setEnvs] = useState("");
  const [expires, setExpires] = useState("");
  const [maxUses, setMaxUses] = useState("1");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setDone(false);
    const uses = Number(maxUses);
    if (!expires) return setError("Expiry is required.");
    if (Number.isNaN(Date.parse(expires)) || Date.parse(expires) <= Date.now()) return setError("Expiry must be in the future.");
    if (!Number.isInteger(uses) || uses < 1) return setError("Maximum uses must be a whole number of at least 1.");
    setError(null);
    try {
      await client.createStandingApproval({
        scope: { environment_ids: envs.split(",").map((s) => s.trim()).filter(Boolean) },
        risk_ceiling: "low",
        expires_at: new Date(expires).toISOString(),
        max_uses: uses,
      });
      setDone(true);
      setReload((n) => n + 1);
    } catch (err) {
      setError(err instanceof ApiError ? `${err.code}: ${err.message}` : "Request failed.");
    }
  };
  return (
    <Card title="Standing approvals">
      <DataState status={items.status} message={items.status === "empty" ? "No standing approvals." : undefined}>
        <Table
          caption="Standing approvals"
          columns={[
            { key: "id", header: "Id", render: (s) => s.id },
            { key: "scope", header: "Environments", render: (s) => (s.scope.environment_ids ?? []).join(", ") || "all" },
            { key: "exp", header: "Expires", render: (s) => s.expires_at },
            { key: "uses", header: "Uses", render: (s) => `${s.uses ?? 0} of ${s.max_uses}` },
          ]}
          rows={items.data ?? []}
          rowKey={(s) => s.id}
        />
      </DataState>
      {hasRole("approver") ? (
        <form onSubmit={submit} noValidate>
          <h3>Create standing approval</h3>
          {!writable ? <StatusBanner tone="warning">This tenant is suspended or your role is read-only.</StatusBanner> : null}
          <Field label="Environment ids" hint="Comma separated. Risk ceiling is low.">
            <input value={envs} onChange={(e) => setEnvs(e.target.value)} />
          </Field>
          <Field label="Expires at" hint="Required">
            <input type="datetime-local" value={expires} onChange={(e) => setExpires(e.target.value)} />
          </Field>
          <Field label="Maximum uses">
            <input type="number" min={1} value={maxUses} onChange={(e) => setMaxUses(e.target.value)} />
          </Field>
          {error ? <StatusBanner tone="error">{error}</StatusBanner> : null}
          {done ? <StatusBanner>Standing approval created.</StatusBanner> : null}
          <Button type="submit" variant="primary" disabled={!writable}>
            Create standing approval
          </Button>
        </form>
      ) : null}
    </Card>
  );
}
function TextList({ title, items }: { title: string; items?: string[] }) {
  if (!items || items.length === 0) return null;
  return (
    <>
      <h4>{title}</h4>
      <ul>
        {items.map((t) => (
          <li key={t}>{t}</li>
        ))}
      </ul>
    </>
  );
}
function Handover({ report }: { report: HandoverReport }) {
  const c = report.content;
  return (
    <section aria-label={`Handover ${report.period_start} to ${report.period_end}`}>
      <h3>
        {report.period_start} to {report.period_end}
      </h3>
      {/* Handover content may come from agents or runbooks: shown as text only. */}
      <TextList title="Incidents handled" items={c.incidents_handled} />
      <TextList title="Actions taken" items={c.actions_taken} />
      <TextList title="Open incidents" items={c.open_incidents} />
      <TextList title="Pending decisions" items={c.pending_decisions} />
      {c.notice ? <p>{c.notice}</p> : null}
    </section>
  );
}
export default function SrePage() {
  const client = useClient();
  const interval = useRefreshInterval();
  const slos = useCardData<Slo[]>(useCallback(() => client.listSlos(), [client]), list, interval);
  const anomalies = useCardData<AnomalyJob[]>(useCallback(() => client.listAnomalyJobs(), [client]), list, interval);
  const zero = useCardData<AlertZeroMetrics>(
    useCallback(() => client.getAlertZeroMetrics(rangeFor("24h")), [client]),
    (m) => (m.volume === undefined ? "no-data" : "ready"),
    interval,
  );
  const oncall = useCardData<OncallSchedule[]>(useCallback(() => client.listOncallSchedules(), [client]), list, interval);
  const handovers = useCardData<HandoverReport[]>(useCallback(() => client.listHandovers(), [client]), list, interval);
  return (
    <>
      <h1>SRE</h1>
      <div className="dpe-grid">
        <Card title="Service level objectives">
          <DataState status={slos.status} message={slos.status === "empty" ? "No SLOs defined." : undefined}>
            <Table
              caption="SLOs"
              columns={[
                { key: "res", header: "Resource", render: (s) => s.resource_id },
                { key: "ind", header: "Indicator", render: (s) => `${s.indicator} (${s.window})` },
                { key: "tgt", header: "Target", render: (s) => pct(s.target) },
                { key: "att", header: "Attainment", render: (s) => pct(s.attainment) },
                { key: "burn", header: "Burn rate", render: (s) => (s.burn_rate === undefined ? "no data" : s.burn_rate.toFixed(1)) },
              ]}
              rows={slos.data ?? []}
              rowKey={(s) => s.id ?? `${s.resource_id}-${s.indicator}`}
            />
          </DataState>
        </Card>
        <Card title="Anomaly jobs">
          <DataState status={anomalies.status} message={anomalies.status === "empty" ? "No anomaly jobs." : undefined}>
            <Table
              caption="Anomaly jobs"
              columns={[
                { key: "n", header: "Job", render: (a) => a.name },
                { key: "r", header: "Resource", render: (a) => a.resource_id ?? "unspecified" },
                { key: "s", header: "State", render: (a) => a.state },
              ]}
              rows={anomalies.data ?? []}
              rowKey={(a) => a.id}
            />
          </DataState>
        </Card>
        <Card title="Alert_Zero metrics">
          <DataState status={zero.status} message={zero.status === "no-data" ? "no data" : undefined}>
            {zero.data ? (
              <dl className="dpe-dl">
                <dt>Alert volume</dt>
                <dd>{zero.data.volume ?? "no data"}</dd>
                <dt>Deduplication ratio</dt>
                <dd>{pct(zero.data.deduplication_ratio)}</dd>
                <dt>Suppressed</dt>
                <dd>{zero.data.suppressed_count ?? "no data"}</dd>
                <dt>Actionable backlog</dt>
                <dd>{zero.data.actionable_backlog ?? "no data"}</dd>
              </dl>
            ) : null}
          </DataState>
        </Card>
        <Card title="On-call schedules">
          <DataState status={oncall.status} message={oncall.status === "empty" ? "No on-call schedules." : undefined}>
            <ul>
              {(oncall.data ?? []).map((s, i) => (
                <li key={s.id ?? i}>
                  Rotation of {s.rotation.length} shift(s). Escalation: {s.escalation.join(", ")}
                </li>
              ))}
            </ul>
          </DataState>
        </Card>
        <StandingApprovals interval={interval} />
        <Card title="Night-shift handover reports">
          <DataState status={handovers.status} message={handovers.status === "empty" ? "No handover reports." : undefined}>
            {(handovers.data ?? []).map((r) => (
              <Handover key={r.id} report={r} />
            ))}
          </DataState>
        </Card>
      </div>
    </>
  );
}
