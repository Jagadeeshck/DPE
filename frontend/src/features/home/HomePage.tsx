import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useClient } from "../../api/client";
import type { ObservedResource, ProviderInfo } from "../../api/types";
import { useSession } from "../../auth/SessionProvider";
import { Card, DataState, HealthBadge, Table } from "../../design";
import type { DataStatus } from "../../design";

export default function HomePage() {
  const client = useClient();
  const { me, hasRole } = useSession();
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [resources, setResources] = useState<ObservedResource[]>([]);
  const [status, setStatus] = useState<DataStatus>("loading");

  useEffect(() => {
    let cancelled = false;
    Promise.all([client.listProviders(), client.listObservedResources()])
      .then(([p, r]) => {
        if (cancelled) return;
        setProviders(p);
        setResources(r.data ?? []);
        setStatus(r.observability_status === "ok" && (r.data ?? []).length > 0 ? "ready" : "no-data");
      })
      .catch(() => {
        if (!cancelled) setStatus("error");
      });
    return () => {
      cancelled = true;
    };
  }, [client]);

  return (
    <>
      <h1>Welcome to DPE</h1>
      <p>
        Signed in to tenant <strong>{me?.tenant_id}</strong> as {me?.role}.
        {hasRole("builder") ? (
          <>
            {" "}
            <Link to="/build">Start a new platform build</Link>.
          </>
        ) : null}
      </p>
      <div className="dpe-grid">
        <Card title="Clouds">
          <DataState status={status === "loading" ? "loading" : providers.length ? "ready" : "empty"}>
            <ul>
              {providers.map((p) => (
                <li key={p.provider_id}>
                  <strong>{p.provider_id}</strong>: {p.capabilities.map((c) => c.component).join(", ")}
                </li>
              ))}
            </ul>
          </DataState>
        </Card>
        <Card title="Observed resources">
          <DataState status={status} message={status === "no-data" ? "no data" : undefined}>
            <Table
              caption="Health of observed resources"
              rows={resources}
              rowKey={(r) => r.id}
              columns={[
                { key: "name", header: "Resource", render: (r) => r.name },
                { key: "type", header: "Type", render: (r) => r.type },
                { key: "health", header: "Health", render: (r) => <HealthBadge health={r.health} /> },
              ]}
            />
          </DataState>
        </Card>
      </div>
    </>
  );
}
