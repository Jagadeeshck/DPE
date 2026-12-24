import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";
import { useClient } from "../../api/client";
import { describeError } from "../../api/errors";
import type { AuthRealm, AuthRealmInput, RealmTestResult, RealmType, SecretRef } from "../../api/types";
import { useSession } from "../../auth/SessionProvider";
import { useWriteGate, WriteNotice } from "../../auth/useWriteGate";
import { Badge, Button, Card, DataState, Field, SecretRefField, StatusBanner, Table, validateSecretName } from "../../design";
import type { DataStatus, SecretRefDraft } from "../../design";

interface Draft {
  name: string;
  type: RealmType;
  breakGlass: string;
  issuer: string;
  audience: string;
  clientId: string;
  secret: SecretRefDraft;
  groupsClaim: string;
  jwksUrl: string;
  subPattern: string;
  maxLifetime: string;
}

const EMPTY: Draft = {
  name: "",
  type: "oidc",
  breakGlass: "",
  issuer: "",
  audience: "",
  clientId: "",
  secret: { backend: "aws_secrets_manager", name: "" },
  groupsClaim: "groups",
  jwksUrl: "",
  subPattern: "",
  maxLifetime: "",
};

const str = (v: unknown) => (typeof v === "string" ? v : "");

function toDraft(r: AuthRealm): Draft {
  const c = r.config;
  const secret = (c.client_secret ?? {}) as Partial<SecretRef>;
  return {
    ...EMPTY,
    name: r.name,
    type: r.type,
    breakGlass: Array.isArray(c.break_glass_users) ? (c.break_glass_users as string[]).join(", ") : "",
    issuer: str(c.issuer),
    audience: str(c.audience),
    clientId: str(c.client_id),
    secret: { backend: secret.backend ?? "aws_secrets_manager", name: secret.name ?? "" },
    groupsClaim: str(c.groups_claim) || "groups",
    jwksUrl: str(c.jwks_url),
    subPattern: str(c.sub_pattern),
    maxLifetime: typeof c.max_lifetime_seconds === "number" ? String(c.max_lifetime_seconds) : "",
  };
}

/** Builds the realm config. Secrets are references only (backend, name, tenant scope). */
function toConfig(d: Draft, scope: string): Record<string, unknown> {
  if (d.type === "native") {
    return { break_glass_users: d.breakGlass.split(",").map((u) => u.trim()).filter(Boolean) };
  }
  const base: Record<string, unknown> = { issuer: d.issuer.trim(), audience: d.audience.trim() };
  if (d.jwksUrl.trim()) base.jwks_url = d.jwksUrl.trim();
  if (d.type === "oidc") {
    return { ...base, client_id: d.clientId.trim(), client_secret: { ...d.secret, scope }, groups_claim: d.groupsClaim.trim() };
  }
  const jwt: Record<string, unknown> = { ...base, sub_pattern: d.subPattern.trim() };
  if (d.maxLifetime.trim()) jwt.max_lifetime_seconds = Number(d.maxLifetime);
  return jwt;
}

