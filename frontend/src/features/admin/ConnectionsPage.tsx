import { useCallback, useEffect, useState } from "react";
import { useClient } from "../../api/client";
import { describeError } from "../../api/errors";
import type { Account, Check, Connection, ProviderInfo, SecretRef } from "../../api/types";
import { useSession } from "../../auth/SessionProvider";
import { useWriteGate, WriteNotice } from "../../auth/useWriteGate";
import { Button, Card, DataState, Field, PreviewBadge, SecretRefField, StatusBanner, Table, isPreview, validateSecretName } from "../../design";
import type { DataStatus, SecretRefDraft } from "../../design";
function CheckResult({ check }: { check: Check }) {
  return (
    <ul aria-label="Check results">
      {(check.checks ?? [{ name: "overall", ok: check.ok }]).map((c, i) => (
        <li key={i}>{`${c.name ?? "check"}: ${c.ok ? "passed" : "failed"}${c.message ? `. ${c.message}` : ""}`}</li>
      ))}
    </ul>
  );
}
export default function ConnectionsPage() {
  const client = useClient();
  const { me } = useSession();
  const gate = useWriteGate("admin");
  const [status, setStatus] = useState<DataStatus>("loading");
  const [connections, setConnections] = useState<Connection[]>([]);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [checks, setChecks] = useState<Record<string, Check>>({});
  const [msg, setMsg] = useState<{ tone: "info" | "error"; text: string } | null>(null);
  const [providerId, setProviderId] = useState("");
  const [ref, setRef] = useState<SecretRefDraft>({ backend: "aws_secrets_manager", name: "" });
  const [showErr, setShowErr] = useState(false);
  const [accProvider, setAccProvider] = useState("");
  const [externalId, setExternalId] = useState("");
  const [connectionId, setConnectionId] = useState("");
  const scope = me?.tenant_id ?? "";
  const load = useCallback(async () => {
    try {
      const [c, a, p] = await Promise.all([client.listConnections(), client.listAccounts(), client.listProviders()]);
      setConnections(c);
      setAccounts(a);
      setProviders(p);
      setStatus("ready");
    } catch {
      setStatus("error");
    }
  }, [client]);
  useEffect(() => {
    void load();
  }, [load]);
  const verify = async (key: string, fn: () => Promise<Check>) => {
    setMsg(null);
    try {
      const r = await fn();
      setChecks((prev) => ({ ...prev, [key]: r }));
    } catch (e) {
      setMsg({ tone: "error", text: describeError(e) });
    }
  };
  const createConnection = async () => {
    setMsg(null);
    setShowErr(true);
    if (!providerId || validateSecretName(ref.name)) return;
    const secret_ref: SecretRef = { ...ref, scope };
    try {
      await client.createConnection({ provider_id: providerId, secret_ref });
      setMsg({ tone: "info", text: "Connection created. Verify it before use." });
      setRef({ ...ref, name: "" });
      setShowErr(false);
      await load();
    } catch (e) {
      setMsg({ tone: "error", text: describeError(e) });
    }
  };
  const createAccount = async () => {
    setMsg(null);
    if (!accProvider || !externalId.trim() || !connectionId) {
      setMsg({ tone: "error", text: "Choose a provider and connection and enter the account id." });
      return;
    }
    try {
      await client.createAccount({ provider_id: accProvider, external_id: externalId.trim(), connection_id: connectionId });
      setMsg({ tone: "info", text: "Account registered. Verify it before use." });
      setExternalId("");
      await load();
    } catch (e) {
      setMsg({ tone: "error", text: describeError(e) });
    }
  };
  const dis = !gate.allowed;
  const providerCell = (id: string) => (
    <>
      {id}
      {isPreview(providers.find((p) => p.provider_id === id)) ? <PreviewBadge /> : null}
    </>
  );
  const providerSelect = (value: string, set: (v: string) => void) => (
    <select value={value} disabled={dis} onChange={(e) => set(e.target.value)}>
      <option value="">Select a provider</option>
      {providers.map((p) => (
        <option key={p.provider_id} value={p.provider_id}>
          {p.provider_id}
          {isPreview(p) ? " (Preview)" : ""}
        </option>
      ))}
    </select>
  );
  return (
    <DataState status={status}>
      <WriteNotice gate={gate} />
      {msg ? <StatusBanner tone={msg.tone}>{msg.text}</StatusBanner> : null}
      <Card title="Connections">
        <Table
          caption="Cloud connections"
          rows={connections}
          rowKey={(c) => c.id}
          columns={[
            { key: "id", header: "Connection", render: (c) => c.id },
            { key: "prov", header: "Provider", render: (c) => providerCell(c.provider_id) },
            { key: "ref", header: "Secret reference", render: (c) => `${c.secret_ref.backend}:${c.secret_ref.name}` },
            { key: "st", header: "Status", render: (c) => c.status },
            {
              key: "v",
              header: "Verify",
              render: (c) => (
                <>
                  <Button onClick={() => verify(c.id, () => client.verifyConnection(c.id))}>{`Verify ${c.id}`}</Button>
                  {checks[c.id] ? <CheckResult check={checks[c.id]} /> : null}
                </>
              ),
            },
          ]}
        />
        <h3>Add a connection</h3>
        <Field label="Connection provider">{providerSelect(providerId, setProviderId)}</Field>
        <SecretRefField label="Connection secret" value={ref} scope={scope} onChange={setRef} showError={showErr} />
        <Button variant="primary" disabled={dis} onClick={createConnection}>
          Create connection
        </Button>
      </Card>
      <Card title="Tenant accounts">
        <Table
          caption="Tenant accounts"
          rows={accounts}
          rowKey={(a) => a.id}
          columns={[
            { key: "id", header: "Account", render: (a) => a.id },
            { key: "prov", header: "Provider", render: (a) => providerCell(a.provider_id) },
            { key: "ext", header: "Account id", render: (a) => a.external_id },
            { key: "st", header: "Status", render: (a) => a.status },
            {
              key: "v",
              header: "Verify",
              render: (a) => (
                <>
                  <Button onClick={() => verify(a.id, () => client.verifyAccount(a.id))}>{`Verify ${a.id}`}</Button>
                  {checks[a.id] ? <CheckResult check={checks[a.id]} /> : null}
                </>
              ),
            },
          ]}
        />
        <h3>Register an account</h3>
        <p>DPE deploys into accounts you supply. It never creates accounts.</p>
        <Field label="Account provider">{providerSelect(accProvider, setAccProvider)}</Field>
        <Field label="Account id, subscription or project">
          <input type="text" value={externalId} disabled={dis} onChange={(e) => setExternalId(e.target.value)} />
        </Field>
        <Field label="Account connection">
          <select value={connectionId} disabled={dis} onChange={(e) => setConnectionId(e.target.value)}>
            <option value="">Select a connection</option>
            {connections.map((c) => (
              <option key={c.id} value={c.id}>
                {c.id}
              </option>
            ))}
          </select>
        </Field>
        <Button variant="primary" disabled={dis} onClick={createAccount}>
          Register account
        </Button>
      </Card>
    </DataState>
  );
}
