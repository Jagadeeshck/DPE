import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MOCK_TOTP_CODE } from "../api/mockAuth";
import { setPrefersDark } from "../test/matchMedia";
import { expectNoAxeViolations } from "../test/axe";
import { renderApp } from "../test/render";

const pw = () => `pw-${crypto.randomUUID()}`;
async function toPassword(identity: string) {
  await userEvent.type(await screen.findByLabelText("Email or tenant"), identity);
  await userEvent.click(screen.getByRole("button", { name: "Continue" }));
  await screen.findByLabelText("Username");
}
async function login(user: string) {
  await userEvent.type(screen.getByLabelText("Username"), user);
  await userEvent.type(screen.getByLabelText("Password"), pw());
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

describe.each([
  ["light", false],
  ["dark", true],
])("sign-in steps accessibility in %s theme", (_name, dark) => {
  it("identify, password, change, MFA, enrol and recovery steps have no axe violations", async () => {
    setPrefersDark(dark);
    const { container, unmount } = renderApp("/signin", { signedIn: false });
    await screen.findByLabelText("Email or tenant");
    await expectNoAxeViolations(container);
    await toPassword("acme-demo");
    await expectNoAxeViolations(container);
    await login("new-user");
    await screen.findByLabelText("Confirm new password");
    await expectNoAxeViolations(container);
    unmount();

    const mfa = renderApp("/signin", { signedIn: false });
    await toPassword("acme-demo");
    await login("mfa-user");
    await screen.findByLabelText("Authenticator code");
    await expectNoAxeViolations(mfa.container);
    mfa.unmount();

    const enrol = renderApp("/signin", { signedIn: false });
    await toPassword("enrol-mfa");
    await login("alice");
    await screen.findByText(/Setup key/);
    await expectNoAxeViolations(enrol.container);
    await userEvent.type(screen.getByLabelText("Authenticator code"), MOCK_TOTP_CODE);
    await userEvent.click(screen.getByRole("button", { name: "Verify and continue" }));
    await screen.findByRole("list", { name: "Recovery codes" });
    await expectNoAxeViolations(enrol.container);
  }, 60_000);
});
