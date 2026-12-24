import type { ProviderInfo } from "../../api/types";

export const PREVIEW_LABEL = "Preview: not yet validated on a real account";

/** True only for an explicit `validated: false`. A backend that omits the field shows no badge. */
export function isPreview(provider?: Pick<ProviderInfo, "validated">): boolean {
  return provider?.validated === false;
}

/** Marks a provider that is not yet validated on a real account. */
export function PreviewBadge() {
  return (
    <span className="dpe-badge dpe-badge--preview" role="img" aria-label={PREVIEW_LABEL}>
      Preview
    </span>
  );
}
