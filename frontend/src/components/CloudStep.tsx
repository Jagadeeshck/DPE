import type { BuilderState } from "../api/types";
export function CloudStep({
  state,
  setState,
}: {
  state: BuilderState;
  setState: (s: BuilderState) => void;
}) {
  return (
    <div>
      <h3>Cloud</h3>
      <select
        aria-label="cloud provider"
        value={state.cloudProvider}
        onChange={(e) =>
          setState({
            ...state,
            cloudProvider: e.target.value as BuilderState["cloudProvider"],
          })
        }
      >
        <option value="aws">AWS</option>
        <option value="gcp">GCP</option>
        <option value="azure">Azure</option>
      </select>
    </div>
  );
}
