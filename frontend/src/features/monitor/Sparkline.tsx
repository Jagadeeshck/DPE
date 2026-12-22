import { Table } from "../../design";
import type { MetricSeries } from "../../api/types";
const W = 240;
const H = 48;
/** Simple SVG line with a table alternative. */
export function Sparkline({ series }: { series: MetricSeries }) {
  const values = series.points.map((p) => p.value);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const step = series.points.length > 1 ? W / (series.points.length - 1) : 0;
  const path = series.points
    .map((p, i) => `${(i * step).toFixed(1)},${(H - ((p.value - min) / span) * (H - 4) - 2).toFixed(1)}`)
    .join(" ");
  return (
    <div>
      <svg
        className="dpe-spark"
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={`${series.metric}, ${series.points.length} points from ${min} to ${max} ${series.unit ?? ""}`.trim()}
      >
        <polyline className="dpe-spark__line" points={path} fill="none" />
      </svg>
      <p className="dpe-field__hint">
        Source {series.source}, observed {series.observed_at}
      </p>
      <details>
        <summary>Show as table</summary>
        <Table
          caption={`${series.metric} values`}
          columns={[
            { key: "ts", header: "Time", render: (p) => p.ts },
            { key: "value", header: `Value${series.unit ? ` (${series.unit})` : ""}`, render: (p) => p.value },
          ]}
          rows={series.points}
          rowKey={(p) => p.ts}
        />
      </details>
    </div>
  );
}
