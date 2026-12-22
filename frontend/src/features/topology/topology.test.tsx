import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { HealthStatus } from "../../api/types";
import { TopologyDiagram } from "./TopologyDiagram";
import { deriveEdges } from "./edges";
import type { TopologyNode } from "./edges";
const nodes: TopologyNode[] = [
  { id: "a", type: "streaming", provider: "aws", resourceId: "r-a" },
  { id: "b", type: "compute", provider: "aws" },
  { id: "c", type: "search", provider: "aws", resourceId: "r-c" },
];
const health: Record<string, HealthStatus> = {
  "r-a": { state: "healthy", evidence: [{ source: "dataobs", observed_at: "2026-01-15T10:00:00Z", metric: "broker_up" }] },
};
describe("TopologyDiagram", () => {
  it("derives edges between present component types", () => {
    expect(deriveEdges(nodes)).toEqual([
      { from: "a", to: "b" },
      { from: "b", to: "c" },
    ]);
  });
  it("labels nodes with health and treats missing observations as unknown", () => {
    render(<TopologyDiagram nodes={nodes} health={health} />);
    expect(screen.getByRole("button", { name: "streaming on aws, health healthy" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "compute on aws, health unknown" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "search on aws, health unknown" })).toBeInTheDocument();
  });
  it("opens evidence with Enter and shows No data for an unobserved node", async () => {
    render(<TopologyDiagram nodes={nodes} health={health} />);
    const first = screen.getByRole("button", { name: /^streaming/ });
    first.focus();
    await userEvent.keyboard("{Enter}");
    const panel = screen.getByRole("complementary", { name: "Component details" });
    expect(within(panel).getByText(/broker_up: source dataobs, observed 2026-01-15/)).toBeInTheDocument();
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("button", { name: /^compute/ })).toHaveFocus();
    expect(within(panel).getByText("No data")).toBeInTheDocument();
  });
  it("zooms with buttons and offers a text list", async () => {
    const { container } = render(<TopologyDiagram nodes={nodes} health={health} />);
    await userEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(container.querySelector("svg")).toHaveAttribute("data-zoom", "1.25");
    const list = screen.getByRole("list", { name: "Components as a list" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(3);
  });
});
