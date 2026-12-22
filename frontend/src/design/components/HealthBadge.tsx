import { useId, useState } from "react";
import type { HealthState, HealthStatus } from "../../api/types";

const GLYPH: Record<HealthState, string> = {
  healthy: "\u25CF",
  degraded: "\u25B2",
  unhealthy: "\u25A0",
  unknown: "?",
};

/** Never defaults to healthy: a missing observation renders as "unknown" with "no data". */
export function HealthBadge({ health }: { health?: HealthStatus }) {
  const state: HealthState = health?.state ?? "unknown";
  const evidence = health?.evidence ?? [];
  const [open, setOpen] = useState(false);
  const listId = useId();
  return (
    <span className={`dpe-health dpe-health--${state}`}>
      <span className="dpe-badge dpe-health__badge">
        <span className="dpe-health__dot" aria-hidden="true">
          {GLYPH[state]}
        </span>
        {state}
      </span>
      {evidence.length > 0 ? (
        <>
          <button
            type="button"
            className="dpe-button dpe-button--ghost"
            aria-expanded={open}
            aria-controls={listId}
            onClick={() => setOpen(!open)}
          >
            Evidence
          </button>
          {open ? (
            <ul id={listId} className="dpe-health__evidence">
              {evidence.map((e) => (
                <li key={`${e.source}-${e.metric}-${e.observed_at}`}>
                  {e.metric}: source {e.source}, observed {e.observed_at}
                </li>
              ))}
            </ul>
          ) : null}
        </>
      ) : (
        <span className="dpe-field__hint">no data</span>
      )}
    </span>
  );
}
