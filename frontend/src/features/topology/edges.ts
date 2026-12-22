import type { ComponentType } from "../../api/types";
export interface TopologyNode {
  id: string;
  type: ComponentType;
  /** Provider id, for example "aws". */
  provider: string;
  /** Observed resource id used to look up health. Absent means no observation. */
  resourceId?: string;
}
export interface TopologyEdge {
  from: string;
  to: string;
}
const COLUMN: Record<ComponentType, number> = {
  streaming: 0,
  compute: 1,
  search: 2,
  object_storage: 2,
  rdbms: 2,
  observability: 3,
};
const FLOWS: Array<[ComponentType, ComponentType]> = [
  ["streaming", "compute"],
  ["compute", "search"],
  ["compute", "object_storage"],
  ["compute", "rdbms"],
  ["compute", "observability"],
  ["streaming", "observability"],
];
export const columnOf = (type: ComponentType): number => COLUMN[type];
/** Edges between the component types that are present: streaming to compute, compute to stores, all to observability. */
export function deriveEdges(nodes: TopologyNode[]): TopologyEdge[] {
  const edges: TopologyEdge[] = [];
  for (const [a, b] of FLOWS) {
    for (const from of nodes.filter((n) => n.type === a)) {
      for (const to of nodes.filter((n) => n.type === b)) edges.push({ from: from.id, to: to.id });
    }
  }
  return edges;
}
/** Nodes ordered by column then by input order. Keyboard navigation follows this order. */
export function orderNodes(nodes: TopologyNode[]): TopologyNode[] {
  return nodes
    .map((n, i) => ({ n, i }))
    .sort((x, y) => COLUMN[x.n.type] - COLUMN[y.n.type] || x.i - y.i)
    .map(({ n }) => n);
}
