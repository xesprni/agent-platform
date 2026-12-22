/** 业务DAG的初始视图布局：控制/字段依赖决定从左到右的层级，同层节点分行。
 * 仅生成坐标，不排序或改写业务节点、边与绑定；手动坐标由适配器优先保留。
 */
import type { PolicyNode } from "../../api/contracts";
import {
  resolveGraphTopology,
  type TopologyEdge,
} from "../../lib/graphTopology";

class GraphLayoutDefaults {
  static readonly originX = 60;
  static readonly originY = 120;
  static readonly columnSpacing = 260;
  static readonly controlColumnSpacing = 380;
  static readonly rowSpacing = 140;
}
interface PositionedNode {
  node: PolicyNode;
  position: { x: number; y: number };
}

/** Kahn分层取最长依赖深度，时间/空间O(V+E)；待校验的环/缺失端点不会阻塞画布。
 * 环内及其未解锁的下游节点排在正常层之后逐列展示，不伪造或删除业务依赖。
 */
export function layoutGraphNodes(
  nodes: readonly PolicyNode[],
  edges: readonly TopologyEdge[],
): PositionedNode[] {
  const { levels: depths, resolved } = resolveGraphTopology({
    nodeIds: nodes.map((node) => node.id),
    edges,
  });
  let lastDepth = Math.max(
    0,
    ...[...resolved].map((id) => depths.get(id) ?? 0),
  );
  const columnSpacing = nodes.some((node) => node.kind === "branch")
    ? GraphLayoutDefaults.controlColumnSpacing
    : GraphLayoutDefaults.columnSpacing;
  const rows = new Map<number, number>();
  return nodes.map((node) => {
    const depth = resolved.has(node.id)
      ? (depths.get(node.id) ?? 0)
      : ++lastDepth;
    const row = rows.get(depth) ?? 0;
    rows.set(depth, row + 1);
    return {
      node,
      position: {
        x: GraphLayoutDefaults.originX + depth * columnSpacing,
        y: GraphLayoutDefaults.originY + row * GraphLayoutDefaults.rowSpacing,
      },
    };
  });
}
