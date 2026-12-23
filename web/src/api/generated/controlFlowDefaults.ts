/** 自动生成自后端策略图与编译预算；运行 pnpm api:generate，禁止手改。 */
export const policyNodeKinds = [
  "context",
  "data",
  "list_lookup",
  "knowledge",
  "feature",
  "ruleset",
  "llm",
  "policy",
  "tool",
  "agent",
  "aggregate",
  "branch",
  "merge",
  "output",
] as const;
export const controlFlowDefaults = {
  idPattern: "^[A-Za-z][A-Za-z0-9_-]{0,63}$",
  maxCases: 32,
  maxConditionLength: 8192,
  maxLabelLength: 100,
  reasons: {
    NOT_SELECTED: "BRANCH_NOT_SELECTED",
    UNAVAILABLE: "BRANCH_UNAVAILABLE",
  },
  version: 1,
} as const;
export const jdmEditorLimits = {
  maxBundleBytes: 4194304,
  maxGraphEdges: 2048,
  maxRuleNodes: 1024,
} as const;
