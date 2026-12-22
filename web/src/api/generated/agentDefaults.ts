/** 自动生成自后端AgentConfig默认工厂；运行pnpm api:generate，禁止手改。 */
import type { components } from "./openapi";
export const agentConfigDefaults: components["schemas"]["AgentConfig"] = {
  basic: { default_policy_id: null, scenario: "general" },
  execution: {
    interrupt_tools: [],
    max_concurrency: 1,
    max_model_calls: 10000,
    max_tokens: 1000000000,
    max_tool_calls: 100000,
    timeout_seconds: null,
  },
  memory: {
    context_token_budget: null,
    cross_thread: false,
    enabled: true,
    retention_days: 30,
  },
  model: {
    connection_id: "",
    max_tokens: 160000,
    model_id: "",
    request_timeout_seconds: null,
    retry: { backoff_seconds: 0.5, max_retries: 2 },
    streaming: true,
    temperature: null,
    top_p: null,
  },
  permissions: {
    connection_ids: [],
    list_scope: { list_ids: [], mode: "selected" },
    policy_ids: [],
    policy_scope: "selected",
    skill_scope: { mode: "selected", skill_ids: [] },
  },
  prompt: {
    allowed_variables: ["input"],
    examples: [],
    input_mode: "text",
    input_schema: {},
    output_mode: "text",
    output_schema: null,
    protocol_version: 2,
    system_prompt:
      "你是风控规则分析助手。基于证据分析，所有规则变更必须人工审核。",
    task_template: "{input}",
  },
  schema_version: 4,
  skills: [],
  tools: {
    builtin: [],
    database_connections: [],
    doris_connections: [],
    mcp_connections: [],
  },
  workspace: { mode: "thread_draft" },
};
