import { useState } from "react";
import type { FormEvent } from "react";
import { Navigate, useLocation } from "react-router-dom";
import type { Role } from "../api/types";
import { useSession } from "../auth/SessionProvider";
import { Button, Card, Field, StatusBanner, notice } from "../design";
import { Logo } from "./Logo";

const DEMO_ROLES: Role[] = ["viewer", "builder", "approver", "admin"];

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
