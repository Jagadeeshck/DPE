import { useCallback, useEffect, useState } from "react";
import { useClient } from "../../api/client";
import { describeError } from "../../api/errors";
import type { AccessGrant } from "../../api/types";
import { useWriteGate, WriteNotice } from "../../auth/useWriteGate";
import { Badge, Button, DataState, Dialog, StatusBanner, Table } from "../../design";
import type { DataStatus } from "../../design";
function scopeText(g: AccessGrant): string {
  return Object.entries(g.granted_scope ?? {}).map(([k, v]) => `${k}: ${String(v)}`).join(", ") || "none";
}
/** Shared by the grants and review task views. `reviewOnly` shows grants in state review_due. */
export function GrantsTable({ reviewOnly }: { reviewOnly: boolean }) {
  const client = useClient();
  const gate = useWriteGate("approver");
  const [status, setStatus] = useState<DataStatus>("loading");
  const [grants, setGrants] = useState<AccessGrant[]>([]);
  const [confirm, setConfirm] = useState<AccessGrant | null>(null);
  const [msg, setMsg] = useState<{ tone: "info" | "error"; text: string } | null>(null);
  const load = useCallback(async () => {
    try {
      const all = await client.listAccessGrants();
      const shown = reviewOnly ? all.filter((g) => g.state === "review_due") : all;
      setGrants(shown);
      setStatus(shown.length ? "ready" : "empty");
    } catch {
      setStatus("error");
    }
  }, [client, reviewOnly]);
  useEffect(() => {
    void load();
  }, [load]);
  const revoke = async (g: AccessGrant) => {
    setConfirm(null);
    setMsg(null);
    try {
      await client.revokeAccessRequest(g.request_id);
      setMsg({ tone: "info", text: `Grant ${g.id} revoked.` });
      await load();
    } catch (e) {
      setMsg({ tone: "error", text: describeError(e) });
    }
  };
  const empty = reviewOnly ? "No grants are waiting for review." : "No grants yet.";
  return (
    <>
      <WriteNotice gate={gate} />
      {msg ? <StatusBanner tone={msg.tone}>{msg.text}</StatusBanner> : null}
      <DataState status={status} message={status === "empty" ? empty : undefined}>
        <Table
          caption={reviewOnly ? "Grants due for review" : "Access grants"}
          rows={grants}
          rowKey={(g) => g.id}
          columns={[
            { key: "id", header: "Grant", render: (g) => g.id },
            { key: "p", header: "Platform", render: (g) => g.platform_id },
            { key: "m", header: "Mode", render: (g) => g.granted_mode ?? "unknown" },
            { key: "sc", header: "Scope", render: scopeText },
            { key: "st", header: "State", render: (g) => <Badge>{g.state.replace(/_/g, " ")}</Badge> },
            { key: "ex", header: "Expires", render: (g) => g.expires_at ?? "no data" },
            {
              key: "rv",
              header: "Next review",
              render: (g) => (
                <>
                  {g.next_review_at ?? "no data"} {g.state === "review_due" ? <Badge tone="info">review due</Badge> : null}
                </>
              ),
            },
            {
              key: "act",
              header: "Action",
              render: (g) =>
                g.state === "active" || g.state === "review_due" ? (
                  <Button disabled={!gate.allowed} onClick={() => setConfirm(g)}>{`Revoke ${g.id}`}</Button>
                ) : (
                  "none"
                ),
            },
          ]}
        />
      </DataState>
      {confirm ? (
        <Dialog title={`Revoke grant ${confirm.id}?`} onClose={() => setConfirm(null)}>
          <p>The tenant loses access to {confirm.platform_id} right away. This cannot be undone.</p>
          <Button variant="primary" onClick={() => revoke(confirm)}>
            Confirm revoke
          </Button>
        </Dialog>
      ) : null}
    </>
  );
}
export default function GrantsPage() {
  return <GrantsTable reviewOnly={false} />;
}
