import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, useClient } from "../../api/client";
import type { DeploymentRun, SecurityFinding } from "../../api/types";
import { useWritable } from "../../auth/SessionProvider";
import { Button, Card, DataState, Field, StatusBanner } from "../../design";
import type { DataStatus } from "../../design";
import { PlanDetails } from "../runs/PlanDetails";
export default function ApprovalsPage() {
  const client = useClient();
  const writable = useWritable();
  const [runs, setRuns] = useState<DeploymentRun[]>([]);
  const [status, setStatus] = useState<DataStatus>("loading");
  const [findings, setFindings] = useState<SecurityFinding[] | null>(null);
  const [comment, setComment] = useState("");
  const [message, setMessage] = useState<{ tone: "info" | "error"; text: string } | null>(null);
  const load = useCallback(async () => {
    try {
      const [all, f] = await Promise.all([client.listDeployments(), client.listSecurityFindings()]);
      const pending = all.filter((r) => r.status === "planned" || r.status === "policy_checked");
      setRuns(pending);
      setFindings(f);
      setStatus(pending.length ? "ready" : "empty");
    } catch {
      setStatus("error");
    }
  }, [client]);
  useEffect(() => {
    void load();
  }, [load]);
  const decide = async (run: DeploymentRun, approve: boolean) => {
    setMessage(null);
    try {
      if (approve) await client.approveDeployment(run.id, comment || undefined);
      else await client.rejectDeployment(run.id, comment || undefined);
      setMessage({ tone: "info", text: `Run ${run.id} ${approve ? "approved" : "rejected"}.` });
      setComment("");
      await load();
    } catch (e) {
      const text =
        e instanceof ApiError && e.code === "separation_of_duties"
          ? `Separation of duties: you requested run ${run.id}, so another approver must decide.`
          : e instanceof ApiError
            ? `${e.code}: ${e.message}`
            : "Request failed.";
      setMessage({ tone: "error", text });
    }
  };
  return (
    <>
      <h1>Approvals</h1>
      {message ? <StatusBanner tone={message.tone}>{message.text}</StatusBanner> : null}
      <DataState status={status} message={status === "empty" ? "Nothing is waiting for approval." : undefined}>
        {runs.map((run) => (
          <Card key={run.id} title={`Run ${run.id}`}>
            <p>
              Requested by {run.requested_by ?? "unknown"}, blueprint version {run.blueprint_version}.{" "}
              <Link to={`/runs/${run.id}`}>Open run</Link>
            </p>
            <PlanDetails run={run} findings={findings} />
            <Field label={`Comment for ${run.id}`}>
              <textarea value={comment} onChange={(e) => setComment(e.target.value)} rows={2} />
            </Field>
            <div className="dpe-actions">
              <Button variant="primary" disabled={!writable} onClick={() => decide(run, true)}>
                {`Approve ${run.id}`}
              </Button>
              <Button disabled={!writable} onClick={() => decide(run, false)}>
                {`Reject ${run.id}`}
              </Button>
            </div>
          </Card>
        ))}
      </DataState>
    </>
  );
}
