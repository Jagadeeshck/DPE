import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";
import { useClient } from "../../api/client";
import { describeError } from "../../api/errors";
import type { MappingPreview, MappingRule, Role, RoleMapping } from "../../api/types";
import { useWriteGate, WriteNotice } from "../../auth/useWriteGate";
import { Button, Card, DataState, Field, StatusBanner, Table } from "../../design";
import type { DataStatus } from "../../design";

type Operator = "equals" | "in" | "any_of" | "glob";
type Combinator = "field" | "all" | "any";
interface Condition {
  negate: boolean;
  name: string;
  operator: Operator;
  value: string;
}
const ROLES: Role[] = ["viewer", "builder", "approver", "admin"];
const OPERATORS: Array<{ value: Operator; label: string }> = [
  { value: "equals", label: "equals" },
  { value: "in", label: "is one of" },
  { value: "any_of", label: "contains any of" },
  { value: "glob", label: "matches pattern" },
];
const blank = (): Condition => ({ negate: false, name: "claims.groups", operator: "any_of", value: "" });

function conditionRule(c: Condition): MappingRule {
  const list = c.value.split(",").map((v) => v.trim()).filter(Boolean);
  const spec = { name: c.name.trim() } as { name: string; equals?: string; in?: string[]; any_of?: string[]; glob?: string };
  if (c.operator === "in" || c.operator === "any_of") spec[c.operator] = list;
  else spec[c.operator] = c.value.trim();
  const rule: MappingRule = { field: spec };
  return c.negate ? { except: rule } : rule;
}

/** Builds the rule sent to the API: one field, all of, or any of. `except` is only valid inside `all`. */
export function buildRule(mode: Combinator, conditions: Condition[]): MappingRule {
  if (mode === "field") return conditionRule({ ...conditions[0], negate: false });
  if (mode === "any") return { any: conditions.map((c) => conditionRule({ ...c, negate: false })) };
  return { all: conditions.map(conditionRule) };
}

function describeRule(rule: unknown): string {
  return JSON.stringify(rule);
}

