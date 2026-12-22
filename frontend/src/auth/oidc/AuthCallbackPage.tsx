import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { Card, DataState, StatusBanner } from "../../design";
import { Logo } from "../../shell/Logo";
import { useSession } from "../SessionProvider";

/** Route target of the OIDC redirect URI. Completes the code exchange, then opens the page the user came from. */
export default function AuthCallbackPage() {
  const { completeSso, ssoAvailable } = useSession();
  const { search } = useLocation();
  const navigate = useNavigate();
  const started = useRef(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    // The transaction is single use, so a second effect run (React StrictMode) must not repeat the exchange.
    if (started.current || !ssoAvailable) return;
    started.current = true;
    completeSso(search).then(
      (returnTo) => navigate(returnTo, { replace: true }),
      (e: unknown) => setError(e instanceof Error ? e.message : "Sign-in failed."),
    );
  }, [completeSso, ssoAvailable, search, navigate]);

  return (
    <div className="dpe-signin">
      <main id="main" className="dpe-signin__main" tabIndex={-1}>
        <Card as="div" className="dpe-signin__card">
          <Logo height={40} />
          <h1>Signing you in</h1>
          {error ? (
            <>
              <StatusBanner tone="error">{error}</StatusBanner>
              <Link className="dpe-button dpe-button--secondary" to="/signin">
                Back to sign in
              </Link>
            </>
          ) : ssoAvailable ? (
            <DataState status="loading" message="Completing sign-in" />
          ) : (
            <StatusBanner tone="error">SSO is not configured for this console.</StatusBanner>
          )}
        </Card>
      </main>
    </div>
  );
}
