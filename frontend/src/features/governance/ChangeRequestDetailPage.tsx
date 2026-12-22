import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { useClient } from "../../api/client";
import { ApiError } from "../../api/client";
import { describeError } from "../../api/errors";
import type { ChangeRequest, EvidenceBundle } from "../../api/types";
import { useWriteGate, WriteNotice } from "../../auth/useWriteGate";
import { Button, Card, DataState, Dialog, Field, StatusBanner } from "../../design";
import type { DataStatus } from "../../design";
export const UNMET_TEXT: Record<string, string> = {
  predecessor: "The previous environment in the promotion path is not applied yet. Apply it first.",
  approvals: "More approvals are needed. Ask distinct approvers to approve the plan.",
  window: "The current time is outside the allowed change window. Wait for the next window.",
  freeze: "A change freeze is active for this environment. Wait for it to end or use break-glass.",
  ticket: "A valid change ticket is required. Create a ServiceNow ticket or attach an existing ticket number.",
  policy: "A blocking policy failed. Fix the plan and create a new one.",
};
function BreakGlassDialog({ onClose, onConfirm }: { onClose: () => void; onConfirm: (reason: string) => Promise<void> }) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | undefined>();
  const submit = async () => {
    if (!reason.trim()) {
      setError("A reason is required for break-glass.");
      return;
    }
    setError(undefined);
    await onConfirm(reason.trim());
  };
  return (
    <Dialog title="Break-glass change" onClose={onClose}>
      <p>Break-glass skips the normal approval gates for an emergency. The action and your reason are written to the audit log.</p>
      <Field label="Reason" error={error}>
        <textarea rows={3} value={reason} onChange={(e) => setReason(e.target.value)} />
      </Field>
      <Button variant="primary" onClick={submit}>
        Confirm break-glass
      </Button>
    </Dialog>
  );
}
export default function ChangeRequestDetailPage() {
  const { id = "" } = useParams();
  const client = useClient();
  const gate = useWriteGate("approver");
  const [cr, setCr] = useState<ChangeRequest | null>(null);
  const [evidence, setEvidence] = useState<EvidenceBundle | null | undefined>(undefined);
  const [status, setStatus] = useState<DataStatus>("loading");
  const [msg, setMsg] = useState<{ tone: "info" | "error"; text: string } | null>(null);
  const [ticketRef, setTicketRef] = useState("");
  const [bg, setBg] = useState(false);
  const load = useCallback(async () => {
    try {
      setCr(await client.getChangeRequest(id));
      setStatus("ready");
    } catch (e) {
      setStatus(e instanceof ApiError && e.status === 404 ? "empty" : "error");
      return;
    }
    setEvidence(await client.getEvidence(id).catch(() => null));
  }, [client, id]);
  useEffect(() => {
    void load();
  }, [load]);
  const run = async (action: () => Promise<string>) => {
    setMsg(null);
    try {
      setMsg({ tone: "info", text: await action() });
      await load();
    } catch (e) {
      setMsg({ tone: "error", text: describeError(e) });
    }
  };
  const download = () =>
    run(async () => {
      const pkg = await client.getImplementationPackage(id).catch(async (e: unknown) => {
        if (e instanceof ApiError && e.status === 404) return client.buildImplementationPackage(id);
        throw e;
      });
      const url = URL.createObjectURL(new Blob([JSON.stringify(pkg, null, 2)], { type: "application/json" }));
      const a = document.createElement("a");
      a.href = url;
      a.download = `dpe-package-${pkg.change_request_id}-v${pkg.version}.json`;
      a.click();
      URL.revokeObjectURL(url);
      return `Package ${a.download} downloaded.`;
    });
  const createTicket = () =>
    run(async () => {
      const next = await client.createChangeTicket(id, ticketRef.trim() || undefined);
      setTicketRef("");
      return `Ticket ${next.ticket_ref ?? "created"} is linked to ${id}.`;
    });
  const breakGlass = async (reason: string) => {
    setBg(false);
    await run(async () => {
      await client.breakGlass(id, reason);
      return `Break-glass recorded for ${id} and written to the audit log.`;
    });
  };
  return (
    <DataState status={status} message={status === "empty" ? "Change request not found." : undefined}>
      {cr ? (
        <>
          <h2>{`Change request ${cr.id}`}</h2>
          <WriteNotice gate={gate} />
          {msg ? <StatusBanner tone={msg.tone}>{msg.text}</StatusBanner> : null}
          <Card title="Summary">
            <dl>
              <dt>Environment</dt>
              <dd>{cr.environment_id}</dd>
              <dt>Kind</dt>
              <dd>{cr.kind === "break_glass" ? "break-glass" : "standard"}</dd>
              <dt>State</dt>
              <dd>{cr.state}</dd>
              <dt>Blueprint version</dt>
              <dd>{cr.blueprint_version ?? "unknown"}</dd>
              <dt>ServiceNow ticket</dt>
              <dd>{cr.ticket_ref ?? "No ticket yet"}</dd>
              {cr.reason ? (
                <>
                  <dt>Break-glass reason</dt>
                  <dd>{cr.reason}</dd>
                </>
              ) : null}
            </dl>
            <h3>Unmet conditions</h3>
            {cr.unmet_conditions?.length ? (
              <ul>
                {cr.unmet_conditions.map((c) => (
                  <li key={c}>{`${c}: ${UNMET_TEXT[c] ?? "Not met."}`}</li>
                ))}
              </ul>
            ) : (
              <p>None.</p>
            )}
          </Card>
          <Card title="Evidence bundle">
            <DataState status={evidence === undefined ? "loading" : evidence ? "ready" : "no-data"} message={evidence === null ? "no data: evidence is not available yet." : undefined}>
              {evidence ? (
                <>
                  <p>{`Checksum: ${evidence.checksum}`}</p>
                  <pre tabIndex={0} aria-label="Evidence content" className="dpe-pre">{JSON.stringify(evidence.content, null, 2)}</pre>
                  {evidence.notice ? <p>{evidence.notice}</p> : null}
                </>
              ) : null}
            </DataState>
          </Card>
          <Card title="Actions">
            <div className="dpe-actions">
              <Button disabled={!gate.allowed} onClick={download}>
                Download implementation package
              </Button>
            </div>
            <Field label="Existing ticket number (optional)" hint="Leave empty to create a new ServiceNow ticket.">
              <input type="text" value={ticketRef} disabled={!gate.allowed} onChange={(e) => setTicketRef(e.target.value)} />
            </Field>
            <div className="dpe-actions">
              <Button variant="primary" disabled={!gate.allowed} onClick={createTicket}>
                Create or attach ServiceNow ticket
              </Button>
              <Button disabled={!gate.allowed} onClick={() => setBg(true)}>
                Break-glass
              </Button>
            </div>
          </Card>
          {bg ? <BreakGlassDialog onClose={() => setBg(false)} onConfirm={breakGlass} /> : null}
        </>
      ) : null}
    </DataState>
  );
}