function RealmForm({
  initial,
  scope,
  disabled,
  submitLabel,
  lockType,
  onSubmit,
  onCancel,
}: {
  initial: Draft;
  scope: string;
  disabled: boolean;
  submitLabel: string;
  lockType: boolean;
  onSubmit: (d: Draft) => void;
  onCancel?: () => void;
}) {
  const [d, setD] = useState<Draft>(initial);
  const [showErr, setShowErr] = useState(false);
  const set = <K extends keyof Draft>(k: K, v: Draft[K]) => setD((prev) => ({ ...prev, [k]: v }));
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setShowErr(true);
    if (!d.name.trim()) return;
    if (d.type === "oidc" && d.secret.name && validateSecretName(d.secret.name)) return;
    onSubmit(d);
  };
  return (
    <form onSubmit={submit} aria-label={submitLabel}>
      <Field label="Realm name">
        <input type="text" value={d.name} onChange={(e) => set("name", e.target.value)} />
      </Field>
      <Field label="Realm type">
        <select value={d.type} disabled={lockType} onChange={(e) => set("type", e.target.value as RealmType)}>
          <option value="native">Local accounts (native)</option>
          <option value="oidc">OpenID Connect</option>
          <option value="jwt">JWT for service accounts</option>
        </select>
      </Field>
      {d.type === "native" ? (
        <Field label="Break-glass users" hint="Comma separated usernames that may sign in with a password when local login is otherwise limited.">
          <input type="text" value={d.breakGlass} onChange={(e) => set("breakGlass", e.target.value)} />
        </Field>
      ) : (
        <>
          <Field label="Issuer URL">
            <input type="text" value={d.issuer} onChange={(e) => set("issuer", e.target.value)} />
          </Field>
          <Field label="Audience">
            <input type="text" value={d.audience} onChange={(e) => set("audience", e.target.value)} />
          </Field>
          <Field label="JWKS URL" hint="Optional. Leave empty to use the issuer's discovery document.">
            <input type="text" value={d.jwksUrl} onChange={(e) => set("jwksUrl", e.target.value)} />
          </Field>
        </>
      )}
      {d.type === "oidc" ? (
        <>
          <Field label="Client ID">
            <input type="text" value={d.clientId} onChange={(e) => set("clientId", e.target.value)} />
          </Field>
          <Field label="Groups claim">
            <input type="text" value={d.groupsClaim} onChange={(e) => set("groupsClaim", e.target.value)} />
          </Field>
          <SecretRefField label="Client secret" value={d.secret} scope={scope} showError={showErr && d.secret.name !== ""} onChange={(v) => set("secret", v)} />
        </>
      ) : null}
      {d.type === "jwt" ? (
        <>
          <Field label="Subject pattern" hint="Service accounts whose sub claim matches. * matches any run of characters.">
            <input type="text" value={d.subPattern} onChange={(e) => set("subPattern", e.target.value)} />
          </Field>
          <Field label="Maximum token lifetime (seconds)">
            <input type="number" min={1} value={d.maxLifetime} onChange={(e) => set("maxLifetime", e.target.value)} />
          </Field>
        </>
      ) : null}
      {showErr && !d.name.trim() ? <StatusBanner tone="error">Enter a realm name.</StatusBanner> : null}
      <Button type="submit" variant="primary" disabled={disabled}>
        {submitLabel}
      </Button>
      {onCancel ? <Button onClick={onCancel}>Cancel</Button> : null}
    </form>
  );
}

