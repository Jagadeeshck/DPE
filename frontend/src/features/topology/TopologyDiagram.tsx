import { useState } from "react";
import type { KeyboardEvent } from "react";
import type { HealthState, HealthStatus } from "../../api/types";
import { Button, HealthBadge } from "../../design";
import { columnOf, deriveEdges, orderNodes } from "./edges";
import type { TopologyNode } from "./edges";
const COL_W = 190;
const ROW_H = 76;
const NODE_W = 150;
const NODE_H = 52;
const PAD = 16;
const label = (t: string) => t.replace("_", " ");
export interface TopologyDiagramProps {
  nodes: TopologyNode[];
  /** Health keyed by resource id. A missing entry renders as unknown. */
  health: Record<string, HealthStatus | undefined>;
}
export function TopologyDiagram({ nodes, health }: TopologyDiagramProps) {
  const ordered = orderNodes(nodes);
  const edges = deriveEdges(nodes);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const refs = new Map<string, SVGGElement | null>();
  const stateOf = (n: TopologyNode): HealthState => (n.resourceId ? health[n.resourceId]?.state : undefined) ?? "unknown";
  const healthOf = (n: TopologyNode) => (n.resourceId ? health[n.resourceId] : undefined);
  const rowIndex = new Map<string, number>();
  const perCol: Record<number, number> = {};
  for (const n of ordered) {
    const c = columnOf(n.type);
    rowIndex.set(n.id, perCol[c] ?? 0);
    perCol[c] = (perCol[c] ?? 0) + 1;
  }
  const pos = (n: TopologyNode) => ({ x: PAD + columnOf(n.type) * COL_W, y: PAD + (rowIndex.get(n.id) ?? 0) * ROW_H });
  const maxRows = Math.max(1, ...Object.values(perCol));
  const width = PAD * 2 + 3 * COL_W + NODE_W;
  const height = PAD * 2 + (maxRows - 1) * ROW_H + NODE_H;
  const selected = ordered.find((n) => n.id === selectedId) ?? null;
  const focusId = selectedId ?? ordered[0]?.id;
  const onKey = (e: KeyboardEvent, index: number) => {
    const step = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0;
    if (step !== 0) {
      e.preventDefault();
      const next = ordered[index + step];
      if (next) {
        setSelectedId(next.id);
        refs.get(next.id)?.focus();
      }
    } else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      setSelectedId(ordered[index].id);
    }
  };
  if (ordered.length === 0) return <p>No components in this blueprint.</p>;
  return (
    <div className="dpe-topo">
      <div className="dpe-topo__controls" role="group" aria-label="Diagram view">
        <Button onClick={() => setZoom((z) => Math.min(2, z + 0.25))} aria-label="Zoom in">
          +
        </Button>
        <Button onClick={() => setZoom((z) => Math.max(0.5, z - 0.25))} aria-label="Zoom out">
          −
        </Button>
        <Button onClick={() => setPan((p) => ({ ...p, x: p.x + 40 }))} aria-label="Pan left">
          ←
        </Button>
        <Button onClick={() => setPan((p) => ({ ...p, x: p.x - 40 }))} aria-label="Pan right">
          →
        </Button>
        <Button onClick={() => setPan((p) => ({ ...p, y: p.y + 40 }))} aria-label="Pan up">
          ↑
        </Button>
        <Button onClick={() => setPan((p) => ({ ...p, y: p.y - 40 }))} aria-label="Pan down">
          ↓
        </Button>
        <Button
          onClick={() => {
            setZoom(1);
            setPan({ x: 0, y: 0 });
          }}
        >
          Reset view
        </Button>
      </div>
      <div className="dpe-topo__body">
        <svg
          className="dpe-topo__svg"
          role="group"
          aria-label="Platform topology"
          viewBox={`0 0 ${width} ${height}`}
          data-zoom={zoom}
        >
          <g transform={`translate(${pan.x} ${pan.y}) scale(${zoom})`}>
            {edges.map((edge) => {
              const a = nodes.find((n) => n.id === edge.from)!;
              const b = nodes.find((n) => n.id === edge.to)!;
              const pa = pos(a);
              const pb = pos(b);
              return (
                <line
                  key={`${edge.from}-${edge.to}`}
                  className="dpe-topo__edge"
                  x1={pa.x + NODE_W}
                  y1={pa.y + NODE_H / 2}
                  x2={pb.x}
                  y2={pb.y + NODE_H / 2}
                  aria-hidden="true"
                />
              );
            })}
            {ordered.map((n, i) => {
              const p = pos(n);
              const state = stateOf(n);
              return (
                <g
                  key={n.id}
                  ref={(el) => {
                    refs.set(n.id, el);
                  }}
                  role="button"
                  tabIndex={n.id === focusId ? 0 : -1}
                  aria-label={`${label(n.type)} on ${n.provider}, health ${state}`}
                  aria-pressed={n.id === selectedId}
                  className={`dpe-topo__node dpe-health--${state}${n.id === selectedId ? " dpe-topo__node--selected" : ""}`}
                  transform={`translate(${p.x} ${p.y})`}
                  onClick={() => setSelectedId(n.id)}
                  onKeyDown={(e) => onKey(e, i)}
                >
                  <rect width={NODE_W} height={NODE_H} rx={8} />
                  <text x={10} y={22} className="dpe-topo__title">
                    {label(n.type)}
                  </text>
                  <text x={10} y={40} className="dpe-topo__sub">
                    {n.provider} · {state}
                  </text>
                </g>
              );
            })}
          </g>
        </svg>
        <aside className="dpe-topo__panel" aria-label="Component details" aria-live="polite">
          {selected ? (
            <>
              <h3>
                {label(selected.type)} on {selected.provider}
              </h3>
              <HealthBadge health={healthOf(selected)} />
              {healthOf(selected)?.evidence.length ? (
                <ul>
                  {healthOf(selected)!.evidence.map((e) => (
                    <li key={`${e.source}-${e.metric}-${e.observed_at}`}>
                      {e.metric}: source {e.source}, observed {e.observed_at}
                    </li>
                  ))}
                </ul>
              ) : (
                <p>No data</p>
              )}
            </>
          ) : (
            <p>Select a component to see its health evidence.</p>
          )}
        </aside>
      </div>
      <ul className="dpe-topo__list" aria-label="Components as a list">
        {ordered.map((n) => (
          <li key={n.id}>
            {label(n.type)} on {n.provider}: health {stateOf(n)}
            {healthOf(n)?.evidence.length ? "" : ", no data"}
          </li>
        ))}
      </ul>
    </div>
  );
}
