import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OidcClient } from "../auth/oidc/oidcClient";
import { MOCK_TOTP_CODE } from "../api/mockAuth";
import { createFakeAuthority, TEST_CONFIG } from "../test/fakeAuthority";
import { renderApp } from "../test/render";

// Generated per run. The mock only checks the length.
const password = () => `pw-${crypto.randomUUID()}`;

async function identify(value: string) {
  await userEvent.type(await screen.findByLabelText("Email or tenant"), value);
  await userEvent.click(screen.getByRole("button", { name: "Continue" }));
}
async function nativeLogin(username: string, pw: string) {
  const user = await screen.findByLabelText("Username");
  await userEvent.clear(user);
  await userEvent.type(user, username);
  await userEvent.type(screen.getByLabelText("Password"), pw);
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

afterEach(() => vi.restoreAllMocks());

describe("realm-aware sign-in", () => {
  it("goes from discover to the native form and signs in", async () => {
    renderApp("/signin", { signedIn: false });
    await identify("alice@acme-demo.example");
    await nativeLogin("alice", password());
    expect(await screen.findByRole("button", { name: "Sign out" })).toBeInTheDocument();
  });

  it("asks for an authenticator code after the password, then signs in", async () => {
    renderApp("/signin", { signedIn: false });
    await identify("acme-demo");
    await nativeLogin("mfa-user", password());
    await userEvent.type(await screen.findByLabelText("Authenticator code"), MOCK_TOTP_CODE);
    await userEvent.click(screen.getByRole("button", { name: "Verify" }));
    expect(await screen.findByRole("button", { name: "Sign out" })).toBeInTheDocument();
  });

  it("accepts a recovery code instead", async () => {
    renderApp("/signin", { signedIn: false });
    await identify("acme-demo");
    await nativeLogin("mfa-user", password());
    await userEvent.click(await screen.findByRole("button", { name: "Use a recovery code" }));
    await userEvent.type(screen.getByLabelText("Recovery code"), "mock-rc-0000");
    await userEvent.click(screen.getByRole("button", { name: "Verify" }));
    expect(await screen.findByRole("button", { name: "Sign out" })).toBeInTheDocument();
  });

  it("forces a password change and checks the confirmation", async () => {
    renderApp("/signin", { signedIn: false });
    await identify("acme-demo");
    const current = password();
    await nativeLogin("new-user", current);
    await screen.findByText(/must choose a new password/);
    await userEvent.type(screen.getByLabelText("Current password"), current);
    await userEvent.type(screen.getByLabelText("New password"), password());
    await userEvent.type(screen.getByLabelText("Confirm new password"), password());
    await userEvent.click(screen.getByRole("button", { name: "Change password" }));
    expect(await screen.findByText("The new passwords do not match.")).toBeInTheDocument();
  });

  it("completes a forced password change", async () => {
    renderApp("/signin", { signedIn: false });
    await identify("acme-demo");
    const current = password();
    await nativeLogin("new-user", current);
    const next = password();
    await userEvent.type(await screen.findByLabelText("Current password"), current);
    await userEvent.type(screen.getByLabelText("New password"), next);
    await userEvent.type(screen.getByLabelText("Confirm new password"), next);
    await userEvent.click(screen.getByRole("button", { name: "Change password" }));
    expect(await screen.findByRole("button", { name: "Sign out" })).toBeInTheDocument();
  });

  it("enrols MFA at sign-in and shows the recovery codes once before the session starts", async () => {
    renderApp("/signin", { signedIn: false });
    await identify("enrol-mfa");
    await nativeLogin("alice", password());
    expect(await screen.findByText(/Setup key/)).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "QR code for your authenticator app" })).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Authenticator code"), MOCK_TOTP_CODE);
    await userEvent.click(screen.getByRole("button", { name: "Verify and continue" }));
    expect(await screen.findByRole("list", { name: "Recovery codes" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Sign out" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "I have saved these codes" }));
    expect(await screen.findByRole("button", { name: "Sign out" })).toBeInTheDocument();
  });

  it("shows one button per OIDC realm and starts the SSO redirect", async () => {
    const navigations: string[] = [];
    const oidc = new OidcClient(TEST_CONFIG, { fetch: createFakeAuthority().fetch, navigate: (url) => navigations.push(url) });
    renderApp("/signin", { signedIn: false }, {}, { oidc });
    await identify("alice@acme-demo.example");
    await userEvent.click(await screen.findByRole("button", { name: "Sign in with corp-sso" }));
    await waitFor(() => expect(navigations).toHaveLength(1));
  });

  it("shows the same form for an unknown domain, without an error or an OIDC button", async () => {
    const oidc = new OidcClient(TEST_CONFIG, { fetch: createFakeAuthority().fetch, navigate: () => undefined });
    renderApp("/signin", { signedIn: false }, {}, { oidc });
    await identify("someone@unknown.example");
    expect(await screen.findByLabelText("Username")).toBeInTheDocument();
    expect(screen.getByLabelText("Password")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Sign in with corp-sso/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows a generic error and clears the password after a failed sign-in", async () => {
    renderApp("/signin", { signedIn: false });
    await identify("acme-demo");
    const pw = password();
    await nativeLogin("nobody", pw);
    expect(await screen.findByText("Sign-in failed. Check the tenant, user name and password.")).toBeInTheDocument();
    expect(screen.queryByText(pw)).not.toBeInTheDocument();
    expect(screen.getByLabelText("Password")).toHaveValue("");
  });

  it("keeps the API token path", async () => {
    renderApp("/signin", { signedIn: false });
    expect(await screen.findByLabelText("API token")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in with token" })).toBeInTheDocument();
  });

  it("writes no token or password to web storage or the console", async () => {
    const spies = (["log", "info", "warn", "error", "debug"] as const).map((m) => vi.spyOn(console, m).mockImplementation(() => undefined));
    renderApp("/signin", { signedIn: false });
    await identify("alice@acme-demo.example");
    const pw = password();
    await nativeLogin("alice", pw);
    await screen.findByRole("button", { name: "Sign out" });
    const everything = JSON.stringify([{ ...localStorage }, { ...sessionStorage }]);
    expect(everything).not.toContain(pw);
    expect(everything).not.toMatch(/mock-access|mock-refresh/);
    const logged = JSON.stringify(spies.flatMap((s) => s.mock.calls));
    expect(logged).not.toContain(pw);
    expect(logged).not.toMatch(/mock-access|mock-refresh/);
    expect(localStorage.length).toBe(0);
  });

  it("signing out revokes the refresh token and returns to sign-in", async () => {
    const logout = vi.fn(async () => undefined);
    renderApp("/signin", { signedIn: false }, { authLogout: logout });
    await identify("alice@acme-demo.example");
    await nativeLogin("alice", password());
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(logout).toHaveBeenCalledWith(expect.stringMatching(/^mock-refresh-/));
    expect(await screen.findByRole("heading", { name: "Sign in to DPE" })).toBeInTheDocument();
  });

  it("refreshes the access token before it expires", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const refresh = vi.fn(async () => ({ step: "complete" as const, access_token: "mock-access-x", token_type: "bearer", expires_in: 900, refresh_token: "mock-refresh-x" }));
      renderApp("/signin", { signedIn: false }, { authRefresh: refresh });
      await identify("alice@acme-demo.example");
      await nativeLogin("alice", password());
      await screen.findByRole("button", { name: "Sign out" });
      await vi.advanceTimersByTimeAsync(721_000);
      expect(refresh).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });
});
