import type { BuilderState } from "../api/types";
export function ProjectStep({
  state,
  setState,
}: {
  state: BuilderState;
  setState: (s: BuilderState) => void;
}) {
  return (
    <div>
      <h3>Project</h3>
      <input
        aria-label="project name"
        value={state.projectName}
        onChange={(e) => setState({ ...state, projectName: e.target.value })}
      />
      <select
        aria-label="environment type"
        value={state.environmentType}
        onChange={(e) =>
          setState({
            ...state,
            environmentType: e.target.value as BuilderState["environmentType"],
          })
        }
      >
        <option value="dev">dev</option>
        <option value="test">test</option>
        <option value="prod">prod</option>
      </select>
    </div>
  );
}
