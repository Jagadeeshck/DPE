import type { BuilderState, ProviderInfo } from "../api/types";
import { COMPONENT_TYPE, modesFor } from "../state/builder";
const keys: [keyof BuilderState["components"], string][] = [
  ["kafka", "Streaming / Kafka"],
  ["rdbms", "RDBMS"],
  ["elasticsearch", "Search / Elasticsearch/OpenSearch"],
  ["objectStorage", "Object storage"],
  ["spark", "Spark"],
  ["observability", "Observability"],
];
export function ComponentsStep({
  state,
  setState,
  providers,
}: {
  state: BuilderState;
  setState: (s: BuilderState) => void;
  providers?: ProviderInfo[];
}) {
  return (
    <div>
      <h3>Components</h3>
      {keys.map(([k, l]) => {
        const modes = modesFor(providers, state.cloudProvider, COMPONENT_TYPE[k]);
        const supported = modes.length > 0;
        return (
          <div key={k}>
            <label>
              <input
                type="checkbox"
                checked={state.components[k] && supported}
                disabled={!supported}
                onChange={(e) =>
                  setState({
                    ...state,
                    components: { ...state.components, [k]: e.target.checked },
                  })
                }
              />
              {l}
            </label>
            {providers ? (
              <span className="dpe-field__hint">
                {" "}
                {supported
                  ? `Modes on ${state.cloudProvider}: ${modes.join(", ")}`
                  : `Not available on ${state.cloudProvider}`}
              </span>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}
