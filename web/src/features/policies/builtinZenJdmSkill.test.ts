/** 内置指南的附属示例必须同时通过实际 JDM 编辑器 schema，不能仅由后端接受。 */
import { describe, expect, it } from "vitest";
import { decisionModelSchema } from "@gorules/jdm-editor/dist/schema";
import expression from "../../../../src/agent_platform/modules/policies/jdm-example.json";
import table from "../../../../src/agent_platform/modules/agents/builtin/zen-jdm/examples/table.jdm.json";
import nested from "../../../../src/agent_platform/modules/agents/builtin/zen-jdm/examples/nested.jdm.json";
import kafkaPolicy from "../../../../src/agent_platform/modules/agents/builtin/zen-jdm/examples/kafka-policy.json";
import kafkaSchema from "../../../../src/agent_platform/modules/agents/builtin/zen-jdm/examples/kafka-schema.json";
import { branchBundle, nestedBranchBundle } from "./branching.test-support";
import { fromEditorGraph, toEditorGraph } from "./graphAdapter";
import { bundleSchema } from "../../api/contracts";

describe("内置 ZEN/JDM Skill 示例", () => {
  it.each([
    ["表达式", expression],
    ["决策表", table],
    ["同包子决策", nested],
  ])("%s 示例直接满足锁定编辑器契约", (_name, content) => {
    expect(decisionModelSchema.safeParse(content).success).toBe(true);
  });

  it("Kafka 完整示例保留画布映射并使用真实编辑器支持的规则文件", () => {
    const bundle = bundleSchema.parse(kafkaPolicy);
    expect(bundle.kafka_inputs?.entries[0].source_schema).toEqual(kafkaSchema);
    expect(bundle.kafka_inputs?.entries[0].request.business_id).toBe(
      "/order/id",
    );
    expect(bundle.kafka_inputs?.entries[0].data.amount).toBe("/order/amount");
    expect(
      decisionModelSchema.safeParse(bundle.rules["expression.jdm.json"])
        .success,
    ).toBe(true);
  });
});

it.each([
  ["首次命中", branchBundle],
  ["嵌套", nestedBranchBundle],
])("%s Skill 业务示例通过前端结构校验及画布往返", (_label, build) => {
  const bundle = build();
  expect(fromEditorGraph(toEditorGraph(bundle.graph), bundle.graph)).toEqual(
    bundle.graph,
  );
  for (const rule of Object.values(bundle.rules))
    expect(decisionModelSchema.safeParse(rule).success).toBe(true);
});
