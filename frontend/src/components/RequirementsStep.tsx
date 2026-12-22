import type { BuilderState } from "../api/types";
export function RequirementsStep({
  state,
  setState,
}: {
  state: BuilderState;
  setState: (s: BuilderState) => void;
}) {
  return (
    <div>
      <h2>Requirements</h2>
      <input
        aria-label="data volume"
        type="number"
        value={state.requirements.dataVolumeGbPerDay}
        onChange={(e) =>
          setState({
            ...state,
            requirements: {
              ...state.requirements,
              dataVolumeGbPerDay: Number(e.target.value),
            },
          })
        }
      />
    </div>
  );
}
