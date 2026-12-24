import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { PREVIEW_LABEL, PreviewBadge, isPreview } from "./components/PreviewBadge";
import { expectNoAxeViolations } from "../test/axe";
describe("PreviewBadge", () => {
  it("shows Preview text with an accessible label", async () => {
    const { container } = render(<PreviewBadge />);
    const badge = screen.getByRole("img", { name: PREVIEW_LABEL });
    expect(badge).toHaveTextContent("Preview");
    expect(PREVIEW_LABEL).toBe("Preview: not yet validated on a real account");
    await expectNoAxeViolations(container);
  });
  it("treats only an explicit validated false as preview", () => {
    expect(isPreview({ validated: false })).toBe(true);
    expect(isPreview({ validated: true })).toBe(false);
    expect(isPreview({})).toBe(false);
    expect(isPreview(undefined)).toBe(false);
  });
});
