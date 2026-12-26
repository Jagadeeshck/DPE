import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { MOCK_TOTP_CODE } from "../../api/mockAuth";
import { renderApp } from "../../test/render";
import { QrCode } from "./QrCode";
describe("QrCode", () => {
  it("draws the value as SVG in the page without any network image", () => {
    const { container } = render(<QrCode value="otpauth://totp/DPE:alice?secret=MOCKSECRET&issuer=DPE" label="QR test" />);
    expect(screen.getByRole("img", { name: "QR test" })).toBeInTheDocument();
    expect(container.querySelector("path")?.getAttribute("d")?.length).toBeGreaterThan(100);
    expect(container.querySelector("img, image, foreignObject")).toBeNull();
  });
});
describe("profile page", () => {
  it("enrols with a QR code and the setup key, then removes the authenticator", async () => {
    renderApp("/profile");
    await userEvent.click(await screen.findByRole("button", { name: "Set up authenticator" }));
    expect(await screen.findByRole("img", { name: "QR code for your authenticator app" })).toBeInTheDocument();
    expect(screen.getByText(/Setup key/)).toBeInTheDocument();
    expect(screen.queryByText(/otpauth:\/\//)).not.toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Authenticator code to confirm"), MOCK_TOTP_CODE);
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByRole("list", { name: "Recovery codes" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "I have saved these codes" }));
    await userEvent.click(await screen.findByRole("button", { name: "Remove authenticator" }));
    await userEvent.type(screen.getByLabelText("Authenticator code"), MOCK_TOTP_CODE);
    await userEvent.click(screen.getByRole("button", { name: "Remove authenticator" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Set up authenticator" })).toBeInTheDocument());
  });
  it("offers no removal when MFA is required, as for a platform operator", async () => {
    renderApp("/profile", { signedIn: true }, {
      mfaStatus: async () => ({ enrolled: true, pending: false, required_by_policy: true }),
    });
    expect(await screen.findByText(/cannot be removed/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove authenticator" })).not.toBeInTheDocument();
  });
  it("shows a generic message for a wrong enrolment code", async () => {
    renderApp("/profile");
    await userEvent.click(await screen.findByRole("button", { name: "Set up authenticator" }));
    await userEvent.type(await screen.findByLabelText("Authenticator code to confirm"), "000000");
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText(/code was not accepted/)).toBeInTheDocument();
  });
  it("lists the Profile entry in the navigation", async () => {
    renderApp("/");
    expect(await screen.findByRole("link", { name: "Profile" })).toBeInTheDocument();
  });
});
