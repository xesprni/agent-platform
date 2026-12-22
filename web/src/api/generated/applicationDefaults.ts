/** 自动生成自后端应用内部预算约束；运行 pnpm api:generate，禁止手改。 */
export const applicationBudgetLimits = {
  burst: { minimum: 1, maximum: 500, default: 20 },
  deadline_seconds: { minimum: 1, maximum: 3600, default: 120 },
  max_body_bytes: { minimum: 1024, maximum: 1048576, default: 1048576 },
  max_concurrent: { minimum: 1, maximum: 1000, default: 10 },
  max_result_bytes: { minimum: 1024, maximum: 1048576, default: 262144 },
  requests_per_minute: { minimum: 1, maximum: 6000, default: 120 },
  token_requests_per_minute: { minimum: 1, maximum: 600, default: 30 },
} as const;
export const applicationBudgetDefaults = {
  burst: 20,
  deadline_seconds: 120,
  max_body_bytes: 1048576,
  max_concurrent: 10,
  max_result_bytes: 262144,
  requests_per_minute: 120,
  token_requests_per_minute: 30,
} as const;
