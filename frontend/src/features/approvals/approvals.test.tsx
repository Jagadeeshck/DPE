import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ApiError } from "../../api/client";
import { expectNoAxeViolations } from "../../test/axe";
import { renderApp } from "../../test/render";
describe("approvals", () => {
  it("is forbidden for a builder and hidden from the nav", async () => {
    renderApp("/approvals", { role: "builder", signedIn: true });
    expect(await screen.findByRole("heading", { name: "Not permitted" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Approvals" })).not.toBeInTheDocument();
  });
  it("shows pending runs with policy, cost and findings to an approver and approves", async () => {
    renderApp("/approvals", { role: "approver", signedIn: true });
    expect(await screen.findByRole("heading", { name: "Run run-seed" })).toBeInTheDocument();
    expect(screen.getByText(/cost.budget/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Comment for run-seed"), "ok");
    await userEvent.click(screen.getByRole("button", { name: "Approve run-seed" }));
    expect(await screen.findByText("Run run-seed approved.")).toBeInTheDocument();
    expect(await screen.findByText("Nothing is waiting for approval.")).toBeInTheDocument();
  });
  it("rejects with a comment", async () => {
    renderApp("/approvals", { role: "admin", signedIn: true });
    await userEvent.click(await screen.findByRole("button", { name: "Reject run-seed" }));
    expect(await screen.findByText("Run run-seed rejected.")).toBeInTheDocument();
  });
  it("shows the separation of duties conflict from the API", async () => {
    const { client } = renderApp("/approvals", { role: "approver", signedIn: true, separationOfDuties: true }, {
      listDeployments: async () => [
        { id: "run-own", action: "plan", status: "planned", blueprint_version: 1, requested_by: "approver@acme-demo.example" },
      ],
      approveDeployment: async () => {
        throw new ApiError(409, "separation_of_duties", "requester cannot approve");
      },
    });
    expect(client).toBeDefined();
    await userEvent.click(await screen.findByRole("button", { name: "Approve run-own" }));
    expect(await screen.findByText(/Separation of duties: you requested run run-own/)).toBeInTheDocument();
  });
  it("disables decisions for a suspended tenant", async () => {
    renderApp("/approvals", { role: "approver", tenantStatus: "suspended", signedIn: true });
    expect(await screen.findByRole("button", { name: "Approve run-seed" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Reject run-seed" })).toBeDisabled();
  });
  it("has no axe violations", async () => {
    const { container } = renderApp("/approvals", { role: "approver", signedIn: true });
    await screen.findByRole("heading", { name: "Run run-seed" });
    await waitFor(() => expect(screen.getByText(/Public access block/)).toBeInTheDocument());
    await expectNoAxeViolations(container);
  });
});
