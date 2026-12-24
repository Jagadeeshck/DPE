import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { notice } from "../design";
import { setPrefersDark } from "../test/matchMedia";
import { renderApp } from "../test/render";

describe("shell", () => {
  it("shows the logo, tenant badge from the session and the footer notice", async () => {
    renderApp("/", { role: "admin", signedIn: true });
    const logo = await screen.findByAltText("KJC InfoTech");
    expect(logo).toHaveAttribute("data-variant", "light");
    expect(screen.getByText(/Tenant acme-demo · admin/)).toBeInTheDocument();
    expect(within(screen.getByRole("contentinfo")).getByText(notice())).toBeInTheDocument();
  });

  it("uses the dark logo variant in the dark theme", async () => {
    setPrefersDark(true);
    renderApp("/");
    expect(await screen.findByAltText("KJC InfoTech")).toHaveAttribute("data-variant", "dark");
  });

  it("opens About with the notice and closes with Escape", async () => {
    renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: "About" }));
    const dialog = screen.getByRole("dialog", { name: "About DPE" });
    expect(within(dialog).getByText(notice())).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("shows the observability backend and version in About", async () => {
    renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: "About" }));
    const dialog = screen.getByRole("dialog", { name: "About DPE" });
    expect(await within(dialog).findByText("Observability backend: elasticsearch 9.6.0")).toBeInTheDocument();
  });

  it("shows unknown in About when the observability status is unavailable", async () => {
    renderApp("/", { signedIn: true }, { getObservabilityStatus: async () => Promise.reject(new Error("down")) });
    await userEvent.click(await screen.findByRole("button", { name: "About" }));
    const dialog = screen.getByRole("dialog", { name: "About DPE" });
    expect(within(dialog).getByText("Observability backend: unknown")).toBeInTheDocument();
  });

  it("hides Build from a viewer and shows it to an admin", async () => {
    const viewer = renderApp("/", { role: "viewer", signedIn: true });
    await screen.findByRole("navigation", { name: "Primary" });
    expect(screen.getByRole("link", { name: "Home" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Build" })).not.toBeInTheDocument();
    viewer.unmount();
    renderApp("/", { role: "admin", signedIn: true });
    expect(await screen.findByRole("link", { name: "Build" })).toBeInTheDocument();
  });

  it("redirects a viewer from /build to the forbidden page", async () => {
    renderApp("/build", { role: "viewer", signedIn: true });
    expect(await screen.findByRole("heading", { name: "Not permitted" })).toBeInTheDocument();
  });

  it("redirects a signed-out user to sign-in and signs in with demo mode", async () => {
    renderApp("/build", { signedIn: false });
    expect(await screen.findByRole("heading", { name: "Sign in to DPE" })).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Demo role"), "builder");
    await userEvent.click(screen.getByRole("button", { name: "Continue in demo mode" }));
    await waitFor(() => expect(screen.getByRole("heading", { name: "DPE Guided Platform Builder" })).toBeInTheDocument());
  });

  it("shows a read-only banner for a suspended tenant and disables writes", async () => {
    renderApp("/build", { role: "admin", tenantStatus: "suspended", signedIn: true });
    expect(await screen.findByText(/This tenant is suspended/)).toBeInTheDocument();
    for (let i = 0; i < 7; i++) await userEvent.click(screen.getByText("Next"));
    expect(screen.getByRole("button", { name: "Create plan" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Validate blueprint" })).toBeDisabled();
  });

  it("shows unknown health for a resource without evidence", async () => {
    renderApp("/");
    const row = (await screen.findByText("lake-raw")).closest("tr") as HTMLElement;
    expect(within(row).getByText("unknown")).toBeInTheDocument();
    expect(within(row).getByText("no data")).toBeInTheDocument();
  });
});
