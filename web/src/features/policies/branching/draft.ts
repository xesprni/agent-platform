/** 控制流草稿的纯变更与选择范围；不执行条件，也不替代后端区域校验。 */
import { defaultLlmConfig } from "../../../api/llmContracts";
import type { PolicyBundle, PolicyNode } from "../../../api/contracts";
import type { BranchConfig } from "../../../api/controlFlowContracts";
import { controlFlowDefaults } from "../../../api/generated/controlFlowDefaults";

type Graph = PolicyBundle["graph"];

export function initialControlConfig(
  kind: PolicyNode["kind"],
): PolicyNode["config"] {
  if (kind === "knowledge")
    return {
      output_schema: {
        type: "object",
        properties: {
          matched: { type: "boolean" },
          answer: { type: ["string", "null"] },
          citations: { type: "array" },
          reason: { type: "string" },
        },
      },
    };
  if (kind === "llm") return { llm: defaultLlmConfig() };
  if (kind === "branch")
    return {
      branch: {
        cases: [{ id: "case_1", label: "条件 1", condition: "" }],
        default_case: { id: "default", label: "默认" },
      },
    };
  if (kind === "merge") return { merge: { branch_ref: "", cases: [] } };
  return {};
}

export function withControlVersion(graph: Graph): Graph {
  return graph.nodes.some(
    (node) => node.kind === "branch" || node.kind === "merge",
  )
    ? { ...graph, control_flow_version: controlFlowDefaults.version }
    : graph;
}

export function branchCases(config: BranchConfig) {
  return [...config.cases, config.default_case];
}

/** 条件删除同步删除其出口及汇合条目，新增条件保留其它路径已有结果字段。 */
export function updateBranch(
  bundle: PolicyBundle,
  node: PolicyNode,
  branch: BranchConfig,
): PolicyBundle {
  const ids = new Set(branchCases(branch).map((item) => item.id));
  return {
    ...bundle,
    graph: withControlVersion({
      ...bundle.graph,
      nodes: bundle.graph.nodes.map((item) => {
        if (item.id === node.id)
          return { ...item, config: { ...item.config, branch } };
        const merge = item.config.merge;
        if (item.kind !== "merge" || merge?.branch_ref !== node.id) return item;
        const fields = Object.keys(merge.cases[0]?.bindings ?? {});
        return {
          ...item,
          config: {
            ...item.config,
            merge: {
              ...merge,
              cases: branchCases(branch).map(
                (entry) =>
                  merge.cases.find(
                    (previous) => previous.case_id === entry.id,
                  ) ?? {
                    case_id: entry.id,
                    bindings: Object.fromEntries(
                      fields.map((field) => [field, ""]),
                    ),
                  },
              ),
            },
          },
        };
      }),
      edges: bundle.graph.edges.filter(
        (edge) =>
          edge.source !== node.id ||
          !edge.source_case ||
          ids.has(edge.source_case),
      ),
    }),
  };
}

export function setBranchTarget(
  bundle: PolicyBundle,
  branchId: string,
  caseId: string,
  target: string,
): PolicyBundle {
  const edges = bundle.graph.edges.filter(
    (edge) => edge.source !== branchId || edge.source_case !== caseId,
  );
  if (target) edges.push({ source: branchId, source_case: caseId, target });
  return { ...bundle, graph: withControlVersion({ ...bundle.graph, edges }) };
}

export function selectMergeBranch(
  bundle: PolicyBundle,
  node: PolicyNode,
  branchId: string,
): PolicyBundle {
  const branch = bundle.graph.nodes.find((item) => item.id === branchId)?.config
    .branch;
  const existing = node.config.merge;
  return {
    ...bundle,
    graph: withControlVersion({
      ...bundle.graph,
      nodes: bundle.graph.nodes.map((item) =>
        item.id !== node.id
          ? item
          : {
              ...item,
              bindings: {},
              config: {
                ...item.config,
                merge: {
                  branch_ref: branchId,
                  cases: branch
                    ? branchCases(branch).map((entry) => ({
                        case_id: entry.id,
                        bindings:
                          existing?.branch_ref === branchId
                            ? (existing.cases.find(
                                (candidate) => candidate.case_id === entry.id,
                              )?.bindings ?? {})
                            : {},
                      }))
                    : [],
                },
              },
            },
      ),
    }),
  };
}

function boundNodeIds(bindings: Record<string, string>): string[] {
  return Object.values(bindings).flatMap((path) => {
    const [scope, id] = path.split(".");
    return scope === "nodes" && id ? [id] : [];
  });
}

