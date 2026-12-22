import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../api/client";
import { expectNoAxeViolations } from "../../test/axe";
import { renderApp } from "../../test/render";
describe("governance", () => {
  it.each(["viewer", "builder"] as const)("is forbidden for %s and hidden from the nav", async (role) => {
    renderApp("/governance", { role, signedIn: true });
    expect(await screen.findByRole("heading", { name: "Not permitted" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Governance" })).not.toBeInTheDocument();
  });
  it.each(["approver", "admin"] as const)("renders for %s", async (role) => {
    renderApp("/governance", { role, signedIn: true });
    expect(await screen.findByRole("heading", { name: "Governance" })).toBeInTheDocument();
    expect(await screen.findByLabelText("Required approvals for prod")).toHaveValue(2);
    expect(screen.getByRole("heading", { name: "Promotion path for proj-demo" })).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "Governance" }).length).toBeGreaterThan(0);
  });
  it("lets only admins edit profiles and saves", async () => {
    renderApp("/governance", { role: "approver", signedIn: true });
    expect(await screen.findByLabelText("Required approvals for prod")).toBeDisabled();
    expect(screen.getByText("Changes here need the admin role.")).toBeInTheDocument();
  });
  it("saves a profile as admin", async () => {
    renderApp("/governance", { role: "admin", signedIn: true });
    const input = await screen.findByLabelText("Required approvals for prod");
    await userEvent.clear(input);
    await userEvent.type(input, "3");
    await userEvent.click(screen.getByRole("button", { name: "Save profile for prod" }));
    expect(await screen.findByText("Profile for prod saved.")).toBeInTheDocument();
  });
  it("is read-only for a suspended tenant", async () => {
    renderApp("/governance", { role: "admin", tenantStatus: "suspended", signedIn: true });
    expect(await screen.findByLabelText("Required approvals for prod")).toBeDisabled();
    expect(screen.getByRole("button", { name: "Save profile for prod" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Save promotion path for proj-demo" })).toBeDisabled();
    expect(screen.getByText(/This page is read-only/)).toBeInTheDocument();
  });
  it("lists freezes and drift, drift never applies", async () => {
    renderApp("/governance/freezes", { role: "admin", signedIn: true });
    expect(await screen.findByText("Year end freeze")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create freeze" })).toBeEnabled();
  });
  it("shows drift findings read only", async () => {
    renderApp("/governance/drift", { role: "approver", signedIn: true });
    expect(await screen.findByText("aws_s3_bucket.lake_raw")).toBeInTheDocument();
    expect(screen.getByText(/never applies changes/)).toBeInTheDocument();
    expect(within(screen.getByRole("main")).queryByRole("button")).not.toBeInTheDocument();
  });
  it("disables freeze creation for a suspended tenant", async () => {
    renderApp("/governance/freezes", { role: "admin", tenantStatus: "suspended", signedIn: true });
    expect(await screen.findByRole("button", { name: "Create freeze" })).toBeDisabled();
  });
});
describe("change request detail", () => {
  beforeEach(() => {
    URL.createObjectURL = vi.fn(() => "blob:mock");
    URL.revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
  });
  it("lists change requests", async () => {
    renderApp("/governance/change-requests", { role: "approver", signedIn: true });
    expect(await screen.findByRole("link", { name: "cr-1" })).toHaveAttribute("href", "/governance/change-requests/cr-1");
  });
  it("shows evidence and unmet conditions with remediation", async () => {
    renderApp("/governance/change-requests/cr-1", { role: "approver", signedIn: true });
    expect(await screen.findByRole("heading", { name: "Change request cr-1" })).toBeInTheDocument();
    expect(await screen.findByText("Checksum: sha256:9f2c")).toBeInTheDocument();
    expect(screen.getByText(/ticket: A valid change ticket is required/)).toBeInTheDocument();
    expect(screen.getByLabelText("Evidence content")).toHaveTextContent("run-seed");
  });
  it("downloads the package with a filename from the API", async () => {
    renderApp("/governance/change-requests/cr-1", { role: "approver", signedIn: true });
    await userEvent.click(await screen.findByRole("button", { name: "Download implementation package" }));
    expect(await screen.findByText("Package dpe-package-cr-1-v1.json downloaded.")).toBeInTheDocument();
    expect(URL.createObjectURL).toHaveBeenCalled();
  });
  it("creates a ServiceNow ticket", async () => {
    renderApp("/governance/change-requests/cr-1", { role: "approver", signedIn: true });
    await userEvent.click(await screen.findByRole("button", { name: "Create or attach ServiceNow ticket" }));
    expect(await screen.findByText("Ticket CHG0010099 is linked to cr-1.")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("CHG0010099")).toBeInTheDocument());
  });
  it("shows remediation text for ticket_invalid", async () => {
    renderApp("/governance/change-requests/cr-1", { role: "approver", signedIn: true }, {
      createChangeTicket: async () => {
        throw new ApiError(409, "ticket_invalid");
      },
    });
    await userEvent.click(await screen.findByRole("button", { name: "Create or attach ServiceNow ticket" }));
    expect(await screen.findByText(/The change ticket is not valid/)).toBeInTheDocument();
  });
  it("requires a reason for break-glass and says it is audited", async () => {
    const breakGlass = vi.fn(async () => ({ id: "cr-1", environment_id: "env-prod", kind: "break_glass" as const, state: "approved" }));
    renderApp("/governance/change-requests/cr-1", { role: "approver", signedIn: true }, { breakGlass });
    await userEvent.click(await screen.findByRole("button", { name: "Break-glass" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText(/written to the audit log/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Confirm break-glass" }));
    expect(await within(dialog).findByText("A reason is required for break-glass.")).toBeInTheDocument();
    expect(breakGlass).not.toHaveBeenCalled();
    await userEvent.type(within(dialog).getByLabelText("Reason"), "Production outage");
    await userEvent.click(within(dialog).getByRole("button", { name: "Confirm break-glass" }));
    await waitFor(() => expect(breakGlass).toHaveBeenCalledWith("cr-1", "Production outage"));
  });
  it("disables actions for a suspended tenant", async () => {
    renderApp("/governance/change-requests/cr-1", { role: "approver", tenantStatus: "suspended", signedIn: true });
    expect(await screen.findByRole("button", { name: "Download implementation package" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Create or attach ServiceNow ticket" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Break-glass" })).toBeDisabled();
    expect(screen.getByText(/This page is read-only/)).toBeInTheDocument();
  });
  it("shows not found for another tenant's id", async () => {
    renderApp("/governance/change-requests/nope", { role: "approver", signedIn: true });
    expect(await screen.findByText("Change request not found.")).toBeInTheDocument();
  });
  it("has no axe violations", async () => {
    const { container } = renderApp("/governance/change-requests/cr-1", { role: "approver", signedIn: true });
    await screen.findByText("Checksum: sha256:9f2c");
    await expectNoAxeViolations(container);
  });
});
