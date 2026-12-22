import { useCallback, useEffect, useState } from "react";
import { useClient } from "../../api/client";
import { describeError } from "../../api/errors";
import type { Environment, Freeze } from "../../api/types";
import { useWriteGate, WriteNotice } from "../../auth/useWriteGate";
import { Button, Card, DataState, Field, StatusBanner, Table } from "../../design";
import type { DataStatus } from "../../design";
export default function FreezesPage() {
  const client = useClient();
  const gate = useWriteGate("admin");
  const [freezes, setFreezes] = useState<Freeze[]>([]);
  const [envs, setEnvs] = useState<Environment[]>([]);
  const [status, setStatus] = useState<DataStatus>("loading");
  const [selected, setSelected] = useState<string[]>([]);
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [reason, setReason] = useState("");
  const [msg, setMsg] = useState<{ tone: "info" | "error"; text: string } | null>(null);
  const load = useCallback(async () => {
    try {
      const [f, e] = await Promise.all([client.listFreezes(), client.listEnvironments()]);
      setFreezes(f);
      setEnvs(e);
      setStatus(f.length ? "ready" : "empty");
    } catch {
      setStatus("error");
    }
  }, [client]);
  useEffect(() => {
    void load();
  }, [load]);
  const create = async () => {
    setMsg(null);
    if (!selected.length || !start || !end) {
      setMsg({ tone: "error", text: "Choose at least one environment and enter a start and end time." });
      return;
    }
    try {
      await client.createFreeze({ environment_ids: selected, start, end, reason: reason || undefined });
      setMsg({ tone: "info", text: "Freeze created." });
      setSelected([]);
      setStart("");
      setEnd("");
      setReason("");
      await load();
    } catch (e) {
      setMsg({ tone: "error", text: describeError(e) });
    }
  };
  return (
    <>
      <WriteNotice gate={gate} />
      {msg ? <StatusBanner tone={msg.tone}>{msg.text}</StatusBanner> : null}
      <DataState status={status} message={status === "empty" ? "No freezes are scheduled." : undefined}>
        <Table
          caption="Change freezes"
          rows={freezes}
          rowKey={(f) => `${f.start}-${f.environment_ids.join(",")}`}
          columns={[
            { key: "env", header: "Environments", render: (f) => f.environment_ids.join(", ") },
            { key: "start", header: "Start", render: (f) => f.start },
            { key: "end", header: "End", render: (f) => f.end },
            { key: "reason", header: "Reason", render: (f) => f.reason ?? "none" },
          ]}
        />
      </DataState>
      <Card title="Create a freeze">
        <fieldset>
          <legend>Environments</legend>
          {envs.map((e) => (
            <label key={e.id} className="dpe-check">
              <input
                type="checkbox"
                disabled={!gate.allowed}
                checked={selected.includes(e.id)}
                onChange={(ev) => setSelected(ev.target.checked ? [...selected, e.id] : selected.filter((s) => s !== e.id))}
              />
              {`Freeze ${e.name}`}
            </label>
          ))}
        </fieldset>
        <Field label="Freeze start (ISO 8601)">
          <input type="text" value={start} disabled={!gate.allowed} onChange={(e) => setStart(e.target.value)} />
        </Field>
        <Field label="Freeze end (ISO 8601)">
          <input type="text" value={end} disabled={!gate.allowed} onChange={(e) => setEnd(e.target.value)} />
        </Field>
        <Field label="Freeze reason">
          <input type="text" value={reason} disabled={!gate.allowed} onChange={(e) => setReason(e.target.value)} />
        </Field>
        <Button variant="primary" disabled={!gate.allowed} onClick={create}>
          Create freeze
        </Button>
      </Card>
    </>
  );
}
