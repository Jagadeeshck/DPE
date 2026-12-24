import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { createMockClient } from "../../api/mockClient";
import { expectNoAxeViolations } from "../../test/axe";
import { renderApp } from "../../test/render";
const next = async (n: number) => {
  for (let i = 0; i < n; i++) await userEvent.click(screen.getByRole("button", { name: "Next" }));
};
describe("wizard extensions", () => {
  it("disables components the chosen provider does not offer", async () => {
    renderApp("/build", { role: "builder", signedIn: true });
    await screen.findByRole("heading", { name: "DPE Guided Platform Builder" });
    await next(1);
    await userEvent.selectOptions(screen.getByLabelText("cloud provider"), "gcp");
    await next(1);
    const storage = await screen.findByRole("checkbox", { name: /Object storage/ });
    await waitFor(() => expect(storage).toBeDisabled());
    expect(screen.getByText("Not available on gcp")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /Streaming/ })).toBeEnabled();
    expect(screen.getByText("Modes on gcp: self_managed")).toBeInTheDocument();
  });
  it("lists providers from the API in the cloud step", async () => {
    renderApp("/build", { role: "builder", signedIn: true });
    await screen.findByRole("heading", { name: "DPE Guided Platform Builder" });
    await next(1);
    await waitFor(() => expect(screen.getAllByRole("option", { name: /AWS|GCP|AZURE/ })).toHaveLength(3));
  });
  it("marks an unvalidated provider as Preview in the cloud step", async () => {
    const { container } = renderApp("/build", { role: "builder", signedIn: true });
    await screen.findByRole("heading", { name: "DPE Guided Platform Builder" });
    await next(1);
    expect(await screen.findByRole("img", { name: "Preview: not yet validated on a real account" })).toHaveTextContent("Preview");
    expect(screen.getByRole("option", { name: "AWS (Preview)" })).toBeInTheDocument();
    await expectNoAxeViolations(container);
  });
  it("shows no Preview badge for a validated provider", async () => {
    renderApp("/build", { role: "builder", signedIn: true, validatedProviders: ["aws"] });
    await screen.findByRole("heading", { name: "DPE Guided Platform Builder" });
    await next(1);
    expect(await screen.findByRole("option", { name: "GCP (Preview)" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "AWS" })).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: /^Preview/ })).not.toBeInTheDocument();
  });
  it("shows the account verify result and the state backend step with SecretRef inputs only", async () => {
    renderApp("/build", { role: "builder", signedIn: true });
    await screen.findByRole("heading", { name: "DPE Guided Platform Builder" });
    await next(4);
    const account = await screen.findByLabelText("Account");
    await waitFor(() => expect(within(account).getAllByRole("option").length).toBeGreaterThan(1));
    await userEvent.selectOptions(account, "acct-1");
    await userEvent.click(screen.getByRole("button", { name: "Verify account" }));
    expect(await screen.findByText("Verification passed.")).toBeInTheDocument();
    await next(1);
    expect(screen.getByLabelText("Backend kind")).toBeInTheDocument();
    expect(screen.getByLabelText("Secret name")).toBeInTheDocument();
    expect(screen.queryByLabelText(/password|token|secret value/i)).not.toBeInTheDocument();
  });
  it("keeps Request approval disabled until everything is loaded, then enables it", async () => {
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const base = createMockClient({ signedIn: true });
    const { container } = renderApp("/build", { role: "builder", signedIn: true }, {
      listSecurityFindings: async () => {
        await gate;
        return base.listSecurityFindings();
      },
    });
    await screen.findByRole("heading", { name: "DPE Guided Platform Builder" });
    await next(7);
    await userEvent.click(screen.getByRole("button", { name: "Create plan" }));
    await screen.findByText(/ID: run-/);
    await next(1);
    const request = screen.getByRole("button", { name: "Request approval" });
    expect(request).toBeDisabled();
    expect(screen.getByText("Waiting for security findings")).toBeInTheDocument();
    release();
    await waitFor(() => expect(request).toBeEnabled());
    expect(screen.getByText(/6 to add, 1 to change, 0 to destroy/)).toBeInTheDocument();
    expect(screen.getByText(/1240 USD per month/)).toBeInTheDocument();
    expect(screen.getByText(/Public access block not enforced/)).toBeInTheDocument();
    expect(screen.getByLabelText("Blueprint JSON")).toBeInTheDocument();
    await expectNoAxeViolations(container);
  });
  it("keeps Request approval disabled while the review has no plan", async () => {
    renderApp("/build", { role: "builder", signedIn: true });
    await screen.findByRole("heading", { name: "DPE Guided Platform Builder" });
    await next(8);
    expect(screen.getByRole("button", { name: "Request approval" })).toBeDisabled();
  });
  it("shows the blueprint topology in the preview step with unknown health", async () => {
    renderApp("/build", { role: "builder", signedIn: true });
    await screen.findByRole("heading", { name: "DPE Guided Platform Builder" });
    await next(6);
    expect(screen.getByRole("button", { name: "streaming on aws, health unknown" })).toBeInTheDocument();
  });
  it("disables writes for a suspended tenant", async () => {
    renderApp("/build", { role: "admin", tenantStatus: "suspended", signedIn: true });
    await screen.findByText(/This tenant is suspended/);
    await next(4);
    expect(screen.getByRole("button", { name: "Verify account" })).toBeDisabled();
    await next(4);
    expect(screen.getByRole("button", { name: "Request approval" })).toBeDisabled();
  });
});
