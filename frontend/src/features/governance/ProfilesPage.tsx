import { useCallback, useEffect, useState } from "react";
import { useClient } from "../../api/client";
import { describeError } from "../../api/errors";
import type { Environment, GovernanceProfile, PromotionPath } from "../../api/types";
import { useWriteGate, WriteNotice } from "../../auth/useWriteGate";
import type { WriteGate } from "../../auth/useWriteGate";
import { Button, Card, DataState, Field, StatusBanner } from "../../design";
import type { DataStatus } from "../../design";
type Msg = { tone: "info" | "error"; text: string } | null;
function ProfileCard({ env, initial, gate }: { env: Environment; initial: GovernanceProfile; gate: WriteGate }) {
  const client = useClient();
  const [profile, setProfile] = useState<GovernanceProfile>(initial);
  const [msg, setMsg] = useState<Msg>(null);
  const windows = profile.allowed_windows ?? [];
  const setWindow = (i: number, key: "start" | "end", value: string) =>
    setProfile({ ...profile, allowed_windows: windows.map((w, j) => (j === i ? { ...w, [key]: value } : w)) });
  const save = async () => {
    setMsg(null);
    try {
      setProfile(await client.putGovernanceProfile(env.id, profile));
      setMsg({ tone: "info", text: `Profile for ${env.name} saved.` });
    } catch (e) {
      setMsg({ tone: "error", text: describeError(e) });
    }
  };
  const dis = !gate.allowed;
  return (
    <Card title={`Environment ${env.name}${env.production ? " (production)" : ""}`}>
      {msg ? <StatusBanner tone={msg.tone}>{msg.text}</StatusBanner> : null}
      <Field label={`Required approvals for ${env.name}`}>
        <input
          type="number"
          min={0}
          value={profile.required_approvals}
          disabled={dis}
          onChange={(e) => setProfile({ ...profile, required_approvals: Math.max(0, Number(e.target.value) || 0) })}
        />
      </Field>
      {(
        [
          ["require_ticket", "Require a change ticket"],
          ["allow_standing_approvals", "Allow standing approvals"],
          ["require_predecessor_applied", "Require the previous environment to be applied first"],
        ] as const
      ).map(([key, text]) => (
        <label key={key} className="dpe-check">
          <input
            type="checkbox"
            checked={Boolean(profile[key])}
            disabled={dis}
            onChange={(e) => setProfile({ ...profile, [key]: e.target.checked })}
          />
          {`${text} (${env.name})`}
        </label>
      ))}
      <h3>Change windows</h3>
      {windows.length === 0 ? <p>No window set. Changes are allowed at any time unless a freeze applies.</p> : null}
      {windows.map((w, i) => (
        <div key={i} className="dpe-actions">
          <Field label={`${env.name} window ${i + 1} start (ISO 8601)`}>
            <input type="text" value={w.start} disabled={dis} onChange={(e) => setWindow(i, "start", e.target.value)} />
          </Field>
          <Field label={`${env.name} window ${i + 1} end (ISO 8601)`}>
            <input type="text" value={w.end} disabled={dis} onChange={(e) => setWindow(i, "end", e.target.value)} />
          </Field>
          <Button
            disabled={dis}
            onClick={() => setProfile({ ...profile, allowed_windows: windows.filter((_, j) => j !== i) })}
          >{`Remove window ${i + 1} of ${env.name}`}</Button>
        </div>
      ))}
      <div className="dpe-actions">
        <Button
          disabled={dis}
          onClick={() => setProfile({ ...profile, allowed_windows: [...windows, { start: "", end: "" }] })}
        >{`Add window to ${env.name}`}</Button>
        <Button variant="primary" disabled={dis} onClick={save}>{`Save profile for ${env.name}`}</Button>
      </div>
    </Card>
  );
}
function PromotionCard({ projectId, envs, initial, gate }: { projectId: string; envs: Environment[]; initial: PromotionPath; gate: WriteGate }) {
  const client = useClient();
  const [order, setOrder] = useState(initial.ordered_environment_ids);
  const [msg, setMsg] = useState<Msg>(null);
  const name = (id: string) => envs.find((e) => e.id === id)?.name ?? id;
  const move = (i: number, d: number) => {
    const next = [...order];
    [next[i], next[i + d]] = [next[i + d], next[i]];
    setOrder(next);
  };
  const save = async () => {
    setMsg(null);
    try {
      await client.putPromotionPath(projectId, { ordered_environment_ids: order });
      setMsg({ tone: "info", text: `Promotion path for ${projectId} saved.` });
    } catch (e) {
      setMsg({ tone: "error", text: describeError(e) });
    }
  };
  return (
    <Card title={`Promotion path for ${projectId}`}>
      {msg ? <StatusBanner tone={msg.tone}>{msg.text}</StatusBanner> : null}
      <ol aria-label={`Promotion order for ${projectId}`}>
        {order.map((id, i) => (
          <li key={id}>
            {name(id)}{" "}
            <Button disabled={!gate.allowed || i === 0} onClick={() => move(i, -1)}>{`Move ${name(id)} earlier`}</Button>{" "}
            <Button disabled={!gate.allowed || i === order.length - 1} onClick={() => move(i, 1)}>{`Move ${name(id)} later`}</Button>
          </li>
        ))}
      </ol>
      <Button variant="primary" disabled={!gate.allowed} onClick={save}>{`Save promotion path for ${projectId}`}</Button>
    </Card>
  );
}
export default function ProfilesPage() {
  const client = useClient();
  const gate = useWriteGate("admin");
  const [status, setStatus] = useState<DataStatus>("loading");
  const [envs, setEnvs] = useState<Environment[]>([]);
  const [profiles, setProfiles] = useState<Record<string, GovernanceProfile>>({});
  const [paths, setPaths] = useState<Record<string, PromotionPath>>({});
  const load = useCallback(async () => {
    try {
      const list = await client.listEnvironments();
      const projects = [...new Set(list.map((e) => e.project_id))];
      const [ps, pp] = await Promise.all([
        Promise.all(list.map((e) => client.getGovernanceProfile(e.id).catch(() => null))),
        Promise.all(projects.map((p) => client.getPromotionPath(p).catch(() => null))),
      ]);
      setEnvs(list);
      setProfiles(Object.fromEntries(list.flatMap((e, i) => (ps[i] ? [[e.id, ps[i] as GovernanceProfile]] : []))));
      setPaths(Object.fromEntries(projects.flatMap((p, i) => (pp[i] ? [[p, pp[i] as PromotionPath]] : []))));
      setStatus(list.length ? "ready" : "empty");
    } catch {
      setStatus("error");
    }
  }, [client]);
  useEffect(() => {
    void load();
  }, [load]);
  return (
    <>
      <WriteNotice gate={gate} />
      <p>Separation of duties is a tenant setting and applies to every environment. Only admins change profiles.</p>
      <DataState status={status} message={status === "empty" ? "No environments yet." : undefined}>
        {envs.map((e) =>
          profiles[e.id] ? (
            <ProfileCard key={e.id} env={e} initial={profiles[e.id]} gate={gate} />
          ) : (
            <Card key={e.id} title={`Environment ${e.name}`}>
              <p>no data: no governance profile is set for this environment.</p>
            </Card>
          ),
        )}
        {Object.entries(paths).map(([projectId, p]) => (
          <PromotionCard key={projectId} projectId={projectId} envs={envs} initial={p} gate={gate} />
        ))}
      </DataState>
    </>
  );
}
