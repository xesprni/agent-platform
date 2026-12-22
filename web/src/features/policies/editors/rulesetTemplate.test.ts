/** 纯 JDM 模板覆盖真实编辑器 schema；ZEN 的真实求值证据另外记录在任务验收。 */
import { expect, it } from "vitest";
import { decisionModelSchema } from "@gorules/jdm-editor/dist/schema";
import template from "./ruleset-template.json";
import withdrawalBundle from "../../../../../examples/withdrawal-risk/bundle.json";

it("提现完整示例的六份JDM满足真实编辑器schema并保留全部决策表", () => {
  const rules: Record<
    string,
    { nodes: { type: string }[]; edges: { type: string }[] }
  > = {};
  for (const [name, model] of Object.entries(withdrawalBundle.rules)) {
    rules[name] = decisionModelSchema.parse(model);
  }
  const bundle = { rules };
  expect(Object.keys(bundle.rules)).toEqual([
    "eligibility.json",
    "account.json",
    "device.json",
    "velocity.json",
    "amount.json",
    "compound.json",
  ]);
  for (const model of Object.values(bundle.rules)) {
    expect(model.edges).toHaveLength(2);
    expect(model.edges.every((edge) => edge.type === "edge")).toBe(true);
    expect(model.nodes.map((node) => node.type)).toEqual([
      "inputNode",
      "decisionTableNode",
      "outputNode",
    ]);
  }
  expect(bundle.rules).toEqual(withdrawalBundle.rules);
});
it("新增规则是可编辑决策表的完整输入→决策→输出，不是空图", () => {
  const model = decisionModelSchema.parse(template);
  expect(model.nodes.map((node) => node.type)).toEqual([
    "inputNode",
    "decisionTableNode",
    "outputNode",
  ]);
  expect(model.edges.map((edge) => [edge.sourceId, edge.targetId])).toEqual([
    ["input", "decision"],
    ["decision", "output"],
  ]);
  const table = model.nodes.find((node) => node.type === "decisionTableNode");
  expect(table?.content).toMatchObject({
    hitPolicy: "first",
    inputs: [{ id: "amount", field: "amount" }],
    outputs: [{ id: "decision", field: "decision" }],
    rules: [
      { amount: ">= 1000", decision: '"REVIEW"' },
      { amount: "", decision: '"PASS"' },
    ],
  });
});
it("每次克隆的规则互不影响，不会把一次单元格修改泄露到另一文件", () => {
  const first = structuredClone(template);
  const second = structuredClone(template);
  const table = first.nodes.find((node) => node.type === "decisionTableNode");
  if (!table?.content) throw new Error("模板缺少决策表");
  table.content.rules[0].decision = '"REJECT"';
  expect(second).toEqual(template);
});
