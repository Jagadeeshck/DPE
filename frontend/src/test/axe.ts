import axe from "axe-core";

/** Runs axe-core on a container and fails on any violation. color-contrast is covered by contrast.test.ts. */
export async function expectNoAxeViolations(container: HTMLElement): Promise<void> {
  const results = await axe.run(container, { rules: { "color-contrast": { enabled: false } } });
  const summary = results.violations.map((v) => `${v.id}: ${v.help} (${v.nodes.map((n) => n.target.join(" ")).join("; ")})`);
  expect(summary).toEqual([]);
}
