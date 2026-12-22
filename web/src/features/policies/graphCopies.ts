/** JDM 复制只更新视图 ID；这里把复制区域的身份和引用一次性转换成合法业务图。 */
import type { DecisionGraphType } from "@gorules/jdm-editor";
import { z } from "zod";
import { nodeSchema, type PolicyBundle } from "../../api/contracts";
import { nextNodeId } from "./editors/nodeIdentity";
import { renamePolicyNode } from "./branching/draft";

const copiedContent = z.object({
  kind: nodeSchema.shape.kind,
  config: z.object({
    config: nodeSchema.shape.config,
    bindings: nodeSchema.shape.bindings,
    origin_id: z.string().optional(),
    control_edges: z
      .array(
        z.object({ target: z.string(), source_case: z.string().optional() }),
      )
      .optional(),
  }),
});

export function normalizeEditorCopies(
  view: DecisionGraphType,
  original?: PolicyBundle["graph"],
): DecisionGraphType {
  const known = new Set(original?.nodes.map((node) => node.id));
  const copies = view.nodes.flatMap((node) => {
    if (known.has(node.id) || node.type !== "customNode") return [];
    const parsed = copiedContent.safeParse(node.content);
    const origin = parsed.success ? parsed.data.config.origin_id : undefined;
    return parsed.success && origin && origin !== node.id
      ? [{ view: node, content: parsed.data, origin }]
      : [];
  });
  if (!copies.length) return view;
  const used = [...view.nodes.map((node) => ({ id: node.id }))];
  const ids = new Map<string, string>();
  const origins = new Map<string, string>();
  for (const copy of copies) {
    const id = nextNodeId(copy.content.kind, used);
    used.push({ id });
    ids.set(copy.view.id, id);
    origins.set(copy.origin, id);
  }
  let subgraph: PolicyBundle["graph"] = {
    nodes: copies.map((copy) => ({
      id: copy.origin,
      kind: copy.content.kind,
      config: copy.content.config.config,
      bindings: copy.content.config.bindings,
    })),
    edges: copies.flatMap((copy) =>
      (copy.content.config.control_edges ?? [])
        .filter((edge) => origins.has(edge.target))
        .map((edge) => ({ source: copy.origin, ...edge })),
    ),
  };
  for (const [origin, id] of origins)
    subgraph = renamePolicyNode(subgraph, origin, id);
  return {
    ...view,
    nodes: view.nodes.map((node) => {
      const id = ids.get(node.id);
      if (!id) return node;
      const domain = subgraph.nodes.find((item) => item.id === id);
      if (!domain) return node;
      return {
        ...node,
        id,
        name: id,
        content: {
          kind: domain.kind,
          config: {
            config: domain.config,
            bindings: domain.bindings,
            origin_id: id,
          },
        },
      };
    }),
    // 丢弃编辑器随机生成且失去出口信息的复制边，按保存于视图中的控制边重建。
    edges: [
      ...view.edges.filter(
        (edge) => !ids.has(edge.sourceId) && !ids.has(edge.targetId),
      ),
      ...subgraph.edges.map((edge, index) => ({
        id: edge.source_case
          ? `case:${edge.source}:${edge.source_case}:${edge.target}`
          : `copy-control:${index}`,
        sourceId: edge.source,
        targetId: edge.target,
      })),
    ],
  };
}
