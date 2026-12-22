import { screen } from "@testing-library/react";
import { setPrefersDark } from "../test/matchMedia";
import { expectNoAxeViolations } from "../test/axe";
import { renderApp } from "../test/render";

describe.each([
  ["light", false],
  ["dark", true],
])("accessibility in %s theme", (_name, dark) => {
  it("sign-in page has no axe violations", async () => {
    setPrefersDark(dark);
    const { container } = renderApp("/signin", { signedIn: false });
    await screen.findByRole("heading", { name: "Sign in to DPE" });
    await expectNoAxeViolations(container);
  });

  it("app shell has no axe violations", async () => {
    setPrefersDark(dark);
    const { container } = renderApp("/", { role: "admin", signedIn: true });
    await screen.findByText("lake-raw");
    await expectNoAxeViolations(container);
  });
});
