import { useEffect, useState } from "react";
import { useClient } from "../../api/client";
import type { Policy } from "../../api/types";
import { DataState, Table } from "../../design";
import type { DataStatus } from "../../design";
export default function PoliciesPage() {
  const client = useClient();
  const [rows, setRows] = useState<Policy[]>([]);
  const [status, setStatus] = useState<DataStatus>("loading");
  useEffect(() => {
    client
      .listPolicies()
      .then((r) => {
        setRows(r);
        setStatus(r.length ? "ready" : "empty");
      })
      .catch(() => setStatus("error"));
  }, [client]);
  return (
    <DataState status={status} message={status === "empty" ? "No policies." : undefined}>
      <Table
        caption="Policies"
        rows={rows}
        rowKey={(p) => p.id}
        columns={[
          { key: "id", header: "Policy", render: (p) => p.id },
          { key: "scope", header: "Scope", render: (p) => p.scope ?? "default" },
          { key: "sev", header: "Severity", render: (p) => p.severity },
          {
            key: "lock",
            header: "Override",
            render: (p) => (p.non_overridable ? "Locked: platform rule, tenants cannot override" : "Tenant can override"),
          },
        ]}
      />
    </DataState>
  );
}
