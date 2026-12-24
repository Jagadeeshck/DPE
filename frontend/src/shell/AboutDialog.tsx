import { version } from "../../package.json";
import { Dialog, OWNER, PRODUCT, notice } from "../design";
import { formatLicenseDate } from "../features/monitor/LicenseBanner";
import { useObservabilityStatus } from "../features/monitor/useObservabilityStatus";

export const APP_VERSION: string = version;

export function AboutDialog({ onClose }: { onClose: () => void }) {
  const { status } = useObservabilityStatus();
  const backend = status ? `${status.backend} ${status.version ?? "unknown"}` : "unknown";
  return (
    <Dialog title="About DPE" onClose={onClose}>
      <p>
        <strong>{PRODUCT}</strong>
      </p>
      <p>Version {APP_VERSION}</p>
      <p>Observability backend: {backend}</p>
      {status?.mode && <p>Elasticsearch mode: {status.mode}</p>}
      {status?.pilot_only && <p>Pilot only, not for production.</p>}
      {status?.license && (
        <>
          <p>License type: {status.license.type}</p>
          <p>License status: {status.license.status}</p>
          <p>License expires: {formatLicenseDate(status.license.expires_at)}</p>
        </>
      )}
      <p>Owned by {OWNER}.</p>
      <p>{notice()}</p>
    </Dialog>
  );
}
