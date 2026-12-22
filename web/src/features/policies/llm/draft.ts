/** 绑定按资产和精确修订取别名；复制节点共享快照，改版本只替换当前节点引用。 */
import type { PolicyBundle, PolicyNode } from "../../../api/contracts";
import type {
  PolicyAssetBinding,
  PolicyLlmConfig,
} from "../../../api/llmContracts";
import { defaultLlmConfig } from "../../../api/llmContracts";

/** 只有候选修订明确提供唯一模型时，才在确认绑定时一并选中。 */
export function onlyModelId(
  config: PolicyAssetBinding["config"],
): string | undefined {
  const ids = config.model_ids;
  if (!Array.isArray(ids) || ids.length !== 1) return undefined;
  const [id] = ids;
  return typeof id === "string" && id.trim() ? id : undefined;
}
export function updateLlmNode(
  bundle: PolicyBundle,
  nodeId: string,
  config: PolicyLlmConfig,
  outputSchema?: Record<string, unknown>,
): PolicyBundle {
  return {
    ...bundle,
    graph: {
      ...bundle.graph,
      nodes: bundle.graph.nodes.map((node) =>
        node.id === nodeId
          ? {
              ...node,
              config: {
                ...node.config,
                llm: config,
                ...(outputSchema === undefined
                  ? {}
                  : { output_schema: outputSchema }),
              },
            }
          : node,
      ),
    },
  };
}
export function bindLlmAsset(options: {
  bundle: PolicyBundle;
  node: PolicyNode;
  kind: "model" | "skill";
  binding: PolicyAssetBinding;
}): PolicyBundle {
  const { bundle, node, kind, binding } = options;
  const alias = `${kind}_${binding.asset_id}_r${binding.revision}`;
  const key = kind === "model" ? "model_bindings" : "skill_bindings";
  const existing = bundle[key]?.[alias];
  if (existing && existing.digest !== binding.digest)
    throw new Error("同一资产修订摘要不一致，请刷新后检查版本。");
  const llm = node.config.llm ?? defaultLlmConfig();
  return updateLlmNode(
    { ...bundle, [key]: { ...bundle[key], [alias]: binding } },
    node.id,
    kind === "model"
      ? {
          ...llm,
          model_ref: alias,
          model_id: onlyModelId(binding.config) ?? llm.model_id,
        }
      : { ...llm, skills: [...new Set([...llm.skills, alias])] },
  );
}
