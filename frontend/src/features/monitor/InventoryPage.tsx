import { useCallback, useMemo, useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router-dom";
import { ApiError, useClient } from "../../api/client";
import type { CloudProvider, ObservedResource, SecretRef } from "../../api/types";
import { useSession } from "../../auth/SessionProvider";
import { Button, Card, Field, HealthBadge, StatusBanner, Table } from "../../design";
import { EvidenceText } from "./Evidence";
import { GatewayView, useGatewayData } from "./gateway";
const BACKENDS: SecretRef["backend"][] = ["aws_secrets_manager", "gcp_secret_manager", "azure_key_vault", "env"];
function RegisterForm({ disabled, onDone }: { disabled: boolean; onDone: () => void }) {
  const client = useClient();
  const { writable } = useSession();
  const [provider, setProvider] = useState<CloudProvider>("aws");
  const [account, setAccount] = useState("");
  const [ids, setIds] = useState("");
  const [backend, setBackend] = useState<SecretRef["backend"]>("aws_secrets_manager");
  const [name, setName] = useState("");
  const [scope, setScope] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const off = disabled || !writable;
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setDone(false);
    const identifiers = ids.split(",").map((s) => s.trim()).filter(Boolean);
    if (!account.trim() || identifiers.length === 0 || !name.trim() || !scope.trim()) {
      setError("Account, resource identifiers, secret reference name and scope are required.");
      return;
    }
    setError(null);
    try {
      await client.registerResource({
        provider_id: provider,
        account_id: account.trim(),
        resource_identifiers: identifiers,
        secret_ref: { backend, name: name.trim(), scope: scope.trim() },
      });
      setDone(true);
      setAccount("");
      setIds("");
      onDone();
    } catch (err) {
      setError(err instanceof ApiError ? `${err.code}: ${err.message}` : "Request failed.");
    }
  };
  return (
    <Card title="Register existing infrastructure">
      {!writable ? <StatusBanner tone="warning">This tenant is suspended or your role is read-only.</StatusBanner> : null}
      <form onSubmit={submit} noValidate>
        <Field label="Provider">
          <select value={provider} onChange={(e) => setProvider(e.target.value as CloudProvider)}>
            <option value="aws">aws</option>
            <option value="gcp">gcp</option>
            <option value="azure">azure</option>
          </select>
        </Field>
        <Field label="Account" hint="Account, project or subscription identifier">
          <input value={account} onChange={(e) => setAccount(e.target.value)} />
        </Field>
        <Field label="Resource identifiers" hint="Comma separated ARNs, resource names or ids">
          <input value={ids} onChange={(e) => setIds(e.target.value)} />
        </Field>
        <Field label="Secret reference backend">
          <select value={backend} onChange={(e) => setBackend(e.target.value as SecretRef["backend"])}>
            {BACKENDS.map((b) => (
              <option key={b} value={b}>
                {b}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Secret reference name" hint="The name of the stored secret, never its value">
          <input value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field label="Secret reference scope">
          <input value={scope} onChange={(e) => setScope(e.target.value)} />
        </Field>
        {error ? <StatusBanner tone="error">{error}</StatusBanner> : null}
        {done ? <StatusBanner>Registration submitted.</StatusBanner> : null}
        <Button type="submit" variant="primary" disabled={off}>
          Register
        </Button>
      </form>
    </Card>
  );
}
export default function InventoryPage() {
  const client = useClient();
  const { hasRole } = useSession();
  const [reload, setReload] = useState(0);
  const [env, setEnv] = useState("");
  const [type, setType] = useState("");
  const load = useCallback(() => client.listObservedResources(), [client, reload]); // eslint-disable-line react-hooks/exhaustive-deps
  const state = useGatewayData<ObservedResource[]>(load);
  const all = useMemo(() => state.data ?? [], [state.data]);
  const envs = [...new Set(all.map((r) => r.environment_id).filter((e): e is string => Boolean(e)))];
  const types = [...new Set(all.map((r) => r.type))];
  const shown = all.filter((r) => (!env || r.environment_id === env) && (!type || r.type === type));
  return (
    <>
      <h2>Resource inventory</h2>
      <GatewayView state={state} isEmpty={(d) => d.length === 0} emptyMessage="No resources observed yet.">
        {() => (
          <>
            <div className="dpe-filters">
              <Field label="Environment">
                <select value={env} onChange={(e) => setEnv(e.target.value)}>
                  <option value="">All</option>
                  {envs.map((e) => (
                    <option key={e} value={e}>
                      {e}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Type">
                <select value={type} onChange={(e) => setType(e.target.value)}>
                  <option value="">All</option>
                  {types.map((t) => (
                    <option key={t} value={t}>
                      {t}
                    </option>
                  ))}
                </select>
              </Field>
            </div>
            <Table
              caption="Observed resources"
              columns={[
                { key: "name", header: "Name", render: (r) => <Link to={`/monitor/resources/${r.id}`}>{r.name}</Link> },
                { key: "type", header: "Type", render: (r) => r.type },
                { key: "env", header: "Environment", render: (r) => r.environment_id ?? "unspecified" },
                { key: "health", header: "Health", render: (r) => <HealthBadge health={r.health} /> },
                { key: "evidence", header: "Evidence", render: (r) => <EvidenceText health={r.health} /> },
              ]}
              rows={shown}
              rowKey={(r) => r.id}
            />
          </>
        )}
      </GatewayView>
      {hasRole("builder") ? (
        <RegisterForm disabled={state.status === "unsupported_version"} onDone={() => setReload((n) => n + 1)} />
      ) : null}
    </>
  );
}