function nodeInputSources(node: PolicyNode): string[] {
  const inherited = node.config.inherit_input_from;
  if (inherited == null) return boundNodeIds(node.bindings);
  return inherited ? [inherited] : [];
}

/** 汇合来源仅建议公共祖先和当前路径；内层区域只暴露闭合后的 merge。 */
export function mergeSourceNodes(
  graph: Graph,
  mergeId: string,
  branchId: string,
  caseId: string,
): PolicyNode[] {
  const byId = new Map(graph.nodes.map((node) => [node.id, node]));
  const dependencies = new Map(
    graph.nodes.map((node) => [node.id, new Set(nodeInputSources(node))]),
  );
  for (const edge of graph.edges)
    dependencies.get(edge.target)?.add(edge.source);
  const allowed = new Set<string>();
  const ancestors = [branchId];
  while (ancestors.length) {
    const id = ancestors.pop();
    if (!id || allowed.has(id)) continue;
    allowed.add(id);
    const ancestor = byId.get(id);
    if (ancestor?.kind === "merge" && ancestor.config.merge) {
      ancestors.push(ancestor.config.merge.branch_ref);
    } else {
      ancestors.push(...(dependencies.get(id) ?? []));
    }
  }
  const queue = graph.edges
    .filter((edge) => edge.source === branchId && edge.source_case === caseId)
    .map((edge) => edge.target);
  const visited = new Set<string>();
  while (queue.length) {
    const id = queue.pop();
    if (!id || id === mergeId || visited.has(id)) continue;
    visited.add(id);
    const node = byId.get(id);
    if (!node) continue;
    allowed.add(id);
    if (node.kind === "branch") {
      const nestedMerge = graph.nodes.find(
        (candidate) =>
          candidate.kind === "merge" &&
          candidate.config.merge?.branch_ref === id,
      );
      if (nestedMerge) queue.push(nestedMerge.id);
      continue;
    }
    queue.push(
      ...graph.edges
        .filter((edge) => edge.source === id)
        .map((edge) => edge.target),
    );
    // 普通数据依赖也构成同路径的前进关系。
    queue.push(
      ...graph.nodes
        .filter(
          (candidate) =>
            candidate.kind !== "merge" &&
            nodeInputSources(candidate).includes(id),
        )
        .map((candidate) => candidate.id),
    );
  }
  return graph.nodes.filter(
    (node) =>
      allowed.has(node.id) && node.id !== mergeId && node.kind !== "output",
  );
}

/** 显式修改节点标识时，在同一草稿内原子更新普通与路径映射、出口和配对关系。 */
export function renamePolicyNode(
  graph: Graph,
  oldId: string,
  newId: string,
): Graph {
  if (!new RegExp(controlFlowDefaults.idPattern).test(newId))
    throw new Error(
      "节点 ID 须以字母开头，使用字母、数字、下划线或连字符，最多 64 字符。",
    );
  if (graph.nodes.some((node) => node.id === newId && node.id !== oldId))
    throw new Error("节点 ID 已存在。");
  const remapPath = (path: string): string => {
    const prefix = `nodes.${oldId}`;
    if (path === prefix || path.startsWith(`${prefix}.`))
      return `nodes.${newId}${path.slice(prefix.length)}`;
    return path;
  };
  const remap = (bindings: Record<string, string>) =>
    Object.fromEntries(
      Object.entries(bindings).map(([field, path]) => [field, remapPath(path)]),
    );
  return {
    ...graph,
    nodes: graph.nodes.map((node) => ({
      ...node,
      id: node.id === oldId ? newId : node.id,
      bindings: remap(node.bindings),
      config: {
        ...node.config,
        ...(node.config.inherit_input_from === oldId
          ? { inherit_input_from: newId }
          : {}),
        ...(node.config.merge
          ? {
              merge: {
                ...node.config.merge,
                branch_ref:
                  node.config.merge.branch_ref === oldId
                    ? newId
                    : node.config.merge.branch_ref,
                cases: node.config.merge.cases.map((entry) => ({
                  ...entry,
                  bindings: remap(entry.bindings),
                })),
              },
            }
          : {}),
      },
    })),
    edges: graph.edges.map((edge) => ({
      ...edge,
      source: edge.source === oldId ? newId : edge.source,
      target: edge.target === oldId ? newId : edge.target,
    })),
  };
}
