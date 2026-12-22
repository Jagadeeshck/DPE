import type { ThemeName } from "./tokens";

export type ThemeChoice = ThemeName | "system";

export const THEME_STORAGE_KEY = "dpe.theme";

export function systemTheme(): ThemeName {
  if (typeof window !== "undefined" && typeof window.matchMedia === "function") {
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  return "light";
}

export function readStoredChoice(): ThemeChoice {
  try {
    const v = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (v === "light" || v === "dark" || v === "system") return v;
  } catch {
    /* storage unavailable */
  }
  return "system";
}

export function writeStoredChoice(choice: ThemeChoice): void {
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, choice);
  } catch {
    /* storage unavailable */
  }
}

export function resolveTheme(choice: ThemeChoice): ThemeName {
  return choice === "system" ? systemTheme() : choice;
}
