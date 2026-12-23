/** 与后端模型说明同源的示例必须能被实际编辑器读取，旧展示缺省不得改写原规则。 */
import { describe, expect, it, vi } from "vitest";
import { decisionModelSchema } from "@gorules/jdm-editor/dist/schema";
import example from "../../../../src/agent_platform/modules/policies/jdm-example.json";
import { jdmEditorLimits } from "../../api/generated/controlFlowDefaults";
import { parseRuleSetForEditor, ruleSetIssueMessage } from "./jdmContract";

function expectEarlyRejection(rule: unknown, path: string, reason: string) {
  const parse = vi.spyOn(decisionModelSchema, "safeParse");
  try {
    const result = parseRuleSetForEditor(rule);
    expect(parse).not.toHaveBeenCalled();
    expect(result.success).toBe(false);
    if (!result.success) {
      expect(result.error.issues[0].path).toEqual([path]);
      expect(ruleSetIssueMessage(result.error.issues)).toContain(reason);
    }
  } finally {
    parse.mockRestore();
  }
}

describe("原生JDM共享契约", () => {
  it("后端工具说明中的示例直接通过锁定编辑器schema", () => {
    const parsed = decisionModelSchema.safeParse(example);
    expect(parsed.success).toBe(true);
    expect(parseRuleSetForEditor(example)).toEqual(parsed);
  });

  it.each([
    ["nodes", jdmEditorLimits.maxRuleNodes],
    ["edges", jdmEditorLimits.maxGraphEdges],
  ] as const)("允许 %s 达到预算，超出一项时不调用编辑器", (path, limit) => {
    const items = Array.from({ length: limit }, (_, index) => ({
      ...example[path][0],
      id: String(index),
    }));
    const rule = { ...example, [path]: items };
    expect(parseRuleSetForEditor(rule).success).toBe(true);
    items.push({ ...items[0], id: "extra" });
    expectEarlyRejection(rule, path, String(limit));
  });

  it("按原规则紧凑 JSON 的 UTF-8 字节计量，边界通过，多一个字节拒绝", () => {
    const rule = { ...example, note: "中文😀" };
    const size = new TextEncoder().encode(JSON.stringify(rule)).byteLength;
    rule.note += "a".repeat(jdmEditorLimits.maxBundleBytes - size);
    expect(parseRuleSetForEditor(rule).success).toBe(true);
    rule.note += "b";
    expectEarlyRejection(rule, "content", "字节");
  });

  it("无法序列化时安全拒绝，不把异常或原文送入编辑器", () => {
    const invalid: Record<string, unknown> = { ...example };
    invalid.self = invalid;
    expectEarlyRejection(invalid, "content", "无法序列化");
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
