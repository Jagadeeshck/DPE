import { useEffect, useState } from "react";
import { useClient } from "../../api/client";
import type { Usage } from "../../api/types";
import { useSession } from "../../auth/SessionProvider";
import { Card, DataState, Table } from "../../design";
import type { DataStatus } from "../../design";
export default function UsagePage() {
  const client = useClient();
  const { me } = useSession();
  const [usage, setUsage] = useState<Usage | null>(null);
  const [status, setStatus] = useState<DataStatus>("loading");
  useEffect(() => {
    client
      .getUsage()
      .then((u) => {
        setUsage(u);
        setStatus("ready");
      })
      .catch(() => setStatus("error"));
  }, [client]);
  return (
    <DataState status={status}>
      <p>{`Quotas and usage for tenant ${me?.tenant_id}. Only your tenant's data is shown.`}</p>
      <Card title="Quotas">
        <Table
          caption="Quotas"
          rows={usage?.quotas ?? []}
          rowKey={(q) => q.name ?? ""}
          columns={[
            { key: "n", header: "Quota", render: (q) => q.name ?? "unknown" },
            { key: "u", header: "Used", render: (q) => q.used ?? "no data" },
            { key: "l", header: "Limit", render: (q) => q.limit ?? "no limit" },
          ]}
        />
      </Card>
      <Card title="Usage records">
        <Table
          caption="Usage records"
          rows={usage?.records ?? []}
          rowKey={(r) => `${r.kind}-${r.ts}-${r.resource_id ?? ""}`}
          columns={[
            { key: "k", header: "Kind", render: (r) => r.kind ?? "unknown" },
            { key: "q", header: "Quantity", render: (r) => r.quantity ?? "no data" },
            { key: "t", header: "Time", render: (r) => r.ts ?? "no data" },
          ]}
        />
      </Card>
    </DataState>
  );
}
