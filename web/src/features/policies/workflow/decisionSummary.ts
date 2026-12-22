/** 判断能力摘要从已引用的规则表与控制节点推导，不执行条件。 */
import { z } from "zod";
import type { PolicyBundle } from "../../../api/contracts";
const ruleFileSchema = z.object({
  nodes: z.array(
    z.object({
      content: z
        .object({ rules: z.array(z.unknown()).optional() })
        .passthrough()
        .optional(),
    }),
  ),
});
export function decisionRows(value: unknown): number {
  const parsed = ruleFileSchema.safeParse(value);
  return parsed.success
    ? parsed.data.nodes.reduce(
        (total, node) => total + (node.content?.rules?.length ?? 0),
        0,
      )
    : 0;
}
export function workflowDecisionSummary(bundle: PolicyBundle) {
  const rulesets = bundle.graph.nodes.filter((node) => node.kind === "ruleset");
  const references = new Set(
    rulesets
      .map((node) => node.config.rule_ref)
      .filter((ref): ref is string => Boolean(ref)),
  );
  return {
    rulesets: rulesets.length,
    rules: [...references].reduce(
      (count, ref) => count + decisionRows(bundle.rules[ref]),
      0,
    ),
    branches: bundle.graph.nodes.filter((node) => node.kind === "branch")
      .length,
    merges: bundle.graph.nodes.filter((node) => node.kind === "merge").length,
  };
}
