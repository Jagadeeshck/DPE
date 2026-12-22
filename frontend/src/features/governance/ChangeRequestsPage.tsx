import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useClient } from "../../api/client";
import type { ChangeRequest } from "../../api/types";
import { Badge, DataState, Table } from "../../design";
import type { DataStatus } from "../../design";
export default function ChangeRequestsPage() {
  const client = useClient();
  const [rows, setRows] = useState<ChangeRequest[]>([]);
  const [status, setStatus] = useState<DataStatus>("loading");
  useEffect(() => {
    client
      .listChangeRequests()
      .then((r) => {
        setRows(r);
        setStatus(r.length ? "ready" : "empty");
      })
      .catch(() => setStatus("error"));
  }, [client]);
  return (
    <DataState status={status} message={status === "empty" ? "No change requests yet." : undefined}>
      <Table
        caption="Change requests"
        rows={rows}
        rowKey={(r) => r.id}
        columns={[
          { key: "id", header: "Change request", render: (r) => <Link to={`/governance/change-requests/${r.id}`}>{r.id}</Link> },
          { key: "env", header: "Environment", render: (r) => r.environment_id },
          { key: "kind", header: "Kind", render: (r) => (r.kind === "break_glass" ? <Badge tone="info">break-glass</Badge> : "standard") },
          { key: "state", header: "State", render: (r) => r.state },
          { key: "ticket", header: "Ticket", render: (r) => r.ticket_ref ?? "none" },
        ]}
      />
    </DataState>
  );
}
