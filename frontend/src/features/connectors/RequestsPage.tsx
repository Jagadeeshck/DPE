import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useClient } from "../../api/client";
import type { AccessRequest } from "../../api/types";
import { Badge, DataState, Table } from "../../design";
import type { DataStatus } from "../../design";
export const stateLabel = (s: string) => s.replace(/_/g, " ");
export default function RequestsPage() {
  const client = useClient();
  const [status, setStatus] = useState<DataStatus>("loading");
  const [rows, setRows] = useState<AccessRequest[]>([]);
  useEffect(() => {
    client
      .listAccessRequests()
      .then((r) => {
        setRows(r);
        setStatus(r.length ? "ready" : "empty");
      })
      .catch(() => setStatus("error"));
  }, [client]);
  return (
    <DataState status={status} message={status === "empty" ? "No access requests yet." : undefined}>
      <Table
        caption="Access requests"
        rows={rows}
        rowKey={(r) => r.id}
        columns={[
          { key: "id", header: "Request", render: (r) => <Link to={`/connectors/requests/${r.id}`}>{r.id}</Link> },
          { key: "p", header: "Platform", render: (r) => r.platform_id },
          { key: "m", header: "Mode", render: (r) => r.access_mode },
          { key: "s", header: "State", render: (r) => <Badge>{stateLabel(r.state)}</Badge> },
          { key: "by", header: "Requested by", render: (r) => r.requested_by },
        ]}
      />
    </DataState>
  );
}
