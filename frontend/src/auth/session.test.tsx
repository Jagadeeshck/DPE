import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiError } from "../api/client";
import { createMockClient } from "../api/mockClient";
import { renderApp } from "../test/render";
import { roleAtLeast } from "./SessionProvider";

describe("session", () => {
  it("orders roles", () => {
    expect(roleAtLeast("admin", "approver")).toBe(true);
    expect(roleAtLeast("viewer", "builder")).toBe(false);
  });

  it("sign out returns to the sign-in page", async () => {
    renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("heading", { name: "Sign in to DPE" })).toBeInTheDocument();
  });

  it("mock rejects writes from a suspended tenant with tenant_suspended", async () => {
    const client = createMockClient({ role: "admin", tenantStatus: "suspended", signedIn: true });
    await expect(client.createProject("x")).rejects.toMatchObject({ status: 403, code: "tenant_suspended" });
    await expect(client.createProject("x")).rejects.toBeInstanceOf(ApiError);
  });

  it("mock rejects writes from a viewer", async () => {
    const client = createMockClient({ role: "viewer", signedIn: true });
    await expect(client.createProject("x")).rejects.toMatchObject({ status: 403, code: "forbidden" });
  });
});
