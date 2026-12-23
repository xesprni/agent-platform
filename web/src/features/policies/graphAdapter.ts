/** 业务 DAG 与 JDM 视图适配；数据边仅由绑定推导，分支出口身份不依赖数组下标。 */
import type { DecisionGraphType } from "@gorules/jdm-editor";
import { z } from "zod";
import {
  nodeSchema,
  type PolicyBundle,
  type PolicyNode,
} from "../../api/contracts";
import { isSameRuleSetView } from "./editorEquality";
import { normalizeEditorCopies } from "./graphCopies";
import { layoutGraphNodes } from "./graphLayout";
import { withControlVersion } from "./branching/draft";
const contentSchema = z.object({
  kind: nodeSchema.shape.kind,
  config: z.object({
    config: nodeSchema.shape.config,
    bindings: nodeSchema.shape.bindings,
  }),
});
export class GraphViewDefaults {
  static readonly dataEdgePrefix = "binding:";
  static readonly branchEdgePrefix = "case:";
  static readonly maxNodes = 256;
}
export interface BindingDependency {
  source: string;
  target: string;
  fields: string[];
  caseId?: string;
}
function dependencyId(edge: BindingDependency): string {
  return `${GraphViewDefaults.dataEdgePrefix}${edge.source}:${edge.target}${edge.caseId ? `:${edge.caseId}` : ""}`;
}
/** 同一路径同一对节点多字段只画一条线；汇合候选各自保留可编辑依赖。 */
export function bindingDependencies(
  graph: PolicyBundle["graph"],
): BindingDependency[] {
  const edges = new Map<string, BindingDependency>();
  for (const node of graph.nodes) {
    const inherited = node.config.inherit_input_from;
    if (inherited != null) {
      if (inherited)
        edges.set(JSON.stringify([inherited, node.id, undefined]), {
          source: inherited,
          target: node.id,
          fields: ["完整输出"],
        });
      continue;
    }
    const groups = [
      { bindings: node.bindings, caseId: undefined },
      ...(node.config.merge?.cases.map((entry) => ({
        bindings: entry.bindings,
        caseId: entry.case_id,
      })) ?? []),
    ];
    for (const group of groups)
      for (const [field, path] of Object.entries(group.bindings)) {
        const [scope, source] = path.split(".");
        if (scope !== "nodes" || !source) continue;
        const key = JSON.stringify([source, node.id, group.caseId]);
        const edge = edges.get(key) ?? {
          source,
          target: node.id,
          fields: [],
          ...(group.caseId ? { caseId: group.caseId } : {}),
        };
        edge.fields.push(field);
        edges.set(key, edge);
      }
  }
  return [...edges.values()];
}
function caseName(
  graph: PolicyBundle["graph"],
  source: string,
  id: string,
): string {
  const branch = graph.nodes.find((node) => node.id === source)?.config.branch;
  const item = branch?.cases.find((entry) => entry.id === id);
  if (item)
    return `${(branch?.cases.indexOf(item) ?? 0) + 1}. ${item.label || id}`;
  if (branch?.default_case.id === id)
    return `默认 · ${branch.default_case.label}`;
  return `未知出口 · ${id}`;
}
export function toEditorGraph(
  graph: PolicyBundle["graph"],
  previous?: DecisionGraphType,
): DecisionGraphType {
  const positions = new Map(
    previous?.nodes.map((node) => [node.id, node.position]),
  );
  const controls = new Set(
    graph.edges.map((edge) => JSON.stringify([edge.source, edge.target])),
  );
  const dependencies = bindingDependencies(graph);
  return {
    nodes: layoutGraphNodes(graph.nodes, [...graph.edges, ...dependencies]).map(
      ({ node, position }) => ({
        id: node.id,
        name: node.id,
        type: "customNode",
        position: positions.get(node.id) ?? position,
        content: {
          kind: node.kind,
          config: {
            config: node.config,
            bindings: node.bindings,
            origin_id: node.id,
            control_edges: graph.edges
              .filter((edge) => edge.source === node.id)
              .map(({ target, source_case }) => ({
                target,
                ...(source_case ? { source_case } : {}),
              })),
          },
        },
      }),
    ),
    edges: [
      ...graph.edges.map((edge, index) => ({
        id: edge.source_case
          ? `${GraphViewDefaults.branchEdgePrefix}${edge.source}:${edge.source_case}:${edge.target}`
          : `control:${index}`,
        sourceId: edge.source,
        targetId: edge.target,
        ...(edge.source_case ? { type: "default" } : {}),
        name: edge.source_case
          ? caseName(graph, edge.source, edge.source_case)
          : "控制依赖",
      })),
      ...dependencies
        .filter(
          (edge) =>
            edge.caseId ||
            !controls.has(JSON.stringify([edge.source, edge.target])),
        )
        .map((edge) => ({
          id: dependencyId(edge),
          sourceId: edge.source,
          targetId: edge.target,
          name: `${edge.caseId ? `汇合 ${edge.caseId}` : "数据"}：${edge.fields.join("、")}`,
        })),
    ],
  };
}

