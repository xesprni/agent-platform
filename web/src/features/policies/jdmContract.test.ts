/** 与后端模型说明同源的示例必须能被实际编辑器读取，旧展示缺省不得改写原规则。 */
import { describe, expect, it } from "vitest";
import { decisionModelSchema } from "@gorules/jdm-editor/dist/schema";
import example from "../../../../src/agent_platform/modules/policies/jdm-example.json";
import { parseRuleSetForEditor, ruleSetIssueMessage } from "./jdmContract";

describe("原生JDM共享契约", () => {
  it("后端工具说明中的示例直接通过锁定编辑器schema", () => {
    const parsed = decisionModelSchema.safeParse(example);
    expect(parsed.success).toBe(true);
  });

  it("仅给旧规则缺省边类型创建视图副本，不改变调用方对象", () => {
    const parsed = decisionModelSchema.parse(example);
    const legacy = {
      ...parsed,
      edges: parsed.edges.map(({ id, sourceId, targetId }) => ({
        id,
        sourceId,
        targetId,
      })),
    };
    const original = structuredClone(legacy);
    expect(decisionModelSchema.safeParse(legacy).success).toBe(false);
    const view = parseRuleSetForEditor(legacy);
    expect(view.success).toBe(true);
    if (view.success) {
      expect(view.data.edges.map((edge) => edge.type)).toEqual([
        "edge",
        "edge",
      ]);
      expect(view.data.nodes).toEqual(legacy.nodes);
    }
    expect(legacy).toEqual(original);
  });

  it.each([null, "other", {}, 1])("不掩盖显式非法边类型 %s", (type) => {
    const parsed = decisionModelSchema.parse(example);
    const invalid = {
      ...parsed,
      edges: parsed.edges.map((edge) => ({ ...edge, type })),
    };
    const result = parseRuleSetForEditor(invalid);
    expect(result.success).toBe(false);
    if (!result.success) {
      expect(ruleSetIssueMessage(result.error.issues)).toContain(
        "edges[0].type",
      );
    }
  });

  it("不修补缺少的业务节点正文，诊断只给有界路径", () => {
    const parsed = decisionModelSchema.parse(example);
    const invalid = {
      ...parsed,
      nodes: parsed.nodes.map((node) =>
        node.type === "expressionNode" ? { ...node, content: {} } : node,
      ),
    };
    expect(parseRuleSetForEditor(invalid).success).toBe(false);
    const message = ruleSetIssueMessage([
      { path: ["nodes", 1, "content", "expressions"] },
      { path: ["x".repeat(10000)] },
      { path: ["another"] },
      { path: ["omitted"] },
    ]);
    expect(message).toContain("nodes[1].content.expressions");
    expect(message).not.toContain("omitted");
    expect(message.length).toBeLessThan(500);
  });
});
