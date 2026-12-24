import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { expectNoAxeViolations } from "../../test/axe";
import { renderApp } from "../../test/render";
const VIEWS = [
  ["/monitor/pipelines", "Pipelines"],
  ["/monitor/quality", "Data quality"],
  ["/monitor/lineage", "Lineage"],
] as const;
const subnav = async () => screen.findByRole("navigation", { name: "Monitor views" });
describe("observability backend elasticsearch", () => {
  it("hides the Pipelines, Data quality and Lineage tabs", async () => {
    renderApp("/monitor");
    const nav = await subnav();
    await screen.findByRole("link", { name: "lake-raw" });
    expect(within(nav).getByRole("link", { name: "Inventory" })).toBeInTheDocument();
    expect(within(nav).getByRole("link", { name: "Streams" })).toBeInTheDocument();
    for (const [, label] of VIEWS) expect(within(nav).queryByRole("link", { name: label })).not.toBeInTheDocument();
  });
  it.each(VIEWS)("%s shows the DataObs notice", async (path, label) => {
    const { container } = renderApp(path);
    expect(await screen.findByText(`${label} arrives with DataObs.`, { exact: false })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: label, level: 2 })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Not permitted" })).not.toBeInTheDocument();
    await expectNoAxeViolations(container);
  });
  it("keeps the views hidden when the status cannot be read", async () => {
    renderApp("/monitor/quality", { signedIn: true }, { getObservabilityStatus: async () => Promise.reject(new Error("down")) });
    expect(await screen.findByText(/Data quality arrives with DataObs/)).toBeInTheDocument();
    expect(within(await subnav()).queryByRole("link", { name: "Data quality" })).not.toBeInTheDocument();
  });
});
describe("observability backend dataobs", () => {
  it("shows the Pipelines, Data quality and Lineage tabs", async () => {
    renderApp("/monitor", { signedIn: true, observabilityBackend: "dataobs" });
    const nav = await subnav();
    for (const [, label] of VIEWS) expect(await within(nav).findByRole("link", { name: label })).toBeInTheDocument();
  });
  it.each([
    ["/monitor/pipelines", "Latest run per pipeline"],
    ["/monitor/quality", "Failed"],
    ["/monitor/lineage", "orders-stream feeds billing-db"],
  ])("%s renders the view, not the notice", async (path, content) => {
    renderApp(path, { signedIn: true, observabilityBackend: "dataobs" });
    expect((await screen.findAllByText(content)).length).toBeGreaterThan(0);
    expect(screen.queryByText(/arrives with DataObs/)).not.toBeInTheDocument();
  });
});
