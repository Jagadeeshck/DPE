import { useCallback } from "react";
import { useClient } from "../../api/client";
import { Table } from "../../design";
import { GatewayView, useGatewayData } from "./gateway";
import { useTimeRange } from "./TimeRangeProvider";
export default function QualityPage() {
  const client = useClient();
  const { getRange } = useTimeRange();
  const state = useGatewayData(useCallback(() => client.getQuality(getRange()), [client, getRange]));
  return (
    <>
      <h2>Data quality</h2>
      <GatewayView state={state} isEmpty={(d) => d.length === 0} emptyMessage="no data: no quality checks ran in this range.">
        {(rows) => (
          <Table
            caption="Data quality checks"
            columns={[
              { key: "rule", header: "Rule", render: (q) => q.rule },
              { key: "res", header: "Resource", render: (q) => q.resource_id },
              { key: "status", header: "Result", render: (q) => (q.status === "pass" ? "Passed" : "Failed") },
              { key: "ev", header: "Evidence", render: (q) => `source ${q.source}, observed ${q.observed_at}` },
            ]}
            rows={rows}
            rowKey={(q) => q.id}
          />
        )}
      </GatewayView>
    </>
  );
}
