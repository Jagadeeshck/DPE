import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { useClient } from "../../api/client";
import { describeError } from "../../api/errors";
import type { AccessRequest } from "../../api/types";
import { useSession } from "../../auth/SessionProvider";
import { useWriteGate, WriteNotice } from "../../auth/useWriteGate";
import { Badge, Button, Card, DataState, Field, StatusBanner } from "../../design";
import type { DataStatus } from "../../design";
import { PlanPreview } from "./PlanPreview";
import { stateLabel } from "./RequestsPage";
const TIMELINE = ["submitted", "policy_checked", "pending_approval", "approved", "granting", "active"] as const;
function timelineIndex(state: string): number {
  if (state === "review_due" || state === "expired" || state === "revoked") return TIMELINE.length - 1;
  const i = TIMELINE.indexOf(state as (typeof TIMELINE)[number]);
  return i >= 0 ? i : 2;
}
export default function RequestDetailPage() {
  const { id = "" } = useParams();
  const client = useClient();
  const { hasRole } = useSession();
  const gate = useWriteGate("approver");
  const [status, setStatus] = useState<DataStatus>("loading");
  const [req, setReq] = useState<AccessRequest | null>(null);
  const [comment, setComment] = useState("");
  const [msg, setMsg] = useState<{ tone: "info" | "error"; text: string } | null>(null);
  const load = useCallback(async () => {
    try {
      setReq(await client.getAccessRequest(id));
      setStatus("ready");
    } catch {
      setStatus("error");
    }
  }, [client, id]);
  useEffect(() => {
    void load();
  }, [load]);
  const decide = async (approve: boolean) => {
    setMsg(null);
    try {
      const next = approve ? await client.approveAccessRequest(id, comment || undefined) : await client.rejectAccessRequest(id, comment || undefined);
      setReq(next);
      setComment("");
      setMsg({ tone: "info", text: `Request ${id} ${approve ? "approval recorded" : "rejected"}.` });
    } catch (e) {
      setMsg({ tone: "error", text: describeError(e) });
    }
  };
  const canDecide = hasRole("approver");
  return (
    <DataState status={status} message={status === "error" ? "Could not load this request." : undefined}>
      {req ? (
        <>
          <h2>{`Request ${req.id}`}</h2>
          {msg ? <StatusBanner tone={msg.tone}>{msg.text}</StatusBanner> : null}
          <Card title="Summary">
            <dl className="dpe-kv">
              <dt>Platform</dt>
              <dd>{req.platform_id}</dd>
              <dt>Mode</dt>
              <dd>{req.access_mode}</dd>
              <dt>Scope</dt>
              <dd>{Object.entries(req.scope).map(([k, v]) => `${k}: ${String(v)}`).join(", ") || "none"}</dd>
              <dt>Duration</dt>
              <dd>{req.duration}</dd>
              <dt>Requested by</dt>
              <dd>{req.requested_by}</dd>
              <dt>Justification</dt>
              <dd>{req.justification}</dd>
              <dt>State</dt>
              <dd>{stateLabel(req.state)}</dd>
            </dl>
          </Card>
          <Card title="Timeline">
            <ol aria-label="Request timeline">
              {TIMELINE.map((s, i) => {
                const reached = i <= timelineIndex(req.state) && req.state !== "rejected";
                return (
                  <li key={s}>
                    {`${stateLabel(s)}: ${reached ? "reached" : "not reached"}`}
                  </li>
                );
              })}
            </ol>
            {["rejected", "failed", "expired", "revoked", "review_due"].includes(req.state) ? (
              <p>
                <Badge>{stateLabel(req.state)}</Badge>
              </p>
            ) : null}
          </Card>
          <Card title="Policy results">
            {req.policy_results?.length ? (
              <ul>
                {req.policy_results.map((p) => (
                  <li key={p.rule_id}>
                    {`${p.rule_id}: ${p.passed ? "passed" : "failed"}${p.message ? `. ${p.message}` : ""}${p.remediation ? ` Fix: ${p.remediation}` : ""}`}
                  </li>
                ))}
              </ul>
            ) : (
              <p>no data</p>
            )}
          </Card>
          <Card title="Approvals">
            {req.approvals?.length ? (
              <ul>
                {req.approvals.map((a, i) => (
                  <li key={i}>
                    {`${a.kind === "data_owner" ? "Data owner" : "Tenant approver"} ${a.approver ?? "unknown"}: ${a.decision ?? "pending"}${a.comment ? `. ${a.comment}` : ""}`}
                  </li>
                ))}
              </ul>
            ) : (
              <p>No decisions yet.</p>
            )}
            {req.access_mode === "write" ? <p>Write access: data owner approval may be required.</p> : null}
          </Card>
          <PlanPreview statements={req.plan_preview ?? undefined} />
          {canDecide && req.state === "pending_approval" ? (
            <Card title="Decision">
              <WriteNotice gate={gate} />
              <Field label="Comment">
                <textarea rows={2} value={comment} disabled={!gate.allowed} onChange={(e) => setComment(e.target.value)} />
              </Field>
              <div className="dpe-actions">
                <Button variant="primary" disabled={!gate.allowed} onClick={() => decide(true)}>
                  Approve request
                </Button>
                <Button disabled={!gate.allowed} onClick={() => decide(false)}>
                  Reject request
                </Button>
              </div>
            </Card>
          ) : null}
        </>
      ) : null}
    </DataState>
  );
}
