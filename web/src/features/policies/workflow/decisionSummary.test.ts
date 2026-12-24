import { expect, it } from "vitest";
import { emptyBundle } from "../api";
import template from "../editors/ruleset-template.json";
import { decisionRows, workflowDecisionSummary } from "./decisionSummary";
it("统计实际引用的规则行、分支与汇合，共用规则文件不重复计算", () => {
  const bundle = emptyBundle();
  bundle.rules = { "review.json": template, "unused.json": template };
  bundle.graph.nodes.push(
    {
      id: "rules_a",
      kind: "ruleset",
      config: { rule_ref: "review.json" },
      bindings: {},
    },
    {
      id: "rules_b",
      kind: "ruleset",
      config: { rule_ref: "review.json" },
      bindings: {},
    },
    { id: "branch", kind: "branch", config: {}, bindings: {} },
    { id: "merge", kind: "merge", config: {}, bindings: {} },
  );
  expect(workflowDecisionSummary(bundle)).toEqual({
    rulesets: 2,
    rules: 2,
    branches: 1,
    merges: 1,
  });
  expect(decisionRows(undefined)).toBe(0);
});
