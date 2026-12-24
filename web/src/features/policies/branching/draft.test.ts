import { expect, it } from "vitest";
import { branchBundle, nestedBranchBundle } from "../branching.test-support";
import {
  mergeSourceNodes,
  renamePolicyNode,
  setBranchTarget,
  updateBranch,
} from "./draft";

it("调整一个出口保持同源其他出口及汇合映射", () => {
  const original = branchBundle();
  const result = setBranchTarget(
    original,
    "eligibility_branch",
    "blocked",
    "result_merge",
  );
  expect(result.graph.edges).toContainEqual({
    source: "eligibility_branch",
    source_case: "continue",
    target: "signals",
  });
  expect(result.graph.edges).toContainEqual({
    source: "eligibility_branch",
    source_case: "blocked",
    target: "result_merge",
  });
  expect(result.graph.nodes).toEqual(original.graph.nodes);
});
it("添加/删除条件同步结果映射，保留既有字段及默认出口", () => {
  const original = branchBundle();
  const node = original.graph.nodes.find((item) => item.id === "eligibility_branch");
  if (!node?.config.branch) throw new Error("fixture 缺少分支");
  const added = updateBranch(original, node, {
    ...node.config.branch,
    cases: [
      ...node.config.branch.cases,
      { id: "second", label: "第二条件", condition: "false" },
    ],
  });
  const merge = added.graph.nodes.find((item) => item.id === "result_merge")
    ?.config.merge;
  expect(merge?.cases.map((entry) => entry.case_id)).toEqual([
    "blocked",
    "second",
    "continue",
  ]);
  expect(merge?.cases[1].bindings).toEqual({ decision: "", reason: "" });
  const removed = updateBranch(added, node, {
    ...node.config.branch,
    cases: [{ id: "second", label: "第二条件", condition: "false" }],
  });
  expect(
    removed.graph.edges.some((edge) => edge.source_case === "blocked"),
  ).toBe(false);
  expect(
    removed.graph.nodes
      .find((item) => item.id === "result_merge")
      ?.config.merge?.cases.map((entry) => entry.case_id),
  ).toEqual(["second", "continue"]);
});
it("重命名同时维护配对、普通映射、路径映射与出口", () => {
  const original = branchBundle().graph;
  const renamed = renamePolicyNode(original, "eligibility_branch", "gate");
  expect(
    renamed.nodes.find((node) => node.kind === "merge")?.config.merge
      ?.branch_ref,
  ).toBe("gate");
  expect(
    renamed.edges.find((edge) => edge.source_case === "blocked")?.source,
  ).toBe("gate");
  const outputRenamed = renamePolicyNode(renamed, "reject", "denied");
  expect(
    outputRenamed.nodes.find((node) => node.kind === "merge")?.config.merge
      ?.cases[0].bindings.decision,
  ).toBe("nodes.denied.decision");
  expect(() => renamePolicyNode(original, "reject", "output")).toThrow(
    "已存在",
  );
  expect(() => renamePolicyNode(original, "reject", "123")).toThrow("节点 ID");
});
it("来源选择仅暴露当前路径与公共祖先", () => {
  const graph = branchBundle().graph;
  const rejected = mergeSourceNodes(
    graph,
    "result_merge",
    "eligibility_branch",
    "blocked",
  ).map((node) => node.id);
  expect(rejected).toEqual(
    expect.arrayContaining(["precheck", "eligibility_branch", "reject"]),
  );
  expect(rejected).not.toContain("signals");
  expect(rejected).not.toContain("normal_result");
  const continued = mergeSourceNodes(
    graph,
    "result_merge",
    "eligibility_branch",
    "continue",
  ).map((node) => node.id);
  expect(continued).toContain("normal_result");
  expect(continued).not.toContain("reject");
});
it("外层路径来源不暴露内层互斥路径输出", () => {
  const graph = nestedBranchBundle().graph;
  const outer = graph.nodes.find((node) => node.kind === "branch");
  const merge = graph.nodes.find(
    (node) => node.config.merge?.branch_ref === outer?.id,
  );
  if (!outer?.config.branch || !merge) throw new Error("fixture 缺少嵌套结构");
  const allowed = mergeSourceNodes(
    graph,
    merge.id,
    outer.id,
    outer.config.branch.default_case.id,
  );
  expect(allowed.map((node) => node.id)).toEqual(
    expect.arrayContaining([
      "precheck",
      "eligibility_branch",
      "review_branch",
      "review_merge",
    ]),
  );
  for (const internalId of [
    "reject",
    "review_result",
    "signals",
    "normal_result",
  ])
    expect(allowed.map((node) => node.id)).not.toContain(internalId);
  for (const inner of graph.nodes.filter(
    (node) => node.kind === "branch" && node.id !== outer.id,
  )) {
    const innerMerge = graph.nodes.find(
      (node) => node.config.merge?.branch_ref === inner.id,
    );
    if (allowed.some((node) => node.id === inner.id) && innerMerge)
      expect(allowed.map((node) => node.id)).toContain(innerMerge.id);
  }
});