export default function RoleMappingsPage() {
  const client = useClient();
  const gate = useWriteGate("admin");
  const [status, setStatus] = useState<DataStatus>("loading");
  const [mappings, setMappings] = useState<RoleMapping[]>([]);
  const [msg, setMsg] = useState<{ tone: "info" | "error"; text: string } | null>(null);
  const [name, setName] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [mode, setMode] = useState<Combinator>("field");
  const [conditions, setConditions] = useState<Condition[]>([blank()]);
  const [pRealm, setPRealm] = useState("");
  const [pUser, setPUser] = useState("");
  const [pEmail, setPEmail] = useState("");
  const [pClaims, setPClaims] = useState("{}");
  const [preview, setPreview] = useState<MappingPreview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setMappings(await client.listRoleMappings());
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
  const setCondition = (i: number, patch: Partial<Condition>) =>
    setConditions((prev) => prev.map((c, n) => (n === i ? { ...c, ...patch } : c)));
  const canSave = name.trim() !== "" && conditions.every((c) => c.name.trim() !== "" && c.value.trim() !== "");
  const save = (e: FormEvent) => {
    e.preventDefault();
    if (!canSave) {
      setMsg({ tone: "error", text: "Enter a name and a value for every condition." });
      return;
    }
    const rules = buildRule(mode, conditions);
    void act(async () => {
      await client.createRoleMapping({ name: name.trim(), roles: [role], rules });
      setName("");
      setConditions([blank()]);
    }, `Mapping ${name.trim()} saved.`);
  };
  const runPreview = async (e: FormEvent) => {
    e.preventDefault();
    setPreview(null);
    setPreviewError(null);
    let claims: Record<string, unknown>;
    try {
      const parsed: unknown = JSON.parse(pClaims || "{}");
      if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("claims");
      claims = parsed as Record<string, unknown>;
    } catch {
      setPreviewError("Claims must be a JSON object.");
      return;
    }
    try {
      setPreview(await client.previewRoleMappings({ realm: pRealm, username: pUser, email: pEmail, claims }));
    } catch (err) {
      setPreviewError(describeError(err));
    }
  };

  return (
    <>
      <WriteNotice gate={gate} />
      {msg ? <StatusBanner tone={msg.tone}>{msg.text}</StatusBanner> : null}
      <Card title="Role mappings">
        <p>A mapping grants a role to a signed-in identity when its rule matches. The highest matching role applies.</p>
        <DataState status={status} message={status === "error" ? "Could not load role mappings." : "Loading role mappings"}>
          <Table
            caption="Role mappings"
            rows={mappings}
            rowKey={(m) => m.id}
            columns={[
              { key: "name", header: "Name", render: (m) => m.name },
              { key: "roles", header: "Role", render: (m) => m.roles.join(", ") },
              { key: "rule", header: "Rule", render: (m) => <code>{describeRule(m.rules)}</code> },
              { key: "enabled", header: "State", render: (m) => (m.enabled ? "Enabled" : "Disabled") },
              {
                key: "actions",
                header: "Actions",
                render: (m) => (
                  <>
                    <Button
                      aria-label={`${m.enabled ? "Disable" : "Enable"} mapping ${m.name}`}
                      disabled={!gate.allowed}
                      onClick={() => void act(() => client.updateRoleMapping(m.id, { enabled: !m.enabled }))}
                    >
                      {m.enabled ? "Disable" : "Enable"}
                    </Button>
                    <Button aria-label={`Delete mapping ${m.name}`} disabled={!gate.allowed} onClick={() => void act(() => client.deleteRoleMapping(m.id), `Mapping ${m.name} deleted.`)}>
                      Delete
                    </Button>
                  </>
                ),
              },
            ]}
          />
        </DataState>
      </Card>
      <Card title="Add a mapping">
        <form onSubmit={save} aria-label="Add mapping">
          <Field label="Mapping name">
            <input type="text" value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label="Role to grant">
            <select value={role} onChange={(e) => setRole(e.target.value as Role)}>
              {ROLES.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Match" hint="A rule can test one field, require all conditions, or accept any condition. Exclusions work only with all.">
            <select
              value={mode}
              onChange={(e) => {
                const next = e.target.value as Combinator;
                setMode(next);
                if (next === "field") setConditions((prev) => prev.slice(0, 1));
              }}
            >
              <option value="field">One condition</option>
              <option value="all">All conditions</option>
              <option value="any">Any condition</option>
            </select>
          </Field>
          {conditions.map((c, i) => (
            <fieldset key={i} className="dpe-secretref">
              <legend>{`Condition ${i + 1}`}</legend>
              {mode === "all" ? (
                <label>
                  <input type="checkbox" checked={c.negate} onChange={(e) => setCondition(i, { negate: e.target.checked })} /> {`Exclude condition ${i + 1}`}
                </label>
              ) : null}
              <Field label={`Field ${i + 1}`} hint="realm, username, email or claims.<name>">
                <input type="text" value={c.name} onChange={(e) => setCondition(i, { name: e.target.value })} />
              </Field>
              <Field label={`Operator ${i + 1}`}>
                <select value={c.operator} onChange={(e) => setCondition(i, { operator: e.target.value as Operator })}>
                  {OPERATORS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label={`Value ${i + 1}`} hint={c.operator === "in" || c.operator === "any_of" ? "Comma separated values." : undefined}>
                <input type="text" value={c.value} onChange={(e) => setCondition(i, { value: e.target.value })} />
              </Field>
              {mode !== "field" && conditions.length > 1 ? (
                <Button onClick={() => setConditions((prev) => prev.filter((_, n) => n !== i))}>{`Remove condition ${i + 1}`}</Button>
              ) : null}
            </fieldset>
          ))}
          {mode !== "field" ? <Button onClick={() => setConditions((prev) => [...prev, blank()])}>Add condition</Button> : null}
          <Button type="submit" variant="primary" disabled={!gate.allowed}>
            Save mapping
          </Button>
        </form>
      </Card>
      <Card title="Preview a mapping">
        <form onSubmit={runPreview} aria-label="Preview mapping">
          <Field label="Preview realm">
            <input type="text" value={pRealm} onChange={(e) => setPRealm(e.target.value)} />
          </Field>
          <Field label="Preview username">
            <input type="text" value={pUser} onChange={(e) => setPUser(e.target.value)} />
          </Field>
          <Field label="Preview email">
            <input type="text" value={pEmail} onChange={(e) => setPEmail(e.target.value)} />
          </Field>
          <Field label="Preview claims (JSON)">
            <textarea rows={3} value={pClaims} onChange={(e) => setPClaims(e.target.value)} />
          </Field>
          <Button type="submit">Preview</Button>
        </form>
        {previewError ? <StatusBanner tone="error">{previewError}</StatusBanner> : null}
        {preview ? (
          <div role="status" aria-label="Preview result">
            <p>{preview.role ? `Resulting role: ${preview.role}` : "No role: this identity would be denied."}</p>
            <p>{preview.matched.length ? `Matched: ${preview.matched.join(", ")}` : "No mapping matched."}</p>
          </div>
        ) : null}
      </Card>
    </>
  );
}
