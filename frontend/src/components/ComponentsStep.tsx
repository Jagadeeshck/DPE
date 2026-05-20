import type { BuilderState } from "../api/types";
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
}: {
  state: BuilderState;
  setState: (s: BuilderState) => void;
}) {
  return (
    <div>
      <h3>Components</h3>
      {keys.map(([k, l]) => (
        <label key={k}>
          <input
            type="checkbox"
            checked={state.components[k]}
            onChange={(e) =>
              setState({
                ...state,
                components: { ...state.components, [k]: e.target.checked },
              })
            }
          />
          {l}
        </label>
      ))}
    </div>
  );
}
