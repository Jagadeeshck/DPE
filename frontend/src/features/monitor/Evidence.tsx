import type { HealthStatus } from "../../api/types";
/** Evidence source and observed time as plain text, or "no data". */
export function EvidenceText({ health }: { health?: HealthStatus }) {
  const items = health?.evidence ?? [];
  if (items.length === 0) return <span>no data</span>;
  return (
    <>
      {items.map((e) => (
        <span key={`${e.source}-${e.metric}-${e.observed_at}`} className="dpe-evidence">
          {e.metric}: source {e.source}, observed {e.observed_at}
        </span>
      ))}
    </>
  );
}
