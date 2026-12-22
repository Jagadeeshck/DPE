import { useCallback } from "react";
import { useClient } from "../../api/client";
import type { LineageGraph } from "../../api/types";
import { GatewayView, useGatewayData } from "./gateway";
const COL = 200;
const ROW = 64;
function depths(g: LineageGraph): Map<string, number> {
  const d = new Map(g.nodes.map((n) => [n.id, 0]));
  // Bounded relaxation, so a cycle cannot loop forever.
  for (let i = 0; i < g.nodes.length; i += 1)
    for (const e of g.edges) d.set(e.to, Math.max(d.get(e.to) ?? 0, (d.get(e.from) ?? 0) + 1));
  return d;
}
function Graph({ graph }: { graph: LineageGraph }) {
  const depth = depths(graph);
  const rowIn = new Map<number, number>();
  const pos = new Map<string, { x: number; y: number }>();
  for (const n of graph.nodes) {
    const c = Math.min(depth.get(n.id) ?? 0, graph.nodes.length);
    const r = rowIn.get(c) ?? 0;
    rowIn.set(c, r + 1);
    pos.set(n.id, { x: 20 + c * COL, y: 20 + r * ROW });
  }
  const label = (id: string) => graph.nodes.find((n) => n.id === id)?.label ?? id;
  const width = Math.max(...[...pos.values()].map((p) => p.x), 0) + 180;
  const height = Math.max(...[...pos.values()].map((p) => p.y), 0) + 60;
  return (
    <>
      <svg className="dpe-topo__svg" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Lineage graph. The list below has the same information.">
        {graph.edges.map((e) => {
          const a = pos.get(e.from);
          const b = pos.get(e.to);
          if (!a || !b) return null;
          return <line key={`${e.from}-${e.to}`} className="dpe-topo__edge" x1={a.x + 160} y1={a.y + 20} x2={b.x} y2={b.y + 20} />;
        })}
        {graph.nodes.map((n) => {
          const p = pos.get(n.id);
          if (!p) return null;
          return (
            <g key={n.id} className="dpe-topo__node" transform={`translate(${p.x} ${p.y})`}>
              <rect width="160" height="40" rx="6" />
              <text className="dpe-topo__title" x="10" y="25">
                {n.label}
              </text>
            </g>
          );
        })}
      </svg>
      <h3>Lineage as a list</h3>
      <ul>
        {graph.edges.map((e) => (
          <li key={`${e.from}-${e.to}`}>
            {label(e.from)} feeds {label(e.to)}
          </li>
        ))}
      </ul>
    </>
  );
}
export default function LineagePage() {
  const client = useClient();
  const state = useGatewayData(useCallback(() => client.getLineage(), [client]));
  return (
    <>
      <h2>Lineage</h2>
      <GatewayView state={state} isEmpty={(g) => g.nodes.length === 0} emptyMessage="no data: no lineage recorded.">
        {(g) => <Graph graph={g} />}
      </GatewayView>
    </>
  );
}
