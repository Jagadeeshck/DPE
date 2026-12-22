export interface DiffRow {
  path: string;
  before: string;
  after: string;
}
const show = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v));
/** Reference fields travel in the diff object but are not Blueprint changes. */
const META_KEYS = new Set(["blueprint_version", "plan_run_id"]);
/** Turns a blueprint_diff object into table rows. `{before, after}` values fill both columns. */
export function diffRows(diff: Record<string, unknown>): DiffRow[] {
  return Object.entries(diff)
    .filter(([path]) => !META_KEYS.has(path))
    .map(([path, value]) => {
      if (value && typeof value === "object" && ("before" in value || "after" in value)) {
        const v = value as { before?: unknown; after?: unknown };
        return { path, before: v.before === undefined ? "none" : show(v.before), after: v.after === undefined ? "none" : show(v.after) };
      }
      return { path, before: "none", after: show(value) };
    });
}
