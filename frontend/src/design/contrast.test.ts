import { tokens } from "./tokens";
import type { ThemeName } from "./tokens";

function channel(c: number): number {
  const s = c / 255;
  return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
}
function luminance(hex: string): number {
  const n = parseInt(hex.slice(1), 16);
  return 0.2126 * channel((n >> 16) & 255) + 0.7152 * channel((n >> 8) & 255) + 0.0722 * channel(n & 255);
}
export function ratio(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

describe("WCAG AA contrast of tokens", () => {
  const themes: ThemeName[] = ["light", "dark"];
  for (const name of themes) {
    const t = tokens.themes[name];
    const fg: Record<string, string> = {
      text: t.text,
      textMuted: t.textMuted,
      brand: t.brand,
      healthy: t.status.healthy,
      degraded: t.status.degraded,
      unhealthy: t.status.unhealthy,
      unknown: t.status.unknown,
      info: t.status.info,
    };
    for (const [label, color] of Object.entries(fg)) {
      for (const bgName of ["bg", "surface"] as const) {
        it(`${name}: ${label} on ${bgName} is at least 4.5:1`, () => {
          expect(ratio(color, t[bgName])).toBeGreaterThanOrEqual(4.5);
        });
      }
    }
    it(`${name}: onBrand on brand is at least 4.5:1`, () => {
      expect(ratio(t.onBrand, t.brand)).toBeGreaterThanOrEqual(4.5);
    });
  }
});
