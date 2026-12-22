export const CONTRACT: string;
export const OUT_DIR: string;
/** Returns the generated file contents keyed by file name. */
export function generateApi(): Promise<Record<"schema.ts" | "operations.ts", string>>;
