import type { BuilderState, ProviderInfo } from "../api/types";
import { PreviewBadge, isPreview } from "../design";
import { COMPONENT_TYPE, modesFor } from "../state/builder";
const FALLBACK = ["aws", "gcp", "azure"];
export function CloudStep({
  state,
  setState,
  providers,
}: {
  state: BuilderState;
  setState: (s: BuilderState) => void;
  /** Capabilities from GET /v1/providers. Unsupported components are switched off on change. */
  providers?: ProviderInfo[];
}) {
  const ids = providers?.length ? providers.map((p) => p.provider_id) : FALLBACK;
  const preview = (id: string) => isPreview(providers?.find((p) => p.provider_id === id));
  const choose = (cloud: string) => {
    const components = { ...state.components };
    for (const key of Object.keys(components) as Array<keyof BuilderState["components"]>) {
      if (providers && modesFor(providers, cloud, COMPONENT_TYPE[key]).length === 0) components[key] = false;
    }
    setState({ ...state, cloudProvider: cloud as BuilderState["cloudProvider"], components });
  };
  return (
    <div>
      <h2>Cloud</h2>
      <select aria-label="cloud provider" value={state.cloudProvider} onChange={(e) => choose(e.target.value)}>
        {ids.map((id) => (
          <option key={id} value={id}>
            {id.toUpperCase()}
            {preview(id) ? " (Preview)" : ""}
          </option>
        ))}
      </select>
      {preview(state.cloudProvider) ? <PreviewBadge /> : null}
    </div>
  );
}
