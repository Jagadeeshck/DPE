import type { TimeRange } from "../../api/types";
export type RangePreset = "15m" | "1h" | "24h" | "7d";
export const RANGE_PRESETS: RangePreset[] = ["15m", "1h", "24h", "7d"];
const MINUTES: Record<RangePreset, number> = { "15m": 15, "1h": 60, "24h": 24 * 60, "7d": 7 * 24 * 60 };
/** Converts a preset into the `from` and `to` ISO parameters of the observability API. */
export function rangeFor(preset: RangePreset, now: Date = new Date()): TimeRange {
  return { from: new Date(now.getTime() - MINUTES[preset] * 60_000).toISOString(), to: now.toISOString() };
}
