import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { Role } from "../api/types";
import { expectNoAxeViolations } from "../test/axe";
import { renderApp } from "../test/render";
import { TenantSwitcher } from "./TenantSwitcher";
import type { TenantOption } from "./TenantSwitcher";

const acme: TenantOption = { tenant_id: "acme", role: "admin", tenant_status: "active" };
const globex: TenantOption = { tenant_id: "globex", role: "viewer", tenant_status: "suspended" };
const initech: TenantOption = { tenant_id: "initech", role: "builder", tenant_status: "active" };

describe("TenantSwitcher", () => {
  it.each(["viewer", "builder", "approver", "admin"] as Role[])("shows the active tenant and the %s role", (role) => {
    render(<TenantSwitcher active={{ ...acme, role }} />);
    expect(screen.getByText(`Tenant acme · ${role}`)).toBeInTheDocument();
  });

  it("marks a suspended tenant", () => {
    render(<TenantSwitcher active={globex} />);
    expect(screen.getByText("Tenant globex · viewer · suspended")).toBeInTheDocument();
  });

  it("shows only the badge for a single tenant or when no switch action is available", () => {
    const { rerender } = render(<TenantSwitcher active={acme} tenants={[acme]} onSelect={() => undefined} />);
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
    rerender(<TenantSwitcher active={acme} tenants={[acme, globex]} />);
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
  });

  it("lists every tenant with its role and status and reports a selection", async () => {
    const onSelect = vi.fn();
    render(<TenantSwitcher active={acme} tenants={[acme, globex, initech]} onSelect={onSelect} />);
    const select = screen.getByRole("combobox", { name: "Switch tenant" });
    expect(select).toHaveValue("acme");
    const labels = within(select).getAllByRole("option").map((o) => o.textContent);
    expect(labels).toEqual(["acme (admin)", "globex (viewer, suspended)", "initech (builder)"]);
    await userEvent.selectOptions(select, "initech");
    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(onSelect).toHaveBeenCalledWith("initech");
  });

  it("includes the active tenant even when the list omits it", () => {
    render(<TenantSwitcher active={acme} tenants={[globex]} onSelect={() => undefined} />);
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["acme (admin)", "globex (viewer, suspended)"]);
  });

  it("shows a tenant without a sign-in provider as disabled", () => {
    render(<TenantSwitcher active={acme} tenants={[acme, { ...globex, selectable: false }]} onSelect={() => undefined} />);
    expect(screen.getByRole("option", { name: "globex (viewer, suspended)" })).toBeDisabled();
    expect(screen.getByRole("option", { name: "acme (admin)" })).toBeEnabled();
  });

  it("has no axe violations as a badge or as a list", async () => {
    const { container, rerender } = render(<TenantSwitcher active={acme} />);
    await expectNoAxeViolations(container);
    rerender(<TenantSwitcher active={acme} tenants={[acme, globex]} onSelect={() => undefined} />);
    await expectNoAxeViolations(container);
  });

  it("appears in the app header from GET /v1/me and offers no switch without a membership list", async () => {
    renderApp("/", { role: "builder", signedIn: true });
    expect(await screen.findByText("Tenant acme-demo · builder")).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Switch tenant" })).not.toBeInTheDocument();
  });
});
