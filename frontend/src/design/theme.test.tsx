import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setPrefersDark } from "../test/matchMedia";
import { ThemeProvider, useTheme } from "./ThemeProvider";

function Probe() {
  const { theme, choice, toggle } = useTheme();
  return (
    <button onClick={toggle}>
      {theme}/{choice}
    </button>
  );
}

describe("ThemeProvider", () => {
  it("defaults to the OS preference", () => {
    setPrefersDark(true);
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    );
    expect(screen.getByRole("button")).toHaveTextContent("dark/system");
    expect(document.documentElement).toHaveAttribute("data-theme", "dark");
    expect(document.documentElement.style.getPropertyValue("--dpe-bg")).toBe("#0B1220");
  });

  it("follows OS changes while the choice is system", () => {
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    );
    expect(document.documentElement).toHaveAttribute("data-theme", "light");
    act(() => setPrefersDark(true));
    expect(document.documentElement).toHaveAttribute("data-theme", "dark");
  });

  it("a stored choice wins over the OS preference", () => {
    setPrefersDark(true);
    window.localStorage.setItem("dpe.theme", "light");
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    );
    expect(screen.getByRole("button")).toHaveTextContent("light/light");
  });

  it("toggle writes localStorage and data-theme", async () => {
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    );
    await userEvent.click(screen.getByRole("button"));
    expect(window.localStorage.getItem("dpe.theme")).toBe("dark");
    expect(document.documentElement).toHaveAttribute("data-theme", "dark");
    expect(document.documentElement.style.getPropertyValue("--dpe-status-healthy")).toBe("#4ADE80");
  });
});
