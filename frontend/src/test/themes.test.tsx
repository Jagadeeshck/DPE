import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { tokens } from "../design";
import { setPrefersDark } from "./matchMedia";
import { renderApp } from "./render";
describe.each([
  ["light", false],
  ["dark", true],
] as const)("%s theme", (theme, dark) => {
  it.each(["/", "/connectors", "/monitor"])("applies tokens.json variables on %s", async (path) => {
    setPrefersDark(dark);
    renderApp(path, { role: "admin", signedIn: true });
    await screen.findAllByRole("heading", { level: 1 });
    const root = document.documentElement;
    const t = tokens.themes[theme];
    expect(root).toHaveAttribute("data-theme", theme);
    expect(root.style.getPropertyValue("--dpe-bg")).toBe(t.bg);
    expect(root.style.getPropertyValue("--dpe-surface")).toBe(t.surface);
    expect(root.style.getPropertyValue("--dpe-brand")).toBe(t.brand);
    expect(root.style.getPropertyValue("--dpe-text")).toBe(t.text);
  });
});
