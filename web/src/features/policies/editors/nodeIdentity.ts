/** 在当前策略内生成简短、可读且唯一的标识；不重命名已保存节点或改变其绑定。 */
import type { PolicyNode } from "../../../api/contracts";
export function nextNodeId(
  kind: PolicyNode["kind"],
  nodes: readonly Pick<PolicyNode, "id">[],
): string {
  const used = new Set(nodes.map((node) => node.id));
  let index = 1;
  while (used.has(`${kind}_${index}`)) index += 1;
  return `${kind}_${index}`;
}
