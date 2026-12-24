import { useEffect, useState } from "react";
import { useClient } from "../../api/client";
import type { DpeClient } from "../../api/client";
import type { ObservabilityStatus } from "../../api/types";

export type Feature = keyof ObservabilityStatus["capabilities"];
export type DataObsView = "quality" | "lineage" | "pipelines";

export interface ObservabilityStatusState {
  /** Null while loading or after an error. */
  status: ObservabilityStatus | null;
  /** True only when the loaded status reports the capability. False while loading or on error. */
  has: (view: DataObsView) => boolean;
  /** Why a capability is off, when the API says so. Null when on, unknown, or the API predates capability_reasons. */
  reasonFor: (feature: Feature) => string | null;
}

/** One request per client, shared by every screen that asks. A failed request is retried on the next mount. */
const cache = new WeakMap<DpeClient, Promise<ObservabilityStatus>>();

function load(client: DpeClient): Promise<ObservabilityStatus> {
  let p = cache.get(client);
  if (!p) {
    p = client.getObservabilityStatus();
    cache.set(client, p);
    p.catch(() => cache.delete(client));
  }
  return p;
}

/** Reads GET /v1/observability/status once. DataObs-only views stay hidden until it says they exist. */
export function useObservabilityStatus(): ObservabilityStatusState {
  const client = useClient();
  const [status, setStatus] = useState<ObservabilityStatus | null>(null);
  useEffect(() => {
    let live = true;
    load(client).then(
      (s) => live && setStatus(s),
      () => live && setStatus(null),
    );
    return () => {
      live = false;
    };
  }, [client]);
  return {
    status,
    has: (view) => status?.capabilities[view] === true,
    reasonFor: (feature) => (status?.capabilities[feature] === false ? (status.capability_reasons?.[feature] ?? null) : null),
  };
}
