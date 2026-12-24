import { useState } from "react";
import type { FormEvent } from "react";
import { Navigate, useLocation } from "react-router";
import { useClient } from "../api/client";
import type { AuthDiscovery, MfaEnrolment, Role, TokenBody } from "../api/types";
import { useSession } from "../auth/SessionProvider";
import { Button, Card, Field, StatusBanner, notice } from "../design";
import { Logo } from "./Logo";

const GENERIC_FAILURE = "Sign-in failed. Check your details and try again.";
type Stage = "identify" | "password" | "change" | "mfa" | "enrol" | "recovery";
const DEMO_ROLES: Role[] = ["viewer", "builder", "approver", "admin"];

/**
 * Realm-aware sign-in. Step 1 asks for an email or tenant and calls discover (an unknown input gets the same answer
 * as a known one). Step 2 shows the native form and one button per external OIDC realm. Passwords and codes are
 * cleared from state as soon as they are sent and are never shown again.
 */
function AccountSignIn({ returnTo }: { returnTo: string }) {
  const client = useClient();
  const { signInWithPassword, startSession, ssoAvailable, signInWithSso } = useSession();
  const [stage, setStage] = useState<Stage>("identify");
  const [identity, setIdentity] = useState("");
  const [discovery, setDiscovery] = useState<AuthDiscovery | null>(null);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [code, setCode] = useState("");
  const [useRecovery, setUseRecovery] = useState(false);
  const [mfaToken, setMfaToken] = useState("");
  const [enrolment, setEnrolment] = useState<MfaEnrolment | null>(null);
  const [recoveryCodes, setRecoveryCodes] = useState<string[]>([]);
  const [pending, setPending] = useState<TokenBody | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const isEmail = identity.includes("@");
  const run = async (fn: () => Promise<void>) => {
    setError(null);
    setBusy(true);
    try {
      await fn();
    } catch {
      setError(GENERIC_FAILURE);
    } finally {
      setBusy(false);
    }
  };
  const identify = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const value = identity.trim();
      const found = await client.authDiscover(value.includes("@") ? { email: value } : { tenant: value });
      setDiscovery(found);
      if (value.includes("@")) setUsername(value);
      setStage("password");
    });
  };
  const login = (e: FormEvent) => {
    e.preventDefault();
    const sent = { username, password, tenant: isEmail ? undefined : identity.trim() || undefined };
    setPassword("");
    void run(async () => {
      const result = await signInWithPassword(sent);
      if (result.step === "password_change_required") setStage("change");
      else if (result.step === "mfa_required") {
        setMfaToken(result.mfa_token);
        setStage("mfa");
      } else if (result.step === "mfa_enrol") {
        setMfaToken(result.mfa_token);
        setEnrolment(await client.mfaEnroll(result.mfa_token));
        setStage("enrol");
      }
    });
  };
  const change = (e: FormEvent) => {
    e.preventDefault();
    if (newPassword !== confirm) {
      setError("The new passwords do not match.");
      return;
    }
    const sent = { username, password, new_password: newPassword, tenant: isEmail ? undefined : identity.trim() || undefined };
    setPassword("");
    setNewPassword("");
    setConfirm("");
    void run(async () => {
      const result = await signInWithPassword(sent);
      if (result.step === "mfa_required") {
        setMfaToken(result.mfa_token);
        setStage("mfa");
      } else if (result.step === "mfa_enrol") {
        setMfaToken(result.mfa_token);
        setEnrolment(await client.mfaEnroll(result.mfa_token));
        setStage("enrol");
      } else if (result.step === "password_change_required") {
        setError(GENERIC_FAILURE);
      }
    });
  };
  const verify = (e: FormEvent) => {
    e.preventDefault();
    const sent = useRecovery ? { mfa_token: mfaToken, recovery_code: code.trim() } : { mfa_token: mfaToken, code: code.trim() };
    setCode("");
    void run(async () => {
      const result = await client.mfaVerify(sent);
      if (result.step !== "complete") return;
      if (result.recovery_codes?.length) {
        // The recovery codes are shown once, before the session starts.
        setRecoveryCodes(result.recovery_codes);
        setPending(result);
        setStage("recovery");
      } else {
        await startSession(result);
      }
    });
  };
  const finish = () => {
    const body = pending;
    setPending(null);
    setRecoveryCodes([]);
    if (body) void run(() => startSession(body));
  };
  const oidcRealms = (discovery?.realms ?? []).filter((r) => r.type === "oidc");
  const nativeOn = discovery ? discovery.native_login !== "disabled" : true;
  return (
    <section aria-labelledby="account-signin-title" className="dpe-signin__account">
      <h2 id="account-signin-title">Sign in with your account</h2>
      {stage === "identify" ? (
        <form onSubmit={identify}>
          <Field label="Email or tenant" hint="Enter your work email or your tenant name.">
            <input type="text" autoComplete="username" value={identity} onChange={(e) => setIdentity(e.target.value)} />
          </Field>
          <Button type="submit" variant="primary" disabled={busy || identity.trim().length === 0}>
            Continue
          </Button>
        </form>
      ) : null}
      {stage === "password" ? (
        <>
          {discovery?.native_login === "break_glass_only" ? (
            <StatusBanner tone="info">Local accounts are limited to break-glass users for this tenant.</StatusBanner>
          ) : null}
          {nativeOn ? (
            <form onSubmit={login}>
              <Field label="Username">
                <input type="text" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} />
              </Field>
              <Field label="Password">
                <input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
              </Field>
              <Button type="submit" variant="primary" disabled={busy || !username || !password}>
                Sign in
              </Button>
            </form>
          ) : null}
          {ssoAvailable
            ? oidcRealms.map((r) => (
                <Button key={r.name} onClick={() => void signInWithSso(returnTo)}>
                  {`Sign in with ${r.name}`}
                </Button>
              ))
            : null}
          <Button variant="ghost" onClick={() => setStage("identify")}>
            Use a different email or tenant
          </Button>
        </>
      ) : null}
      {stage === "change" ? (
        <form onSubmit={change}>
          <p>You must choose a new password before you continue.</p>
          <Field label="Current password">
            <input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
          </Field>
          <Field label="New password">
            <input type="password" autoComplete="new-password" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} />
          </Field>
          <Field label="Confirm new password">
            <input type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} />
          </Field>
          <Button type="submit" variant="primary" disabled={busy || !password || !newPassword || !confirm}>
            Change password
          </Button>
        </form>
      ) : null}
      {stage === "enrol" && enrolment ? (
        <form onSubmit={verify}>
          <p>Your account needs a second factor. Add this key to your authenticator app, then enter the code it shows.</p>
          <p>
            Setup key: <code>{enrolment.secret}</code>
          </p>
          <p className="dpe-field__hint">{enrolment.otpauth_uri}</p>
          <Field label="Authenticator code">
            <input type="text" inputMode="numeric" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} />
          </Field>
          <Button type="submit" variant="primary" disabled={busy || !code}>
            Verify and continue
          </Button>
        </form>
      ) : null}
      {stage === "mfa" ? (
        <form onSubmit={verify}>
          <Field label={useRecovery ? "Recovery code" : "Authenticator code"}>
            <input type="text" inputMode={useRecovery ? "text" : "numeric"} autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} />
          </Field>
          <Button type="submit" variant="primary" disabled={busy || !code}>
            Verify
          </Button>
          <Button
            variant="ghost"
            onClick={() => {
              setUseRecovery(!useRecovery);
              setCode("");
            }}
          >
            {useRecovery ? "Use an authenticator code" : "Use a recovery code"}
          </Button>
        </form>
      ) : null}
      {stage === "recovery" ? (
        <div>
          <p>Save these recovery codes now. Each works once, and they are not shown again.</p>
          <ul aria-label="Recovery codes">
            {recoveryCodes.map((c) => (
              <li key={c}>
                <code>{c}</code>
              </li>
            ))}
          </ul>
          <Button variant="primary" onClick={finish}>
            I have saved these codes
          </Button>
        </div>
      ) : null}
      {error ? <StatusBanner tone="error">{error}</StatusBanner> : null}
    </section>
  );
}
export function SignInPage() {
  const { status, signIn, ssoAvailable, signInWithSso } = useSession();
  const location = useLocation();
  const [token, setToken] = useState("");
  const [demoRole, setDemoRole] = useState<Role>("admin");
  const [failed, setFailed] = useState(false);
  const [ssoError, setSsoError] = useState<string | null>(null);
  const mock = import.meta.env.VITE_DPE_USE_MOCK === "true";

  const from = (location.state as { from?: string } | null)?.from;
  if (status === "ready") {
    return <Navigate to={from ?? "/"} replace />;
  }

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const value = token;
    setToken("");
    setFailed(false);
    await signIn(value);
    setFailed(true);
  };

  const sso = async () => {
    setSsoError(null);
    try {
      await signInWithSso(from ?? "/");
    } catch (e) {
      setSsoError(e instanceof Error ? e.message : "Could not start single sign-on.");
    }
  };
  const demo = async () => {
    setFailed(false);
    await signIn(`demo:${demoRole}`);
  };

  return (
    <div className="dpe-signin">
      <a className="dpe-skip-link" href="#main">
        Skip to main content
      </a>
      <main id="main" className="dpe-signin__main" tabIndex={-1}>
        <Card as="div" className="dpe-signin__card">
          <Logo height={40} />
          <h1>Sign in to DPE</h1>
          <p className="dpe-field__hint">DPE (Data Platforms Engine) by KJC InfoTech</p>
          <AccountSignIn returnTo={from ?? "/"} />
          {ssoAvailable ? (
            <Button variant="primary" onClick={sso}>
              Sign in with SSO
            </Button>
          ) : null}
          {ssoError ? <StatusBanner tone="error">{ssoError}</StatusBanner> : null}
          <form onSubmit={submit}>
            <Field label="API token" hint="Kept in memory for this tab only. It is never stored.">
              <input
                type="password"
                autoComplete="off"
                value={token}
                onChange={(e) => setToken(e.target.value)}
              />
            </Field>
            <Button type="submit" variant="primary" disabled={token.length === 0}>
              Sign in with token
            </Button>
          </form>
          {failed && status === "signedOut" ? (
            <StatusBanner tone="error">Sign-in failed. Check the token and try again.</StatusBanner>
          ) : null}
          {mock ? (
            <div className="dpe-signin__demo">
              <Field label="Demo role">
                <select value={demoRole} onChange={(e) => setDemoRole(e.target.value as Role)}>
                  {DEMO_ROLES.map((r) => (
                    <option key={r} value={r}>
                      {r}
                    </option>
                  ))}
                </select>
              </Field>
              <Button onClick={demo}>Continue in demo mode</Button>
            </div>
          ) : null}
        </Card>
      </main>
      <footer className="dpe-footer">{notice()}</footer>
    </div>
  );
}
