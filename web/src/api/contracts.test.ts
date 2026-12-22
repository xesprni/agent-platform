import { expect, it } from "vitest";
import { bundleSchema, policySchema } from "./contracts";
import { agentConfigSchema, defaultConfig } from "../features/agents/types";
import { emptyBundle } from "../features/policies/api";
it.each([undefined, 1, 3, true, 2.5])(
  "策略编辑边界拒绝不受支持的契约标记 %s，不补默认版本",
  (schemaVersion) => {
    expect(
      bundleSchema.safeParse({
        ...emptyBundle(),
        schema_version: schemaVersion,
      }).success,
    ).toBe(false);
  },
);
it("服务端省略节点可缺省字段时恢复默认值，避免破坏画布往返", () => {
  const bundle = bundleSchema.parse({
    schema_version: 2,
    graph: { nodes: [{ id: "output", kind: "output" }], edges: [] },
    rules: {},
    operations: {},
    connections: {},
  });
  expect(bundle.graph.nodes[0].bindings).toEqual({});
  expect(bundle.output_schema).toEqual({});
});
it("Agent API nullable 模型参数与输出 schema 可显示和继续编辑", () => {
  const config = defaultConfig();
  expect(
    agentConfigSchema.parse({
      ...config,
      model: { ...config.model, temperature: null, top_p: null },
      prompt: { ...config.prompt, output_schema: null },
    }).model.temperature,
  ).toBeNull();
});

it("迁移前策略的空门禁配置仍能读取", () =>
  expect(
    policySchema.parse({
      id: "p",
      name: "策略",
      scenario: "test",
      active_version: 1,
      check_requirements: null,
    }).check_requirements,
  ).toBeNull());
