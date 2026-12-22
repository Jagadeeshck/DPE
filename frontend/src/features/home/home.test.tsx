import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { expectNoAxeViolations } from "../../test/axe";
import { renderApp } from "../../test/render";
const never = () => new Promise<never>(() => undefined);
const fail = () => Promise.reject(new Error("boom"));
const opts = { role: "admin" as const, signedIn: true };
describe("command center states", () => {
  it("shows loading while a card is pending", async () => {
    renderApp("/", opts, { listIncidents: never });
    const card = (await screen.findByRole("heading", { name: "Open incidents" })).closest("section") as HTMLElement;
    expect(within(card).getByRole("status")).toHaveTextContent("Loading");
  });
  it("shows empty when there are no incidents", async () => {
    renderApp("/", opts, { listIncidents: async () => [] });
    expect(await screen.findByText("No open incidents.")).toBeInTheDocument();
  });
  it("shows an error for a failing card without hiding the others", async () => {
    renderApp("/", opts, { listIncidents: fail });
    const card = (await screen.findByRole("heading", { name: "Open incidents" })).closest("section") as HTMLElement;
    expect(await within(card).findByRole("alert")).toBeInTheDocument();
    expect(await screen.findByText("lake-raw")).toBeInTheDocument();
  });
  it("shows no data when observability is degraded and never shows healthy", async () => {
    renderApp("/", opts, { listObservedResources: async () => ({ observability_status: "degraded" }) });
    const card = (await screen.findByRole("heading", { name: "Health summary" })).closest("section") as HTMLElement;
    expect(await within(card).findByText("no data")).toBeInTheDocument();
    expect(within(card).queryByText("healthy")).not.toBeInTheDocument();
  });
  it("counts a resource without evidence as unknown, not healthy", async () => {
    renderApp("/", opts, {
      listObservedResources: async () => ({
        observability_status: "ok",
        data: [{ id: "r1", name: "orphan", type: "search" }],
      }),
    });
    const list = await screen.findByRole("list", { name: "Resources by health" });
    const unknown = within(list).getByText("unknown").closest("li") as HTMLElement;
    const healthy = within(list).getByText("healthy").closest("li") as HTMLElement;
    expect(unknown).toHaveTextContent("1");
    expect(healthy).toHaveTextContent("0");
  });
  it("shows the topology with health text for each node", async () => {
    renderApp("/", opts);
    expect(await screen.findByRole("button", { name: "object storage on aws, health unknown" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "search on aws, health unhealthy" })).toBeInTheDocument();
  });
  it("shows pending approvals only to approver and admin", async () => {
    const { unmount } = renderApp("/", { role: "builder", signedIn: true });
    await screen.findByText("lake-raw");
    expect(screen.queryByRole("heading", { name: "Pending approvals" })).not.toBeInTheDocument();
    unmount();
    renderApp("/", { role: "approver", signedIn: true });
    expect(await screen.findByRole("heading", { name: "Pending approvals" })).toBeInTheDocument();
    expect(await screen.findByText("1 run(s) waiting for approval")).toBeInTheDocument();
  });
  it("hides New platform from a viewer", async () => {
    renderApp("/", { role: "viewer", signedIn: true });
    await screen.findByText("lake-raw");
    expect(screen.queryByRole("link", { name: "New platform" })).not.toBeInTheDocument();
  });
  it("has no axe violations", async () => {
    const { container } = renderApp("/", { role: "approver", signedIn: true });
    await screen.findByText("lake-raw");
    await screen.findByText("1 run(s) waiting for approval");
    await expectNoAxeViolations(container);
  });
});
