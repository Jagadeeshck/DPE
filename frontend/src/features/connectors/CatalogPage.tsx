import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useClient } from "../../api/client";
import type { ConnectorInfo } from "../../api/types";
import { Badge, Card, DataState } from "../../design";
import type { DataStatus } from "../../design";
function list(values?: string[]): string {
  return values && values.length ? values.join(", ") : "none listed";
}
export default function CatalogPage() {
  const client = useClient();
  const [status, setStatus] = useState<DataStatus>("loading");
  const [items, setItems] = useState<ConnectorInfo[]>([]);
  useEffect(() => {
    client
      .listConnectors()
      .then((c) => {
        setItems(c);
        setStatus(c.length ? "ready" : "empty");
      })
      .catch(() => setStatus("error"));
  }, [client]);
  return (
    <DataState status={status} message={status === "empty" ? "No connectors are installed." : undefined}>
      <p>Connect your tenant to platforms you already run. Access is requested here, approved, then granted for a limited time.</p>
      {items.map((c) => (
        <Card key={c.platform_id} title={c.platform_id}>
          <p>
            <Badge tone="info">{`Contract ${c.contract_version}`}</Badge>
          </p>
          <dl className="dpe-kv">
            <dt>Access modes</dt>
            <dd>{list(c.capabilities.access_modes)}</dd>
            <dt>Scope types</dt>
            <dd>{list(c.capabilities.scope_types)}</dd>
            <dt>Auth methods</dt>
            <dd>{list(c.capabilities.auth_methods)}</dd>
            <dt>Data owner</dt>
            <dd>{c.data_owner ?? "not set"}</dd>
          </dl>
          <Link to={`/connectors/request?platform=${encodeURIComponent(c.platform_id)}`}>{`Request access to ${c.platform_id}`}</Link>
        </Card>
      ))}
    </DataState>
  );
}