export default function AuthRealmsPage() {
  const client = useClient();
  const { me } = useSession();
  const gate = useWriteGate("admin");
  const [status, setStatus] = useState<DataStatus>("loading");
  const [realms, setRealms] = useState<AuthRealm[]>([]);
  const [results, setResults] = useState<Record<string, RealmTestResult>>({});
  const [editing, setEditing] = useState<AuthRealm | null>(null);
  const [msg, setMsg] = useState<{ tone: "info" | "error"; text: string } | null>(null);
  const scope = me?.tenant_id ?? "";

  const load = useCallback(async () => {
    try {
      setRealms((await client.listRealms()).sort((a, b) => a.order - b.order));
      setStatus("ready");
    } catch {
      setStatus("error");
    }
  }, [client]);
  useEffect(() => {
    void load();
  }, [load]);

  const act = async (fn: () => Promise<unknown>, done?: string) => {
    setMsg(null);
    try {
      await fn();
      if (done) setMsg({ tone: "info", text: done });
      await load();
    } catch (e) {
      setMsg({ tone: "error", text: describeError(e) });
    }
  };
  const move = (index: number, delta: number) => {
    const ids = realms.map((r) => r.id);
    const target = index + delta;
    if (target < 0 || target >= ids.length) return;
    [ids[index], ids[target]] = [ids[target], ids[index]];
    void act(() => client.orderRealms(ids));
  };
  const test = async (r: AuthRealm) => {
    setMsg(null);
    try {
      const res = await client.testRealm(r.id);
      setResults((prev) => ({ ...prev, [r.id]: res }));
    } catch (e) {
      setResults((prev) => {
        const next = { ...prev };
        delete next[r.id];
        return next;
      });
      setMsg({ tone: "error", text: describeError(e) });
    }
  };
  const create = (d: Draft) => {
    const input: AuthRealmInput = { name: d.name.trim(), type: d.type, config: toConfig(d, scope) };
    void act(() => client.createRealm(input), `Realm ${input.name} added at the end of the chain.`);
  };
  const update = (r: AuthRealm, d: Draft) => {
    setEditing(null);
    void act(() => client.updateRealm(r.id, { name: d.name.trim(), config: toConfig(d, scope) }), `Realm ${d.name.trim()} updated.`);
  };

  return (
    <>
      <WriteNotice gate={gate} />
      {msg ? <StatusBanner tone={msg.tone}>{msg.text}</StatusBanner> : null}
      <Card title="Authentication realms">
        <p>
          DPE tries the realms from top to bottom and uses the first one that recognises the credential. Reorder them to change the chain.
        </p>
        <DataState status={status} message={status === "error" ? "Could not load realms." : "Loading realms"}>
          <Table
            caption="Authentication realms"
            rows={realms}
            rowKey={(r) => r.id}
            columns={[
              { key: "order", header: "Order", render: (r) => realms.indexOf(r) + 1 },
              { key: "name", header: "Name", render: (r) => r.name },
              { key: "type", header: "Type", render: (r) => r.type },
              {
                key: "state",
                header: "State",
                render: (r) => (
                  <>
                    <Badge tone={r.enabled ? "info" : "neutral"}>{r.enabled ? "Enabled" : "Disabled"}</Badge>
                    {r.internal ? " Built in" : ""}
                  </>
                ),
              },
              {
                key: "actions",
                header: "Actions",
                render: (r) => {
                  const i = realms.indexOf(r);
                  const locked = !gate.allowed || r.internal;
                  const result = results[r.id];
                  return (
                    <>
                      <Button aria-label={`Move ${r.name} up`} disabled={!gate.allowed || i === 0} onClick={() => move(i, -1)}>
                        Up
                      </Button>
                      <Button aria-label={`Move ${r.name} down`} disabled={!gate.allowed || i === realms.length - 1} onClick={() => move(i, 1)}>
                        Down
                      </Button>
                      <Button
                        aria-label={`${r.enabled ? "Disable" : "Enable"} ${r.name}`}
                        disabled={locked}
                        onClick={() => void act(() => client.updateRealm(r.id, { enabled: !r.enabled }))}
                      >
                        {r.enabled ? "Disable" : "Enable"}
                      </Button>
                      <Button aria-label={`Test ${r.name}`} onClick={() => void test(r)}>
                        Test connection
                      </Button>
                      <Button aria-label={`Edit ${r.name}`} disabled={locked} onClick={() => setEditing(r)}>
                        Edit
                      </Button>
                      <Button aria-label={`Delete ${r.name}`} disabled={locked} onClick={() => void act(() => client.deleteRealm(r.id), `Realm ${r.name} deleted.`)}>
                        Delete
                      </Button>
                      {result ? (
                        <ul aria-label={`Test result for ${r.name}`}>
                          {result.checks.map((c, n) => (
                            <li key={n}>{`${c.name}: ${c.ok ? "passed" : "failed"}`}</li>
                          ))}
                          <li>{result.ok ? "Overall: passed" : "Overall: failed"}</li>
                        </ul>
                      ) : null}
                    </>
                  );
                },
              },
            ]}
          />
        </DataState>
      </Card>
      {editing ? (
        <Card title={`Edit realm ${editing.name}`}>
          <RealmForm key={editing.id} initial={toDraft(editing)} scope={scope} disabled={!gate.allowed} submitLabel="Save realm" lockType onSubmit={(d) => update(editing, d)} onCancel={() => setEditing(null)} />
        </Card>
      ) : null}
      <Card title="Add a realm">
        <RealmForm initial={EMPTY} scope={scope} disabled={!gate.allowed} submitLabel="Add realm" lockType={false} onSubmit={create} />
      </Card>
    </>
  );
}
