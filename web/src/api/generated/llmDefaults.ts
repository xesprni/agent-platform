/** 自动生成自后端 LLM 节点配置；运行 pnpm api:generate，禁止手改。 */
export const llmDefaults = {
  model_ref: "",
  model_id: "",
  system_prompt: "",
  task_template: "{input}",
  output_mode: "text",
  skills: [],
  tools: { builtin: [], doris_connections: [], database_connections: [] },
  permissions: {
    policy_scope: "selected",
    policy_ids: [],
    connection_ids: [],
    list_scope: { mode: "selected", list_ids: [] },
    skill_scope: { mode: "selected", skill_ids: [] },
  },
  request_timeout_seconds: 30,
  timeout_seconds: 60,
  max_output_tokens: 4096,
  max_model_calls: 8,
  max_tool_calls: 16,
  max_tokens: 32768,
  temperature: null,
  top_p: null,
};
export const llmLimits = {
  request_timeout_seconds: { minimum: 1, maximum: 300, default: 30 },
  timeout_seconds: { minimum: 1, maximum: 300, default: 60 },
  max_output_tokens: { minimum: 1, maximum: 128000, default: 4096 },
  max_model_calls: { minimum: 1, maximum: 64, default: 8 },
  max_tool_calls: { minimum: 0, maximum: 128, default: 16 },
  max_tokens: { minimum: 1, maximum: 1048576, default: 32768 },
} as const;
export const llmTextLimits = {
  model_ref: 128,
  model_id: 200,
  system_prompt: 32000,
  task_template: 16000,
} as const;
export const llmMaxSkills = 16;
