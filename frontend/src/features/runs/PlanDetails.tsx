import type { CostEstimate, DeploymentRun, PlanSummary, SecurityFinding } from "../../api/types";
import { DataState, Table } from "../../design";
export const planSummaryOf = (run: DeploymentRun | null): PlanSummary | undefined =>
  run?.outputs?.plan_summary as PlanSummary | undefined;
export const costOf = (run: DeploymentRun | null): CostEstimate | undefined =>
  run?.outputs?.cost_estimate as CostEstimate | undefined;
export const blockingFailures = (run: DeploymentRun | null) =>
  (run?.policy_results ?? []).filter((p) => !p.passed && p.severity === "blocking");
/** Plan summary, policy results, cost estimate and security findings for a planned run. */
export function PlanDetails({ run, findings }: { run: DeploymentRun | null; findings: SecurityFinding[] | null }) {
  const summary = planSummaryOf(run);
  const cost = costOf(run);
  const policies = run?.policy_results;
  const blocking = blockingFailures(run);
  return (
    <div>
      <h3>Plan summary</h3>
      <DataState status={summary ? "ready" : "loading"} message="Waiting for the plan">
        <p>
          {summary?.add} to add, {summary?.change} to change, {summary?.destroy} to destroy
        </p>
      </DataState>
      <h3>Policy results</h3>
      <DataState status={policies ? "ready" : "loading"} message="Waiting for policy results">
        {blocking.length > 0 ? (
          <div role="alert">
            Blocking policy failures:
            <ul>
              {blocking.map((p) => (
                <li key={p.rule_id}>
                  {p.rule_id}: {p.message ?? "failed"}. Remediation: {p.remediation ?? "none given"}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        <Table
          caption="Policy results"
          rows={policies ?? []}
          rowKey={(p) => p.rule_id}
          columns={[
            { key: "rule", header: "Rule", render: (p) => p.rule_id },
            { key: "severity", header: "Severity", render: (p) => p.severity },
            { key: "result", header: "Result", render: (p) => (p.passed ? "Passed" : "Failed") },
          ]}
        />
      </DataState>
      <h3>Cost estimate</h3>
      <DataState status={cost ? "ready" : "loading"} message="Waiting for the cost estimate">
        <p>
          {cost?.monthly} {cost?.currency} per month
        </p>
      </DataState>
      <h3>Security findings</h3>
      <DataState
        status={findings === null ? "loading" : findings.length ? "ready" : "empty"}
        message={findings === null ? "Waiting for security findings" : "No security findings."}
      >
        <ul>
          {(findings ?? []).map((f) => (
            <li key={f.id}>
              {f.severity}: {f.title}
            </li>
          ))}
        </ul>
      </DataState>
    </div>
  );
}
