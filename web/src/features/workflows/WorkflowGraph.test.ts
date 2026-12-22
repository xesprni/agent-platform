/** 验证真实画布协议保留工具/策略/Agent 固定引用及数据映射。 */
import { expect, it } from "vitest";
import { nodeSchema } from "../../api/contracts";
import { fromEditorGraph, toEditorGraph } from "../policies/graphAdapter";
import { defaultWorkflowTool } from "../../api/workflowContracts";
it.each([
  {
    kind: "tool",
    config: {
      tool: {
        ...defaultWorkflowTool(),
        name: "rules.list",
        tools: { ...defaultWorkflowTool().tools, builtin: ["rules.list"] },
      },
    },
  },
  {
    kind: "agent",
    config: {
      agent: {
        profile_id: "fixed-agent",
        revision: 7,
        task_template: "{input}",
        timeout_seconds: 120,
      },
    },
  },
  {
    kind: "policy",
    config: {
      policy: { policy_id: "fixed-policy", version: 3, timeout_seconds: 120 },
    },
  },
])("画布往返保留 $kind 节点引用和映射", ({ kind, config }) => {
  const node = nodeSchema.parse({
    id: "step",
    kind,
    config: { ...config, output_schema: { type: "object" } },
    bindings: { amount: "request.amount" },
  });
  const graph = { nodes: [node], edges: [] };
  expect(fromEditorGraph(toEditorGraph(graph))).toEqual(graph);
});
