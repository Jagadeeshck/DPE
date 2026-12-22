import { useCallback, useEffect, useState } from "react";
import { useClient } from "../../api/client";
import { describeError } from "../../api/errors";
import type { ConnectorPlugin } from "../../api/types";
import { useWriteGate, WriteNotice } from "../../auth/useWriteGate";
import { Button, Card, DataState, Field, StatusBanner, Table } from "../../design";
import type { DataStatus } from "../../design";
export default function PluginsPage() {
  const client = useClient();
  const gate = useWriteGate("admin");
  const [status, setStatus] = useState<DataStatus>("loading");
  const [plugins, setPlugins] = useState<ConnectorPlugin[]>([]);
  const [pkg, setPkg] = useState<File | null>(null);
  const [sig, setSig] = useState<File | null>(null);
  const [msg, setMsg] = useState<{ tone: "info" | "error"; text: string } | null>(null);
  const load = useCallback(async () => {
    try {
      const p = await client.listConnectorPlugins();
      setPlugins(p);
      setStatus(p.length ? "ready" : "empty");
    } catch {
      setStatus("error");
    }
  }, [client]);
  useEffect(() => {
    void load();
  }, [load]);
  const install = async () => {
    setMsg(null);
    if (!pkg || !sig) {
      setMsg({ tone: "error", text: "Choose a plugin package and its signature file." });
      return;
    }
    try {
      const p = await client.installConnectorPlugin(pkg, sig);
      setMsg({ tone: "info", text: `Plugin ${p.platform_id} ${p.version} installed.` });
      await load();
    } catch (e) {
      setMsg({ tone: "error", text: describeError(e) });
    }
  };
  return (
    <>
      <WriteNotice gate={gate} />
      {msg ? <StatusBanner tone={msg.tone}>{msg.text}</StatusBanner> : null}
      <DataState status={status} message={status === "empty" ? "No plugins are installed." : undefined}>
        <Table
          caption="Connector plugins"
          rows={plugins}
          rowKey={(p) => p.id}
          columns={[
            { key: "p", header: "Platform", render: (p) => p.platform_id },
            { key: "v", header: "Version", render: (p) => p.version },
            { key: "s", header: "Signature", render: (p) => (p.signature_valid ? "signature valid" : "signature invalid") },
            { key: "i", header: "Installed", render: (p) => p.installed_at ?? "no data" },
          ]}
        />
      </DataState>
      <Card title="Install a plugin">
        <p>Only signed plugins are accepted. Unsigned or invalid plugins are rejected.</p>
        <Field label="Plugin package">
          <input type="file" disabled={!gate.allowed} onChange={(e) => setPkg(e.target.files?.[0] ?? null)} />
        </Field>
        <Field label="Plugin signature">
          <input type="file" disabled={!gate.allowed} onChange={(e) => setSig(e.target.files?.[0] ?? null)} />
        </Field>
        <Button variant="primary" disabled={!gate.allowed} onClick={install}>
          Install plugin
        </Button>
      </Card>
    </>
  );
}
