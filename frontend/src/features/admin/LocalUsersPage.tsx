import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";
import { useClient } from "../../api/client";
import { describeError } from "../../api/errors";
import type { LocalUser, Role } from "../../api/types";
import { useWriteGate, WriteNotice } from "../../auth/useWriteGate";
import { Button, Card, DataState, Field, StatusBanner, Table } from "../../design";
import type { DataStatus } from "../../design";
import MfaEnrolPanel from "./MfaEnrolPanel";

const ROLES: Role[] = ["viewer", "builder", "approver", "admin"];

export default function LocalUsersPage() {
  const client = useClient();
  const gate = useWriteGate("admin");
  const [status, setStatus] = useState<DataStatus>("loading");
  const [users, setUsers] = useState<LocalUser[]>([]);
  const [msg, setMsg] = useState<{ tone: "info" | "error"; text: string } | null>(null);
  const [oneTime, setOneTime] = useState<{ username: string; password: string } | null>(null);
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("viewer");

  const load = useCallback(async () => {
    try {
      setUsers(await client.listLocalUsers());
      setStatus("ready");
    } catch {
      setStatus("error");
    }
  }, [client]);
  useEffect(() => {
    void load();
  }, [load]);

  const act = async (fn: () => Promise<{ one_time_password?: string } | unknown>, who: string, done: string) => {
    setMsg(null);
    setOneTime(null);
    try {
      const result = (await fn()) as { one_time_password?: string } | undefined;
      if (result && typeof result === "object" && result.one_time_password) {
        // Shown once. It is not kept after the next action.
        setOneTime({ username: who, password: result.one_time_password });
      }
      setMsg({ tone: "info", text: done });
      await load();
    } catch (e) {
      setMsg({ tone: "error", text: describeError(e) });
    }
  };
  const create = (e: FormEvent) => {
    e.preventDefault();
    if (!username.trim()) {
      setMsg({ tone: "error", text: "Enter a username." });
      return;
    }
    const who = username.trim();
    void act(async () => {
      const created = await client.createLocalUser({ username: who, email: email.trim(), role });
      setUsername("");
      setEmail("");
      return created;
    }, who, `User ${who} created. They must change the password at first sign-in.`);
  };

  return (
    <>
      <WriteNotice gate={gate} />
      {msg ? <StatusBanner tone={msg.tone}>{msg.text}</StatusBanner> : null}
      {oneTime ? (
        <StatusBanner tone="warning">
          {`One-time password for ${oneTime.username}: `}
          <code>{oneTime.password}</code>
          {". Share it through a secure channel. It is not shown again."}
        </StatusBanner>
      ) : null}
      <Card title="Local users">
        <p>Local accounts sign in with a password in the DPE login. Their role comes from a role mapping that DPE maintains for them.</p>
        <DataState status={status} message={status === "error" ? "Could not load users." : "Loading users"}>
          <Table
            caption="Local users"
            rows={users}
            rowKey={(u) => u.id}
            columns={[
              { key: "username", header: "Username", render: (u) => u.username },
              { key: "email", header: "Email", render: (u) => u.email },
              { key: "role", header: "Role", render: (u) => u.role ?? "none" },
              { key: "status", header: "Status", render: (u) => `${u.status}${u.locked ? ", locked" : ""}` },
              { key: "mfa", header: "MFA", render: (u) => (u.mfa_enrolled ? "Enrolled" : "Not enrolled") },
              {
                key: "actions",
                header: "Actions",
                render: (u) => (
                  <>
                    {u.status === "active" ? (
                      <Button aria-label={`Disable ${u.username}`} disabled={!gate.allowed} onClick={() => void act(() => client.updateLocalUser(u.id, { status: "disabled" }), u.username, `User ${u.username} disabled.`)}>
                        Disable
                      </Button>
                    ) : (
                      <Button aria-label={`Enable ${u.username}`} disabled={!gate.allowed} onClick={() => void act(() => client.updateLocalUser(u.id, { status: "active" }), u.username, `User ${u.username} enabled.`)}>
                        Enable
                      </Button>
                    )}
                    <Button aria-label={`Unlock ${u.username}`} disabled={!gate.allowed || !u.locked} onClick={() => void act(() => client.unlockLocalUser(u.id), u.username, `User ${u.username} unlocked.`)}>
                      Unlock
                    </Button>
                    <Button aria-label={`Force password reset for ${u.username}`} disabled={!gate.allowed} onClick={() => void act(() => client.updateLocalUser(u.id, { reset_password: true }), u.username, `Password reset for ${u.username}.`)}>
                      Force reset
                    </Button>
                  </>
                ),
              },
            ]}
          />
        </DataState>
      </Card>
      <Card title="Create a local user">
        <form onSubmit={create} aria-label="Create local user">
          <Field label="Username">
            <input type="text" autoComplete="off" value={username} onChange={(e) => setUsername(e.target.value)} />
          </Field>
          <Field label="Email">
            <input type="email" autoComplete="off" value={email} onChange={(e) => setEmail(e.target.value)} />
          </Field>
          <Field label="Role">
            <select value={role} onChange={(e) => setRole(e.target.value as Role)}>
              {ROLES.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
          </Field>
          <Button type="submit" variant="primary" disabled={!gate.allowed}>
            Create user
          </Button>
        </form>
      </Card>
      <MfaEnrolPanel />
    </>
  );
}
