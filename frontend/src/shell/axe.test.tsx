import { screen } from "@testing-library/react";
import { OidcClient } from "../auth/oidc/oidcClient";
import { createFakeAuthority, TEST_CONFIG } from "../test/fakeAuthority";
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

  it("sign-in page with SSO has no axe violations", async () => {
    setPrefersDark(dark);
    const oidc = new OidcClient(TEST_CONFIG, { fetch: createFakeAuthority().fetch, navigate: () => undefined });
    const { container } = renderApp("/signin", { signedIn: false }, {}, { oidc });
    await screen.findByRole("button", { name: "Sign in with SSO" });
    await expectNoAxeViolations(container);
  });
  it("sign-in callback error has no axe violations", async () => {
    setPrefersDark(dark);
    const oidc = new OidcClient(TEST_CONFIG, { fetch: createFakeAuthority().fetch, navigate: () => undefined });
    const { container } = renderApp("/auth/callback?code=x&state=y", { signedIn: false }, {}, { oidc });
    await screen.findByRole("link", { name: "Back to sign in" });
    await expectNoAxeViolations(container);
  });
  it("app shell has no axe violations", async () => {
    setPrefersDark(dark);
    const { container } = renderApp("/", { role: "admin", signedIn: true });
    await screen.findByText("lake-raw");
    await expectNoAxeViolations(container);
  });
});
