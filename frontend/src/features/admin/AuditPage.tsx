import { useEffect, useState } from "react";
import { useClient } from "../../api/client";
import type { AuditEvent } from "../../api/types";
import { DataState, Table } from "../../design";
import type { DataStatus } from "../../design";
export default function AuditPage() {
  const client = useClient();
  const [rows, setRows] = useState<AuditEvent[]>([]);
  const [status, setStatus] = useState<DataStatus>("loading");
  useEffect(() => {
    client
      .listAuditEvents()
      .then((r) => {
        setRows(r);
        setStatus(r.length ? "ready" : "empty");
      })
      .catch(() => setStatus("error"));
  }, [client]);
  return (
    <DataState status={status} message={status === "empty" ? "No audit events." : undefined}>
      <p>The audit log is append-only. Each event stores the hash of the previous event of your tenant.</p>
      <Table
        caption="Audit events"
        rows={rows}
        rowKey={(e) => e.id}
        columns={[
          { key: "seq", header: "Seq", render: (e) => e.seq },
          { key: "ts", header: "Time", render: (e) => e.ts },
          { key: "actor", header: "Actor", render: (e) => `${e.actor_type}: ${e.actor_id}` },
          { key: "act", header: "Action", render: (e) => e.action },
          { key: "res", header: "Resource", render: (e) => `${e.resource_type} ${e.resource_id}` },
          { key: "prev", header: "Previous hash", render: (e) => e.prev_hash ?? "none (first event)" },
          { key: "hash", header: "Hash", render: (e) => e.hash },
        ]}
      />
    </DataState>
  );
}
