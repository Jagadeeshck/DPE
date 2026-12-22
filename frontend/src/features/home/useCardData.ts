import { useCallback, useEffect, useState } from "react";
import type { DataStatus } from "../../design";
import { useLiveRefresh } from "../../design";
export interface CardData<T> {
  status: DataStatus;
  data: T | null;
}
/**
 * Loads data for one card. `classify` maps the loaded value to "ready", "empty" or "no-data".
 * Refreshes on the tenant interval without flipping back to "loading".
 */
export function useCardData<T>(
  load: () => Promise<T>,
  classify: (value: T) => Exclude<DataStatus, "loading" | "error">,
  intervalSeconds: number,
): CardData<T> {
  const [state, setState] = useState<CardData<T>>({ status: "loading", data: null });
  const run = useCallback(() => {
    let cancelled = false;
    load()
      .then((value) => {
        if (!cancelled) setState({ status: classify(value), data: value });
      })
      .catch(() => {
        if (!cancelled) setState({ status: "error", data: null });
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [load]);
  useEffect(() => run(), [run]);
  useLiveRefresh(run, intervalSeconds);
  return state;
}
