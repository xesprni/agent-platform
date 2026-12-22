/** 画布与固定运行图共享的纯拓扑投影；只解析层级，不处理业务绑定或界面坐标。 */
export interface TopologyEdge {
  source: string;
  target: string;
}
interface TopologyInput {
  nodeIds: readonly string[];
  edges: readonly TopologyEdge[];
}
interface GraphTopology {
  levels: ReadonlyMap<string, number>;
  resolved: ReadonlySet<string>;
  edges: TopologyEdge[];
  valid: boolean;
}

/** 去重端点并用Kahn算法求最长依赖深度，O(V+E)；环/悬空引用/重复节点返回valid=false。
 * 不丢弃原有边；无效图由编辑器保留供修正，历史阅读面仍按自身契约拒绝推断顺序。
 */
export function resolveGraphTopology({
  nodeIds,
  edges,
}: TopologyInput): GraphTopology {
  const combined = new Map(
    edges.map((edge) => [
      JSON.stringify([edge.source, edge.target]),
      { source: edge.source, target: edge.target },
    ]),
  );
  const incoming = new Map(nodeIds.map((id) => [id, 0]));
  const outgoing = new Map<string, string[]>(nodeIds.map((id) => [id, []]));
  let valid = incoming.size === nodeIds.length;
  for (const edge of combined.values()) {
    if (!incoming.has(edge.source) || !incoming.has(edge.target)) {
      valid = false;
      continue;
    }
    incoming.set(edge.target, (incoming.get(edge.target) ?? 0) + 1);
    outgoing.get(edge.source)?.push(edge.target);
  }
  const queue = nodeIds.filter((id) => incoming.get(id) === 0);
  const levels = new Map(queue.map((id) => [id, 0]));
  for (let index = 0; index < queue.length; index += 1) {
    const id = queue[index];
    for (const next of outgoing.get(id) ?? []) {
      levels.set(
        next,
        Math.max(levels.get(next) ?? 0, (levels.get(id) ?? 0) + 1),
      );
      const count = (incoming.get(next) ?? 0) - 1;
      incoming.set(next, count);
      if (count === 0) queue.push(next);
    }
  }
  return {
    levels,
    resolved: new Set(queue),
    edges: [...combined.values()],
    valid: valid && queue.length === nodeIds.length,
  };
}
