import { useEffect, useState } from "react";
import { useClient } from "../../api/client";
import type { DriftFinding } from "../../api/types";
import { DataState, StatusBanner, Table } from "../../design";
import type { DataStatus } from "../../design";
export default function DriftPage() {
  const client = useClient();
  const [rows, setRows] = useState<DriftFinding[]>([]);
  const [status, setStatus] = useState<DataStatus>("loading");
  useEffect(() => {
    client
      .listDriftFindings()
      .then((r) => {
        setRows(r);
        setStatus(r.length ? "ready" : "empty");
      })
      .catch(() => setStatus("error"));
  }, [client]);
  return (
    <>
      <StatusBanner>Drift detection only reports differences. It never applies changes. Fix drift through a new plan and approval.</StatusBanner>
      <DataState status={status} message={status === "empty" ? "No drift found." : undefined}>
        <Table
          caption="Drift findings"
          rows={rows}
          rowKey={(r) => r.id}
          columns={[
            { key: "env", header: "Environment", render: (r) => r.environment_id },
            { key: "res", header: "Resource", render: (r) => r.resource },
            { key: "sum", header: "Difference", render: (r) => r.summary },
            { key: "at", header: "Detected at", render: (r) => r.detected_at },
          ]}
        />
      </DataState>
    </>
  );
}
