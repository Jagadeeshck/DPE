import { useCallback } from "react";
import { useClient } from "../../api/client";
import { Table } from "../../design";
import { GatewayView, useGatewayData } from "./gateway";
import { useTimeRange } from "./TimeRangeProvider";
export default function StreamsPage() {
  const client = useClient();
  const { getRange } = useTimeRange();
  const state = useGatewayData(useCallback(() => client.getStreams(getRange()), [client, getRange]));
  return (
    <>
      <h2>Streams</h2>
      <GatewayView state={state} isEmpty={(d) => d.length === 0} emptyMessage="no data: no streams observed in this range.">
        {(rows) => (
          <Table
            caption="Stream lag and throughput"
            columns={[
              { key: "stream", header: "Stream", render: (s) => s.stream },
              { key: "lag", header: "Lag", render: (s) => s.lag ?? "no data" },
              { key: "tp", header: "Throughput per second", render: (s) => s.throughput_per_s ?? "no data" },
              { key: "ev", header: "Evidence", render: (s) => `source ${s.source}, observed ${s.observed_at}` },
            ]}
            rows={rows}
            rowKey={(s) => `${s.resource_id}-${s.stream}`}
          />
        )}
      </GatewayView>
    </>
  );
}
