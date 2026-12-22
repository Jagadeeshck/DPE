import raw from "../../../branding/tokens.json";

export type ThemeName = "light" | "dark";

export interface ThemeTokens {
  bg: string;
  surface: string;
  surfaceRaised: string;
  border: string;
  text: string;
  textMuted: string;
  brand: string;
  brandAccent: string;
  onBrand: string;
  focus: string;
  status: {
    healthy: string;
    degraded: string;
    unhealthy: string;
    unknown: string;
    info: string;
  };
}

export interface Tokens {
  font: { sans: string; mono: string };
  themes: Record<ThemeName, ThemeTokens>;
}

export const tokens: Tokens = raw as Tokens;

function kebab(name: string): string {
  return name.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`);
}

/** CSS custom properties for a theme, for example --dpe-bg and --dpe-status-healthy. */
export function themeToCssVars(theme: ThemeName): Record<string, string> {
  const t = tokens.themes[theme];
  const vars: Record<string, string> = {
    "--dpe-font-sans": tokens.font.sans,
    "--dpe-font-mono": tokens.font.mono,
  };
  for (const [key, value] of Object.entries(t)) {
    if (key === "status") continue;
    vars[`--dpe-${kebab(key)}`] = value as string;
  }
  for (const [key, value] of Object.entries(t.status)) {
    vars[`--dpe-status-${key}`] = value;
  }
  return vars;
}
