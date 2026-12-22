import { useCallback, useEffect, useState } from "react";
import { useClient } from "../../api/client";
import type { DeploymentRun, RunLog } from "../../api/types";
import { useRefreshInterval } from "../../auth/useRefreshInterval";
import { useLiveRefresh } from "../../design";
import type { DataStatus } from "../../design";
export const TERMINAL = ["applied", "failed", "cancelled", "rejected", "interrupted", "needs_review"];
export interface RunView {
  status: DataStatus;
  run: DeploymentRun | null;
  logs: RunLog[];
}
/** Loads a run and its logs, then refreshes on the tenant interval until the run is terminal. */
export function useRun(runId: string | null | undefined): RunView {
  const client = useClient();
  const interval = useRefreshInterval();
  const [view, setView] = useState<RunView>({ status: runId ? "loading" : "empty", run: null, logs: [] });
  const load = useCallback(async () => {
    if (!runId) return;
    try {
      const [run, logs] = await Promise.all([client.getDeployment(runId), client.getDeploymentLogs(runId)]);
      setView({ status: "ready", run, logs });
    } catch {
      setView((v) => ({ ...v, status: "error" }));
    }
  }, [client, runId]);
  useEffect(() => {
    setView({ status: runId ? "loading" : "empty", run: null, logs: [] });
    void load();
  }, [runId, load]);
  const settled = view.run ? TERMINAL.includes(view.run.status) : false;
  useLiveRefresh(() => {
    if (!settled) void load();
  }, interval);
  return view;
}
