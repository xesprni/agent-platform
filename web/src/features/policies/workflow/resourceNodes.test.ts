import { expect, it } from "vitest";
import { bundleSchema } from "../../../api/contracts";
import { emptyBundle } from "../api";
import { appendConnectionNode, intelligentNodeConfig } from "./resourceNodes";
import { workflowNodeLabel, workflowNodeSummary } from "./nodePresentation";
const connection = {
  id: "connection",
  revision: 3,
  kind: "clickhouse" as const,
  config: { host: "127.0.0.1", port: 18123, database: "demo" },
  secret_ref: "reference-only",
};
it("选择数据库将连接、操作和节点原子加入草稿，旧图与版本不变", () => {
  const original = emptyBundle();
  const next = appendConnectionNode(original, connection);
  const parsed = bundleSchema.parse(next.bundle);
  expect(original.graph.nodes).toHaveLength(2);
  expect(parsed.graph.nodes).toHaveLength(3);
  expect(workflowNodeLabel(parsed.graph.nodes[2], parsed)).toBe("数据库查询");
  expect(parsed.connections["connection@r3"].revision).toBe(3);
  expect(parsed.operations[`${next.id}_query`].connection_ref).toBe(
    "connection@r3",
  );
  expect(parsed.operations[`${next.id}_query`].query).toContain(
    "SELECT 1 AS ready",
  );
  expect(workflowNodeSummary(parsed.graph.nodes[2], parsed)?.detail).toContain(
    "固定 r3",
  );
});
it("HTTP使用合法相对路径，重复添加不覆盖其他操作，Redis不得冒充SQL", () => {
  const first = appendConnectionNode(emptyBundle(), {
    ...connection,
    kind: "http",
    config: { base_url: "http://127.0.0.1:29280" },
  });
  const second = appendConnectionNode(first.bundle, {
    ...connection,
    kind: "http",
    config: { base_url: "http://127.0.0.1:29280" },
  });
  expect(first.id).not.toBe(second.id);
  expect(workflowNodeLabel(first.bundle.graph.nodes[2], first.bundle)).toBe(
    "HTTP API 请求",
  );
  expect(second.bundle.operations[`${first.id}_query`].path).toBe("/");
  expect(Object.keys(second.bundle.operations)).toHaveLength(2);
  expect(() =>
    appendConnectionNode(emptyBundle(), { ...connection, kind: "redis" }),
  ).toThrow("不支持");
});
it("卡片提示下一步，空规则集不提示选择外部文件", () => {
  const bundle = emptyBundle();
  const [input, output] = bundle.graph.nodes;
  expect(workflowNodeSummary(input, bundle)?.detail).toContain("未绑定字段");
  expect(workflowNodeSummary(output, bundle)?.detail).toBe("未配置外部投递");
  const rules = workflowNodeSummary(
    { id: "review", kind: "ruleset", config: {}, bindings: {} },
    bundle,
  );
  expect(rules?.detail).toBe("在节点内新建规则");
});
it("Skill使用模型执行；MCP必须走已发布Agent契约", () => {
  expect(intelligentNodeConfig("skill").llm?.output_mode).toBe("text");
  expect(intelligentNodeConfig("mcp").agent?.profile_id).toBe("");
  expect(intelligentNodeConfig("mcp").llm).toBeUndefined();
});
