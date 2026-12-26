import type { MfaEnrolment } from "../../api/types";
import { QrCode } from "./QrCode";
/** The QR code, the manual key and the plain link for an authenticator app. All of it is shown once. */
export function MfaSetup({ enrolment }: { enrolment: MfaEnrolment }) {
  return (
    <div>
      <QrCode value={enrolment.otpauth_uri} label="QR code for your authenticator app" />
      <p>Scan the code with your authenticator app, or enter the key by hand.</p>
      <p>
        Setup key: <code>{enrolment.secret}</code>
      </p>
    </div>
  );
}
