import { useCallback } from "react";
import { useClient } from "../../api/client";
import type { DeliveryRun } from "../../api/types";
import { useRefreshInterval } from "../../auth/useRefreshInterval";
import { DataState, Table } from "../../design";
import { useCardData } from "../home/useCardData";
export default function PipelinesPage() {
  const client = useClient();
  const interval = useRefreshInterval();
  const runs = useCardData<DeliveryRun[]>(
    useCallback(() => client.listDeliveryRuns(), [client]),
    (v) => (v.length ? "ready" : "no-data"),
    interval,
  );
  const latest = new Map<string, DeliveryRun>();
  for (const r of runs.data ?? []) {
    const prev = latest.get(r.pipeline);
    if (!prev || prev.started_at <= r.started_at) latest.set(r.pipeline, r);
  }
  return (
    <>
      <h2>Pipelines</h2>
      <DataState status={runs.status} message={runs.status === "no-data" ? "no data: no pipeline runs." : undefined}>
        <Table
          caption="Latest run per pipeline"
          columns={[
            { key: "p", header: "Pipeline", render: (r) => r.pipeline },
            { key: "s", header: "Status", render: (r) => r.status },
            { key: "t", header: "Started", render: (r) => r.started_at },
          ]}
          rows={[...latest.values()]}
          rowKey={(r) => r.pipeline}
        />
      </DataState>
    </>
  );
}
