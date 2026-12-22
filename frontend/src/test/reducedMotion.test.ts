import { describe, expect, it } from "vitest";
import css from "../design/design.css?inline";
describe("reduced motion", () => {
  it("disables animation and transitions inside the prefers-reduced-motion media rule", () => {
    const start = css.indexOf("@media (prefers-reduced-motion: reduce)");
    expect(start).toBeGreaterThan(-1);
    const block = css.slice(start);
    expect(block).toMatch(/animation:\s*none\s*!important/);
    expect(block).toMatch(/transition:\s*none\s*!important/);
  });
  it("answers the media query through the matchMedia mock", () => {
    expect(window.matchMedia("(prefers-reduced-motion: reduce)").media).toContain("prefers-reduced-motion");
  });
});
