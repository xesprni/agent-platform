/** 自动生成自Agent模型、上下文及执行预算OpenAPI边界；运行pnpm api:generate，禁止手改。 */
export const agentBudgetLimits = {
  modelMaxTokens: { minimum: 1, maximum: 524288 },
  contextTokenBudget: { minimum: 1000, maximum: 128000 },
  execution: {
    timeout_seconds: { minimum: 1, maximum: 86400 },
    max_model_calls: { minimum: 1, maximum: 10000 },
    max_tool_calls: { minimum: 1, maximum: 100000 },
    max_tokens: { minimum: 100, maximum: 1000000000 },
    max_concurrency: { minimum: 1, maximum: 16 },
  },
} as const;
