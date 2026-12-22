import { useCallback } from "react";
import { Link } from "react-router-dom";
import { useClient } from "../../api/client";
import type { Incident } from "../../api/types";
import { useRefreshInterval } from "../../auth/useRefreshInterval";
import { DataState, Table } from "../../design";
import { useCardData } from "../home/useCardData";
export default function IncidentsPage() {
  const client = useClient();
  const interval = useRefreshInterval();
  const incidents = useCardData<Incident[]>(
    useCallback(() => client.listIncidents(), [client]),
    (v) => (v.length ? "ready" : "empty"),
    interval,
  );
  return (
    <>
      <h1>Incidents</h1>
      <DataState status={incidents.status} message={incidents.status === "empty" ? "No incidents." : undefined}>
        <Table
          caption="Incidents"
          columns={[
            { key: "title", header: "Incident", render: (i) => <Link to={`/incidents/${i.id}`}>{i.title}</Link> },
            { key: "sev", header: "Severity", render: (i) => i.severity },
            { key: "state", header: "State", render: (i) => i.state },
            { key: "opened", header: "Opened", render: (i) => i.opened_at },
          ]}
          rows={incidents.data ?? []}
          rowKey={(i) => i.id}
        />
      </DataState>
    </>
  );
}
