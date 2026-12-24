/** 自动生成自 Agent 工具的 OpenAPI 数量约束；运行 npm run api:generate，禁止手改。 */
export const agentToolLimits = {
  maxBuiltins: 64,
  maxKnowledgeBases: 10,
  maxManagedSkills: 100,
} as const;
