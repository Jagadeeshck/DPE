import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { renderApp } from "../test/render";
import { fuzzyMatch } from "./CommandPalette";
describe("command palette", () => {
  it("matches fuzzily", () => {
    expect(fuzzyMatch("gtb", "Go to Build")).toBe(true);
    expect(fuzzyMatch("xyz", "Go to Build")).toBe(false);
  });
  it("opens with Ctrl+K, filters, navigates with Enter and returns focus on Escape", async () => {
    renderApp("/", { role: "admin", signedIn: true });
    await screen.findByRole("heading", { name: "Command center" });
    await userEvent.keyboard("{Control>}k{/Control}");
    const input = screen.getByRole("combobox", { name: "Search pages and actions" });
    expect(input).toHaveFocus();
    await userEvent.type(input, "build");
    const options = screen.getAllByRole("option");
    expect(options).toHaveLength(1);
    expect(input).toHaveAttribute("aria-activedescendant", options[0].id);
    await userEvent.keyboard("{Enter}");
    expect(await screen.findByRole("heading", { name: "DPE Guided Platform Builder" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
  it("moves the active option with arrow keys and closes with Escape", async () => {
    renderApp("/", { role: "admin", signedIn: true });
    await screen.findByRole("heading", { name: "Command center" });
    await userEvent.click(screen.getByRole("button", { name: /Search \(Ctrl\+K\)/ }));
    const input = screen.getByRole("combobox");
    await userEvent.keyboard("{ArrowDown}");
    const options = screen.getAllByRole("option");
    expect(options[1]).toHaveAttribute("aria-selected", "true");
    expect(input).toHaveAttribute("aria-activedescendant", options[1].id);
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(screen.getByRole("button", { name: /Search \(Ctrl\+K\)/ })).toHaveFocus();
  });
  it("omits routes the role cannot access", async () => {
    renderApp("/", { role: "viewer", signedIn: true });
    await screen.findByRole("heading", { name: "Command center" });
    await userEvent.keyboard("{Control>}k{/Control}");
    const labels = screen.getAllByRole("option").map((o) => o.textContent);
    expect(labels).toContain("Go to Home");
    expect(labels).not.toContain("Go to Build");
    expect(labels).not.toContain("Go to Approvals");
    expect(labels).toEqual(expect.arrayContaining(["Toggle theme", "About DPE", "Sign out"]));
  });
  it("collapses the nav behind a menu button", async () => {
    renderApp("/", { role: "admin", signedIn: true });
    const menu = await screen.findByRole("button", { name: "Menu" });
    expect(menu).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(menu);
    expect(menu).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("navigation", { name: "Primary" })).toHaveClass("dpe-nav--open");
  });
});
