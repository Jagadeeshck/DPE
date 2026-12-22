// Mirrors src/dpe/notice.py. Keep the format identical (checked by notice.test.ts).
export const OWNER = "KJC InfoTech Limited";
export const OWNER_SHORT = "KJC InfoTech";
export const PRODUCT = "DPE (Data Platforms Engine)";
export const FIRST_YEAR = 2026;

function yearText(year?: number): string {
  const current = year ?? new Date().getUTCFullYear();
  if (current < FIRST_YEAR) throw new Error(`year must be ${FIRST_YEAR} or later`);
  return current === FIRST_YEAR ? String(current) : `${FIRST_YEAR}-${current}`;
}

export function notice(year?: number): string {
  return `Copyright (c) ${yearText(year)} ${OWNER}. All rights reserved. Proprietary software.`;
}
