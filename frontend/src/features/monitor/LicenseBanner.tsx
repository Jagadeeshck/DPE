import type { ObservabilityStatus } from "../../api/types";
import { StatusBanner } from "../../design";
const DAY_MS = 86_400_000;
const REASON_TEXT: Record<string, string> = {
  version_unsupported: "the Elasticsearch version is below 9.6",
  license_basic: "the Elasticsearch license is basic",
  license_expired: "the Elasticsearch license has expired",
  license_unknown: "the Elasticsearch license could not be read",
};
/** UTC calendar date (YYYY-MM-DD), the same form the API returns timestamps in. */
export function formatLicenseDate(iso: string | null | undefined): string {
  return iso ? iso.slice(0, 10) : "none";
}
/** Whole days from `now` until `iso`, rounded up. Null when there is no date. */
function daysLeft(iso: string | null | undefined, now: number): number | null {
  if (!iso) return null;
  const end = Date.parse(iso);
  return Number.isNaN(end) ? null : Math.max(0, Math.ceil((end - now) / DAY_MS));
}
/** License notice for the monitor screens. Renders nothing for an old API, an external mode, or a healthy paid license. */
export function LicenseBanner({ status, now = Date.now() }: { status: ObservabilityStatus | null; now?: number }) {
  const license = status?.license;
  if (!status || !license) return null;
  const expiry = formatLicenseDate(license.expires_at);
  const off = Object.entries(status.capability_reasons ?? {});
  const why = off.length
    ? ` ${off.map(([feature, reason]) => `${feature}: ${REASON_TEXT[reason] ?? reason}`).join("; ")}.`
    : "";
  if (license.status === "expired") {
    return (
      <StatusBanner tone="error">
        The Elasticsearch {license.type} license expired on {expiry}. Existing data stays visible.{why}
      </StatusBanner>
    );
  }
  if (license.type === "basic") {
    return (
      <StatusBanner tone="error">
        The Elasticsearch license is basic. Existing data stays visible.{why}
      </StatusBanner>
    );
  }
  if (license.type === "trial" && license.status === "active") {
    const days = daysLeft(license.expires_at, now);
    const left = days === null ? "" : ` (${days} ${days === 1 ? "day" : "days"} left)`;
    return (
      <StatusBanner tone="warning">
        Elasticsearch trial license active until {expiry}
        {left}.{status.pilot_only ? " Pilot only, not for production." : ""}
      </StatusBanner>
    );
  }
  return null;
}
