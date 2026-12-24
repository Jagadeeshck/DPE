import { useState } from "react";
import type { FormEvent } from "react";
import { useClient } from "../../api/client";
import { describeError } from "../../api/errors";
import type { MfaEnrolment } from "../../api/types";
import { Button, Card, Field, StatusBanner } from "../../design";

/** Enrols the signed-in admin in TOTP. The key and the recovery codes are shown once and never stored. */
export default function MfaEnrolPanel() {
  const client = useClient();
  const [enrolment, setEnrolment] = useState<MfaEnrolment | null>(null);
  const [code, setCode] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const start = async () => {
    setError(null);
    setCodes(null);
    try {
      setEnrolment(await client.mfaEnroll());
    } catch (e) {
      setError(describeError(e));
    }
  };
  const verify = async (e: FormEvent) => {
    e.preventDefault();
    const sent = code.trim();
    setCode("");
    setError(null);
    try {
      const result = await client.mfaVerify({ code: sent });
      if (result.step === "enrolled") {
        setCodes(result.recovery_codes);
        setEnrolment(null);
      }
    } catch {
      setError("The code was not accepted. Check the code and try again.");
    }
  };

  return (
    <Card title="Multi-factor authentication">
      <p>Protect your own account with an authenticator app.</p>
      {!enrolment && !codes ? <Button onClick={() => void start()}>Set up authenticator</Button> : null}
      {enrolment ? (
        <form onSubmit={(e) => void verify(e)} aria-label="Confirm authenticator">
          <p>
            Setup key: <code>{enrolment.secret}</code>
          </p>
          <p className="dpe-field__hint">{enrolment.otpauth_uri}</p>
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
      {error ? <StatusBanner tone="error">{error}</StatusBanner> : null}
    </Card>
  );
}
