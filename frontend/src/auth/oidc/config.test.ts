import { readOidcConfig } from "./config";

describe("readOidcConfig", () => {
  const base = { VITE_DPE_OIDC_AUTHORITY: "https://idp.test", VITE_DPE_OIDC_CLIENT_ID: "dpe-console" };

  it("needs an authority and a client id", () => {
    expect(readOidcConfig({}, "https://dpe.test")).toBeNull();
    expect(readOidcConfig({ VITE_DPE_OIDC_AUTHORITY: "https://idp.test" }, "https://dpe.test")).toBeNull();
    expect(readOidcConfig({ VITE_DPE_OIDC_CLIENT_ID: "x" }, "https://dpe.test")).toBeNull();
  });

  it("defaults the redirect URI, scope and bearer", () => {
    expect(readOidcConfig(base, "https://dpe.test")).toEqual({
      authority: "https://idp.test",
      clientId: "dpe-console",
      redirectUri: "https://dpe.test/auth/callback",
      postLogoutRedirectUri: "https://dpe.test/signin",
      scope: "openid profile email",
      bearer: "access_token",
    });
  });

  it("takes overrides and is off in mock mode", () => {
    const cfg = readOidcConfig(
      { ...base, VITE_DPE_OIDC_REDIRECT_URI: "https://app.test/cb", VITE_DPE_OIDC_SCOPE: "openid", VITE_DPE_OIDC_BEARER: "id_token" },
      "https://dpe.test",
    );
    expect(cfg).toMatchObject({ redirectUri: "https://app.test/cb", scope: "openid", bearer: "id_token" });
    expect(readOidcConfig({ ...base, VITE_DPE_USE_MOCK: "true" }, "https://dpe.test")).toBeNull();
  });
});
