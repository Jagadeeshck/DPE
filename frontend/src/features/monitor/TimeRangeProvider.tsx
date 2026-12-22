import { createContext, useCallback, useContext, useMemo, useState } from "react";
import type { ReactNode } from "react";
import type { TimeRange } from "../../api/types";
import { RANGE_PRESETS, rangeFor } from "./timeRange";
import type { RangePreset } from "./timeRange";
interface TimeRangeValue {
  preset: RangePreset;
  setPreset: (p: RangePreset) => void;
  /** Computes from/to at call time, so a refresh always asks for the latest window. */
  getRange: () => TimeRange;
}
const Ctx = createContext<TimeRangeValue | null>(null);
export function TimeRangeProvider({ children, initial = "1h" }: { children: ReactNode; initial?: RangePreset }) {
  const [preset, setPreset] = useState<RangePreset>(initial);
  const getRange = useCallback(() => rangeFor(preset), [preset]);
  const value = useMemo(() => ({ preset, setPreset, getRange }), [preset, getRange]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
export function useTimeRange(): TimeRangeValue {
  const v = useContext(Ctx);
  if (!v) throw new Error("useTimeRange must be used inside TimeRangeProvider");
  return v;
}
export function TimeRangeSelect() {
  const { preset, setPreset } = useTimeRange();
  return (
    <div className="dpe-field">
      <label className="dpe-field__label" htmlFor="dpe-time-range">
        Time range
      </label>
      <select id="dpe-time-range" value={preset} onChange={(e) => setPreset(e.target.value as RangePreset)}>
        {RANGE_PRESETS.map((p) => (
          <option key={p} value={p}>
            Last {p}
          </option>
        ))}
      </select>
    </div>
  );
}
