import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useClient } from "../../api/client";
import type { Blueprint, BlueprintInput, SecurityFinding } from "../../api/types";
import { useWritable } from "../../auth/SessionProvider";
import { Button, DataState, StatusBanner } from "../../design";
import { PlanDetails, blockingFailures, costOf, planSummaryOf } from "../runs/PlanDetails";
import { RunPanel } from "../runs/RunPanel";
import { useRun } from "../runs/useRun";
export function ReviewStep({
  blueprint,
  preview,
  runId,
}: {
  blueprint: Blueprint | null;
  preview: BlueprintInput;
  runId: string;
}) {
  const client = useClient();
  const writable = useWritable();
  const view = useRun(runId || null);
  const [findings, setFindings] = useState<SecurityFinding[] | null>(null);
  const [requested, setRequested] = useState(false);
  useEffect(() => {
    if (!runId) return;
    let cancelled = false;
    client
      .listSecurityFindings()
      .then((f) => !cancelled && setFindings(f))
      .catch(() => !cancelled && setFindings(null));
    return () => {
      cancelled = true;
    };
  }, [client, runId]);
  const run = view.run;
  const blocking = blockingFailures(run);
  const loaded = Boolean(blueprint && planSummaryOf(run) && run?.policy_results && costOf(run) && findings !== null);
  const canRequest = loaded && blocking.length === 0 && writable && !requested;
  return (
    <div>
      <h2>Review</h2>
      {!runId ? <StatusBanner tone="info">Create a plan in the previous step to review it.</StatusBanner> : null}
      <h3>Blueprint</h3>
      <pre className="dpe-log" tabIndex={0} aria-label="Blueprint JSON">
        {JSON.stringify(blueprint ?? preview, null, 2)}
      </pre>
      <DataState status={runId ? "ready" : "empty"} message="No plan yet.">
        <PlanDetails run={run} findings={findings} />
        <RunPanel view={view} />
      </DataState>
      {!loaded && runId ? (
        <p className="dpe-field__hint">Request approval unlocks when the blueprint, plan, policy, cost and security results are loaded.</p>
      ) : null}
      <Button variant="primary" disabled={!canRequest} onClick={() => setRequested(true)}>
        Request approval
      </Button>
      {requested ? (
        <StatusBanner tone="info">
          Approval requested. Approvers can decide run {runId} under <Link to="/approvals">Approvals</Link>.
        </StatusBanner>
      ) : null}
    </div>
  );
}
