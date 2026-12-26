import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";
import { useClient } from "../../api/client";
import { describeError } from "../../api/errors";
import type { MfaEnrolment, MfaStatus } from "../../api/types";
import { useSession } from "../../auth/SessionProvider";
import { Button, Card, Field, StatusBanner } from "../../design";
import { MfaSetup } from "./MfaSetup";
/** The signed-in user's own profile. MFA is optional here unless the tenant requires it for the user's role. */
export default function ProfilePage() {
  const client = useClient();
  const { me } = useSession();
  const [status, setStatus] = useState<MfaStatus | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const [enrolment, setEnrolment] = useState<MfaEnrolment | null>(null);
  const [code, setCode] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);
  const [removing, setRemoving] = useState(false);
  const [useRecovery, setUseRecovery] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      setStatus(await client.mfaStatus());
    } catch {
      setUnavailable(true); // for example a user who signs in through an identity provider has no local MFA
    }
  }, [client]);
  useEffect(() => {
    void load();
  }, [load]);
  const start = async () => {
    setError(null);
    try {
      setEnrolment(await client.mfaEnroll());
    } catch (e) {
      setError(describeError(e));
    }
  };
  const confirm = async (e: FormEvent) => {
    e.preventDefault();
    const sent = code.trim();
    setCode("");
    setError(null);
    try {
      const result = await client.mfaVerify({ code: sent });
      if (result.step === "enrolled") {
        setCodes(result.recovery_codes);
        setEnrolment(null);
        await load();
      }
    } catch {
      setError("The code was not accepted. Check the code and try again.");
    }
  };
  const remove = async (e: FormEvent) => {
    e.preventDefault();
    const sent = code.trim();
    setCode("");
    setError(null);
    try {
      await client.mfaDisable(useRecovery ? { recovery_code: sent } : { code: sent });
      setRemoving(false);
      await load();
    } catch (err) {
      setError(describeError(err));
    }
  };
  return (
    <>
      <h1>Profile</h1>
      <p>{me ? `Signed in as ${me.user_id} (${me.role}).` : null}</p>
      <Card title="Multi-factor authentication">
        {unavailable ? <p>Multi-factor authentication is managed by your identity provider.</p> : null}
        {status && !status.enrolled && !enrolment && !codes ? (
          <>
            <p>
              {status.required_by_policy
                ? "Your tenant requires an authenticator app for your role."
                : "Optional. Add an authenticator app to protect your account."}
            </p>
            <Button onClick={() => void start()}>Set up authenticator</Button>
          </>
        ) : null}
        {enrolment ? (
          <form onSubmit={(e) => void confirm(e)} aria-label="Confirm authenticator">
            <MfaSetup enrolment={enrolment} />
            <Field label="Authenticator code to confirm">
              <input type="text" inputMode="numeric" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} />
            </Field>
            <Button type="submit" variant="primary" disabled={!code}>
              Confirm
            </Button>
          </form>
        ) : null}
        {codes ? (
          <div>
            <StatusBanner tone="warning">Save these recovery codes now. Each works once, and they are not shown again.</StatusBanner>
            <ul aria-label="Recovery codes">
              {codes.map((c) => (
                <li key={c}>
                  <code>{c}</code>
                </li>
              ))}
            </ul>
            <Button onClick={() => setCodes(null)}>I have saved these codes</Button>
          </div>
        ) : null}
        {status?.enrolled && !codes ? (
          <>
            <p>An authenticator app is set up for your account.</p>
            {status.required_by_policy ? (
              <p className="dpe-field__hint">It is required for your account or role, so it cannot be removed.</p>
            ) : removing ? (
              <form onSubmit={(e) => void remove(e)} aria-label="Remove authenticator">
                <Field label={useRecovery ? "Recovery code" : "Authenticator code"}>
                  <input type="text" inputMode={useRecovery ? "text" : "numeric"} autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} />
                </Field>
                <Button type="submit" variant="primary" disabled={!code}>
                  Remove authenticator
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
            ) : (
              <Button onClick={() => setRemoving(true)}>Remove authenticator</Button>
            )}
          </>
        ) : null}
        {error ? <StatusBanner tone="error">{error}</StatusBanner> : null}
      </Card>
    </>
  );
}
