import { Badge, DataState } from "../../design";
import type { RunView } from "./useRun";
/** Live status and log lines for one run. Logs come from the API already redacted. */
export function RunPanel({ view }: { view: RunView }) {
  return (
    <DataState status={view.status} message={view.status === "empty" ? "No run yet." : undefined}>
      {view.run ? (
        <div aria-live="polite">
          <p>
            Run {view.run.id}: {view.run.action} <Badge>{view.run.status}</Badge>
          </p>
          <pre className="dpe-log" tabIndex={0} aria-label="Run logs">
            {view.logs.length ? view.logs.map((l) => `${l.ts} ${l.level} ${l.message}`).join("\n") : "No log lines yet."}
          </pre>
        </div>
      ) : null}
    </DataState>
  );
}
