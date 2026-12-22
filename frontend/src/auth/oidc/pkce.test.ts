import { base64UrlDecode, base64UrlEncode, createCodeChallenge, createCodeVerifier, randomString } from "./pkce";

describe("PKCE", () => {
  it("matches the S256 test vector of RFC 7636 appendix B", async () => {
    expect(await createCodeChallenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk")).toBe(
      "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
    );
  });

  it("creates verifiers of 43 unreserved characters that differ each time", () => {
    const a = createCodeVerifier();
    const b = createCodeVerifier();
    expect(a).toMatch(/^[A-Za-z0-9_-]{43}$/);
    expect(a).not.toBe(b);
  });

  it("creates a challenge without padding or url-unsafe characters", async () => {
    const challenge = await createCodeChallenge(createCodeVerifier());
    expect(challenge).toMatch(/^[A-Za-z0-9_-]{43}$/);
  });

  it("round-trips base64url", () => {
    const bytes = Uint8Array.from([0, 250, 251, 252, 253, 254, 255, 1]);
    expect(base64UrlDecode(base64UrlEncode(bytes))).toEqual(bytes);
    expect(base64UrlEncode(bytes)).not.toMatch(/[+/=]/);
  });

  it("draws random strings of the requested size", () => {
    expect(randomString(16)).toMatch(/^[A-Za-z0-9_-]{22}$/);
  });
});
