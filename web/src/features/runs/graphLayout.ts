/** 固定运行图的分层布局；控制边与数据绑定共同决定顺序，不依赖当前策略。 */
import type { PolicyBundle } from "../../api/contracts";
import { bindingDependencies } from "../policies";
import { resolveGraphTopology } from "../../lib/graphTopology";

export class RunGraphDimensions {
  static readonly nodeWidth = 192;
  static readonly nodeHeight = 112;
  static readonly columnGap = 64;
  static readonly rowGap = 28;
  static readonly inset = 24;
}
export interface PositionedNode {
  id: string;
  kind: string;
  x: number;
  y: number;
}
export interface RunGraphLayout {
  nodes: PositionedNode[];
  edges: {
    source: string;
    target: string;
    label?: string;
    sourceCase?: string;
  }[];
  width: number;
  height: number;
  valid: boolean;
}

/** 有界 DAG 用 Kahn 分层，O(V+E)；损坏的历史引用/环明确返回无效，不推断执行顺序。 */
export function layoutRunGraph(graph: PolicyBundle["graph"]): RunGraphLayout {
  const { levels, edges, valid } = resolveGraphTopology({
    nodeIds: graph.nodes.map((node) => node.id),
    edges: [...graph.edges, ...bindingDependencies(graph)],
  });
  const rows = new Map<number, number>();
  const size = RunGraphDimensions;
  const nodes = graph.nodes.map((node) => {
    const level = levels.get(node.id) ?? 0;
    const row = rows.get(level) ?? 0;
    rows.set(level, row + 1);
    return {
      id: node.id,
      kind: node.kind,
      x: size.inset + level * (size.nodeWidth + size.columnGap),
      y: size.inset + row * (size.nodeHeight + size.rowGap),
    };
  });
  const visualEdges = graph.edges.map((edge) => {
    const branch = graph.nodes.find((node) => node.id === edge.source)?.config
      .branch;
    const selected = branch?.cases.find(
      (entry) => entry.id === edge.source_case,
    );
    const label =
      selected?.label ??
      (edge.source_case === branch?.default_case.id
        ? branch?.default_case.label
        : edge.source_case);
    return {
      source: edge.source,
      target: edge.target,
      ...(edge.source_case ? { sourceCase: edge.source_case, label } : {}),
    };
  });
  for (const edge of edges)
    if (
      !visualEdges.some(
        (item) => item.source === edge.source && item.target === edge.target,
      )
    )
      visualEdges.push(edge);
  return {
    nodes,
    edges: visualEdges,
    valid,
    width:
      Math.max(0, ...nodes.map((node) => node.x)) + size.nodeWidth + size.inset,
    height:
      Math.max(0, ...nodes.map((node) => node.y)) +
      size.nodeHeight +
      size.inset,
  };
}