/** 仅以原有可见依赖作为删除基线，避免新增字段还未绘制时被误删。 */
function removedSources(
  graph: DecisionGraphType,
  original?: PolicyBundle["graph"],
): Map<string, Set<string>> {
  const removed = new Map<string, Set<string>>();
  if (!original) return removed;
  const remaining = new Set(
    graph.edges.map((edge) => JSON.stringify([edge.sourceId, edge.targetId])),
  );
  const remainingIds = new Set(graph.edges.map((edge) => edge.id));
  const previous: BindingDependency[] = [
    ...original.edges
      .filter((edge) => !edge.source_case)
      .map((edge) => ({ ...edge, fields: [] })),
    ...bindingDependencies(original),
  ];
  for (const edge of previous) {
    if (
      edge.caseId
        ? remainingIds.has(dependencyId(edge))
        : remaining.has(JSON.stringify([edge.source, edge.target]))
    )
      continue;
    const key = JSON.stringify([edge.target, edge.caseId]);
    const sources = removed.get(key) ?? new Set<string>();
    sources.add(edge.source);
    removed.set(key, sources);
  }
  return removed;
}
function cleanBindings(
  bindings: Record<string, string>,
  previous: Record<string, string> | undefined,
  removed: Set<string> | undefined,
): Record<string, string> {
  return Object.fromEntries(
    Object.entries(bindings).filter(([field, path]) => {
      const [scope, source] = path.split(".");
      return (
        scope !== "nodes" ||
        !source ||
        !removed?.has(source) ||
        previous?.[field] !== path
      );
    }),
  );
}

/** 同步普通绑定与逐路径绑定；删除某出口只删除该出口，不能删除其他互斥路径。 */
export function fromEditorGraph(
  input: DecisionGraphType,
  original?: PolicyBundle["graph"],
): PolicyBundle["graph"] {
  const graph = normalizeEditorCopies(input, original);
  const removed = removedSources(graph, original);
  const nodes: PolicyNode[] = graph.nodes.map((node) => {
    if (node.type !== "customNode")
      throw new Error("业务画布只支持平台节点，请在 RuleSet 中编辑纯规则。");
    const content = contentSchema.parse(node.content);
    const previous = original?.nodes.find((item) => item.id === node.id);
    const config = content.config.config;
    const inherited = config.inherit_input_from;
    const removedInput =
      inherited &&
      removed.get(JSON.stringify([node.id, undefined]))?.has(inherited);
    return nodeSchema.parse({
      ...previous,
      id: node.id,
      kind: content.kind,
      ...content.config,
      config: {
        ...config,
        ...(removedInput ? { inherit_input_from: "" } : {}),
        ...(config.merge
          ? {
              merge: {
                ...config.merge,
                cases: config.merge.cases.map((entry) => ({
                  ...entry,
                  bindings: cleanBindings(
                    entry.bindings,
                    previous?.config.merge?.cases.find(
                      (item) => item.case_id === entry.case_id,
                    )?.bindings,
                    removed.get(JSON.stringify([node.id, entry.case_id])),
                  ),
                })),
              },
            }
          : {}),
      },
      bindings: cleanBindings(
        content.config.bindings,
        previous?.bindings,
        removed.get(JSON.stringify([node.id, undefined])),
      ),
    });
  });
  const edges = graph.edges
    .filter((edge) => !edge.id.startsWith(GraphViewDefaults.dataEdgePrefix))
    .map((edge) => {
      const caseId = edge.id.startsWith(GraphViewDefaults.branchEdgePrefix)
        ? edge.id.split(":")[2]
        : undefined;
      const source = nodes.find((node) => node.id === edge.sourceId);
      if (source?.kind === "branch" && !caseId)
        throw new Error(
          "请在条件分支的节点属性中选择各出口目标，再连接路径内的节点。",
        );
      return {
        ...original?.edges.find(
          (item) =>
            item.source === edge.sourceId &&
            item.target === edge.targetId &&
            item.source_case === caseId,
        ),
        source: edge.sourceId,
        target: edge.targetId,
        ...(caseId ? { source_case: caseId } : {}),
      };
    });
  return withControlVersion({ ...original, nodes, edges });
}

/** 与领域转换消费的字段保持一致。拖拽只改 position，无需重新解析节点、绑定和依赖。 */
export function sameGraphStructure(
  next: DecisionGraphType,
  previous: DecisionGraphType,
): boolean {
  return (
    next.nodes.length === previous.nodes.length &&
    next.edges.length === previous.edges.length &&
    next.nodes.every((node, index) => {
      const old = previous.nodes[index];
      return (
        node.id === old.id &&
        node.type === old.type &&
        node.name === old.name &&
        isSameRuleSetView(node.content, old.content)
      );
    }) &&
    next.edges.every((edge, index) => {
      const old = previous.edges[index];
      return (
        edge.id === old.id &&
        edge.sourceId === old.sourceId &&
        edge.targetId === old.targetId
      );
    })
  );
}
