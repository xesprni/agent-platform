/** 节点摘要从真实草稿引用推导，缺失资源显示待配置，不推测可执行。 */
import { decisionRows } from "./decisionSummary";
import { nodeCatalog } from "./nodeCatalog";
import type { PolicyBundle, PolicyNode } from "../../../api/contracts";

/** 选择器与画布按真实连接和已绑定的技能显示用途，预设本身不代表已完成授权。 */
export function workflowNodeLabel(
  node: PolicyNode,
  bundle: PolicyBundle,
): string {
  if (node.kind === "data") {
    const operation = bundle.operations[node.config.operation_ref ?? ""];
    const connection =
      operation && bundle.connections[operation.connection_ref];
    if (
      !connection ||
      connection.kind === "redis" ||
      connection.kind === "kafka"
    )
      return nodeCatalog.data.name;
    return connection.kind === "http"
      ? nodeCatalog.http.name
      : nodeCatalog.database.name;
  }
  if (node.kind === "llm" && node.config.llm?.skills.length)
    return nodeCatalog.skill.name;
  if (node.kind === "agent") return "Agent / MCP 协作";
  if (node.kind === "policy") return "历史子流程调用";
  if (node.kind === "list_lookup") return "历史名单节点";
  return nodeCatalog[node.kind]?.name ?? node.kind;
}

export function workflowNodeSummary(
  node: PolicyNode,
  bundle: PolicyBundle,
): { label: string; detail: string } | undefined {
  if (node.kind === "context") {
    const count = Object.keys(node.bindings).length;
    return {
      label: "流程输入",
      detail: count ? `已绑定 ${count} 个字段` : "未绑定字段，输出空对象",
    };
  }
  if (node.kind === "knowledge")
    return {
      label: "知识库检索",
      detail: node.config.knowledge?.base_id
        ? `固定 r${node.config.knowledge.revision} · ${node.bindings.query || "待配置问题来源"}`
        : "待选择知识库",
    };
  if (node.kind === "ruleset")
    return {
      label: "规则集",
      detail: node.config.rule_ref
        ? `${decisionRows(bundle.rules[node.config.rule_ref])} 条规则 · ${node.config.rule_ref}`
        : "在节点内新建规则",
    };
  if (node.kind === "data") {
    const operation = bundle.operations[node.config.operation_ref ?? ""];
    const connection =
      operation && bundle.connections[operation.connection_ref];
    return {
      label: workflowNodeLabel(node, bundle),
      detail: connection
        ? `${connection.kind} · 固定 r${connection.revision} · ${Object.keys(operation.outputs ?? {}).length ? node.config.operation_ref : "待配置输出字段"}`
        : "待选择数据操作与固定连接",
    };
  }
  if (node.kind === "llm") {
    const llm = node.config.llm;
    return {
      label: workflowNodeLabel(node, bundle),
      detail: [
        llm?.model_id || "待选择模型",
        llm?.skills.length && `Skill ${llm.skills.length}`,
        llm?.tools.builtin.length && `内置工具 ${llm.tools.builtin.length}`,
      ]
        .filter(Boolean)
        .join(" · "),
    };
  }
  if (node.kind === "agent")
    return {
      label: workflowNodeLabel(node, bundle),
      detail: node.config.agent?.profile_id
        ? `Agent r${node.config.agent.revision} · 独立执行追踪`
        : "待选择已发布 Agent 与固定修订",
    };
  if (node.kind === "tool")
    return {
      label: "工具调用",
      detail: node.config.tool?.name || "待选择工具与资源授权",
    };
  if (node.kind === "policy")
    return {
      label: workflowNodeLabel(node, bundle),
      detail: node.config.policy?.policy_id
        ? `固定 v${node.config.policy.version}`
        : "待选择已发布流程 / 策略",
    };
  if (node.kind === "output")
    return {
      label: "流程结果",
      detail: bundle.outputs?.length
        ? `异步发送至 ${bundle.outputs.length} 个目标`
        : "未配置外部投递",
    };
  return undefined;
}
