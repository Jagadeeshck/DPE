import { useCallback, useEffect, useState } from "react";
import type { ReactNode } from "react";
import type { GatewayResult } from "../../api/types";
import { useRefreshInterval } from "../../auth/useRefreshInterval";
import { DataState, StatusBanner, useLiveRefresh } from "../../design";
export const DEGRADED_TEXT = "Observability data unavailable, showing no data";
export const UNSUPPORTED_TEXT = "DataObs requires Elasticsearch and Kibana 9.6 or later";
export interface GatewayState<T> {
  status: "loading" | "error" | "ok" | "degraded" | "unsupported_version";
  data?: T;
}
/**
 * Loads a gateway result and refreshes on the tenant interval. A degraded or unsupported result
 * drops the data, so a stale healthy state is never shown.
 */
export function useGatewayData<T>(load: () => Promise<GatewayResult<T>>): GatewayState<T> {
  const interval = useRefreshInterval();
  const [state, setState] = useState<GatewayState<T>>({ status: "loading" });
  const run = useCallback(() => {
    let cancelled = false;
    load()
      .then((r) => {
        if (cancelled) return;
        setState(r.observability_status === "ok" ? { status: "ok", data: r.data } : { status: r.observability_status });
      })
      .catch(() => {
        if (!cancelled) setState({ status: "error" });
      });
    return () => {
      cancelled = true;
    };
  }, [load]);
  useEffect(() => run(), [run]);
  useLiveRefresh(run, interval);
  return state;
}
export function GatewayBanner({ status }: { status: GatewayState<unknown>["status"] }) {
  if (status === "degraded") return <StatusBanner tone="warning">{DEGRADED_TEXT}</StatusBanner>;
  if (status === "unsupported_version") return <StatusBanner tone="error">{UNSUPPORTED_TEXT}</StatusBanner>;
  return null;
}
/** Renders children only when the gateway answered `ok` with data. Everything else is a banner or "no data". */
export function GatewayView<T>({
  state,
  isEmpty,
  emptyMessage = "no data",
  children,
}: {
  state: GatewayState<T>;
  isEmpty?: (data: T) => boolean;
  emptyMessage?: string;
  children: (data: T) => ReactNode;
}) {
  if (state.status === "loading") return <DataState status="loading" />;
  if (state.status === "error") return <DataState status="error" message="Could not load observability data." />;
  if (state.status === "unsupported_version") return <GatewayBanner status={state.status} />;
  if (state.status === "degraded")
    return (
      <>
        <GatewayBanner status={state.status} />
        <DataState status="no-data" />
      </>
    );
  if (state.data === undefined || (isEmpty && isEmpty(state.data)))
    return <DataState status="no-data" message={emptyMessage} />;
  return <>{children(state.data)}</>;
}
