import { useState } from "react";
import { useClient } from "../../api/client";
import type { Account, Check, Environment } from "../../api/types";
import { useWritable } from "../../auth/SessionProvider";
import { Button, Field, StatusBanner } from "../../design";
export function EnvironmentStep({
  provider,
  environments,
  accounts,
  envId,
  accountId,
  onChange,
}: {
  provider: string;
  environments: Environment[];
  accounts: Account[];
  /** Empty string means create a new environment from the project step names. */
  envId: string;
  accountId: string;
  onChange: (next: { envId: string; accountId: string }) => void;
}) {
  const client = useClient();
  const writable = useWritable();
  const [result, setResult] = useState<Check | null>(null);
  const [error, setError] = useState("");
  const envs = environments.filter((e) => e.provider_id === provider);
  const accts = accounts.filter((a) => a.provider_id === provider);
  const verify = async () => {
    setError("");
    setResult(null);
    try {
      setResult(await client.verifyAccount(accountId));
    } catch {
      setError("Verification request failed.");
    }
  };
  return (
    <div>
      <h2>Environment and account</h2>
      <Field label="Environment" hint="Pick an existing environment or create one from the project step.">
        <select value={envId} onChange={(e) => onChange({ envId: e.target.value, accountId })}>
          <option value="">Create a new environment</option>
          {envs.map((e) => (
            <option key={e.id} value={e.id}>
              {e.name} ({e.region})
            </option>
          ))}
        </select>
      </Field>
      <Field label="Account" hint="Accounts are customer-supplied. DPE does not create accounts.">
        <select value={accountId} onChange={(e) => onChange({ envId, accountId: e.target.value })}>
          <option value="">No account selected</option>
          {accts.map((a) => (
            <option key={a.id} value={a.id}>
              {a.external_id} ({a.status})
            </option>
          ))}
        </select>
      </Field>
      <Button onClick={verify} disabled={!accountId || !writable}>
        Verify account
      </Button>
      {error ? <StatusBanner tone="error">{error}</StatusBanner> : null}
      {result ? (
        <div role="status">
          <p>Verification {result.ok ? "passed" : "failed"}.</p>
          <ul>
            {(result.checks ?? []).map((c) => (
              <li key={c.name}>
                {c.name}: {c.ok ? "ok" : "failed"}
                {c.message ? `, ${c.message}` : ""}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}
