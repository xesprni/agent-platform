/** Agent Profile 表单契约；所有调用身份由服务端会话注入。 */
import { z } from "zod";
import { agentConfigDefaults } from "../../api/generated/agentDefaults";
import { agentToolLimits } from "../../api/generated/agentToolLimits";
import { agentBudgetLimits } from "../../api/generated/agentBudgetLimits";
import { databaseBindingsSchema } from "./databaseContracts";
import { jsonObject } from "../../api/contracts";
export {
  dorisBindingSchema,
  listResourceScopeSchema,
  skillResourceScopeSchema,
} from "../../api/toolBindingContracts";
export type {
  DorisBinding,
  ListResourceScope,
} from "../../api/toolBindingContracts";
import {
  dorisBindingSchema,
  listResourceScopeSchema,
  skillResourceScopeSchema,
} from "../../api/toolBindingContracts";
export const mcpBindingSchema = z.object({
  connection_id: z.string(),
  allowed_tools: z.array(z.string()),
  timeout_seconds: z.number(),
});
export type MCPBinding = z.infer<typeof mcpBindingSchema>;
export interface AgentConfigFieldsProps {
  config: AgentConfig;
  onChange: (config: AgentConfig) => void;
}
/** 单次输出额度与后端同源，供配置解析、字段提示和草稿保存共用。 */
export const modelOutputTokensSchema = z
  .number()
  .int()
  .min(agentBudgetLimits.modelMaxTokens.minimum)
  .max(agentBudgetLimits.modelMaxTokens.maximum);
/** 最新可编辑配置；历史JSON由独立修订接口读取，不在这里补字段升级。 */
export const agentConfigSchema = z
  .object({
    schema_version: z.literal(4),
    basic: z.object({
      scenario: z.string().min(1).max(120),
      default_policy_id: z.string().nullable().optional(),
    }),
    model: z.object({
      connection_id: z.string(),
      model_id: z.string(),
      temperature: z.number().nullable().optional(),
      top_p: z.number().nullable().optional(),
      max_tokens: modelOutputTokensSchema,
      streaming: z.boolean(),
      request_timeout_seconds: z.number().nullable(),
      retry: z.object({ max_retries: z.number(), backoff_seconds: z.number() }),
    }),
    prompt: z.object({
      protocol_version: z.literal(2),
      system_prompt: z.string(),
      task_template: z.string(),
      input_schema: jsonObject,
      output_schema: jsonObject.nullable().optional(),
      input_mode: z.enum(["text", "json"]),
      output_mode: z.enum(["text", "json_schema"]),
      allowed_variables: z.array(
        z.enum(["input", "policy_id", "thread_id", "scenario"]),
      ),
      examples: z.array(
        z.object({
          input: z.union([z.string(), jsonObject]),
          output: z.union([z.string(), jsonObject]),
        }),
      ),
    }),
    skills: z.array(
      z.object({
        skill_id: z.string(),
        revision: z.number(),
        enabled: z.boolean(),
      }),
    ),
    tools: z
      .object({
        builtin: z.array(z.string()).max(agentToolLimits.maxBuiltins),
        mcp_connections: z.array(mcpBindingSchema),
        doris_connections: z.array(dorisBindingSchema),
        database_connections: databaseBindingsSchema.optional(),
        knowledge_base_ids: z.array(z.string()).optional(),
      })
      .strict(),
    workspace: z.object({ mode: z.enum(["thread_draft", "read_only"]) }),
    memory: z.object({
      enabled: z.boolean(),
      cross_thread: z.boolean(),
      retention_days: z.number(),
      context_token_budget: z
        .number()
        .int()
        .min(agentBudgetLimits.contextTokenBudget.minimum)
        .max(agentBudgetLimits.contextTokenBudget.maximum)
        .nullable(),
    }),
    execution: z.object({
      timeout_seconds: z
        .number()
        .int()
        .min(agentBudgetLimits.execution.timeout_seconds.minimum)
        .max(agentBudgetLimits.execution.timeout_seconds.maximum)
        .nullable(),
      max_model_calls: z
        .number()
        .int()
        .min(agentBudgetLimits.execution.max_model_calls.minimum)
        .max(agentBudgetLimits.execution.max_model_calls.maximum),
      max_tool_calls: z
        .number()
        .int()
        .min(agentBudgetLimits.execution.max_tool_calls.minimum)
        .max(agentBudgetLimits.execution.max_tool_calls.maximum),
      max_tokens: z
        .number()
        .int()
        .min(agentBudgetLimits.execution.max_tokens.minimum)
        .max(agentBudgetLimits.execution.max_tokens.maximum),
      max_concurrency: z
        .number()
        .int()
        .min(agentBudgetLimits.execution.max_concurrency.minimum)
        .max(agentBudgetLimits.execution.max_concurrency.maximum),
      interrupt_tools: z.array(z.string()).max(agentToolLimits.maxBuiltins),
    }),
    permissions: z.object({
      policy_scope: z.enum(["selected", "tenant"]).optional(),
      policy_ids: z.array(z.string()),
      connection_ids: z.array(z.string()),
      list_scope: listResourceScopeSchema.optional(),
      skill_scope: skillResourceScopeSchema.optional(),
    }),
  })
  .strict();
export type AgentConfig = z.infer<typeof agentConfigSchema>;
/** 目录只读取元数据，旧记录不能让整张列表因执行配置解析失败。 */
export const agentSummarySchema = z.object({
  id: z.string(),
  owner_id: z.string().optional(),
  visibility: z.enum(["private", "tenant"]).optional(),
  schema_version: z.number().optional(),
  name: z.string(),
  description: z.string().nullable().optional(),
  enabled: z.boolean(),
  revision: z.number(),
  active_revision: z.number().nullable(),
  deleted_at: z.string().nullable().optional(),
  dependency_notice: z.string().nullable().optional(),
  active_policy_ids: z.array(z.string()).optional(),
  active_policy_scope: z.enum(["selected", "tenant"]).optional(),
  execution_available: z.boolean().optional(),
});
export type AgentSummary = z.infer<typeof agentSummarySchema>;
export const agentSchema = agentSummarySchema.extend({
  dependency_bindings: z
    .object({ model_revision: z.number().int().positive() })
    .nullish(),
  config: agentConfigSchema,
});
export type Agent = z.infer<typeof agentSchema>;
/** 会话候选绑定；修订随每轮显式输入校验，候选身份不能切换。 */
export const policyContextSchema = z.object({
  policy_id: z.string(),
  change_id: z.string().nullable().optional(),
  expected_revision: z.number().int().positive().nullable().optional(),
});
export type AgentPolicyContext = z.infer<typeof policyContextSchema>;
export const threadSchema = z
  .object({
    id: z.string(),
    profile_id: z.string(),
    profile_name: z.string().optional(),
    latest_run_status: z.string().nullable().optional(),
    title: z.string(),
    policy_context: policyContextSchema.nullable().optional(),
    profile_revision: z.number().int().positive().nullable().optional(),
    profile_notice: z.string().nullable().optional(),
    input_mode: z.enum(["text", "json"]).nullable().optional(),
    prompt_protocol_version: z.number().nullable().optional(),
    context_notice: z.string().nullable().optional(),
    active_run_id: z.string().nullable().optional(),
    latest_run_id: z.string().nullable().optional(),
    created_at: z.string().optional(),
  })
  .passthrough();
export const messageSchema = z.object({
  id: z.string(),
  run_id: z.string().nullable().optional(),
  role: z.string(),
  content: z.string(),
  created_at: z.string().optional(),
});
export type AgentMessage = z.infer<typeof messageSchema>;
const pendingApprovalSchema = z.object({
  attempt: z.number().int().positive(),
  actions: z.array(
    z.object({
      name: z.string(),
      description: z.string().nullish(),
      args: jsonObject,
      args_truncated: z.boolean().optional(),
    }),
  ),
});
export type PendingAgentApproval = z.infer<typeof pendingApprovalSchema>;

export const agentRunSchema = z
  .object({
    id: z.string(),
    status: z.string(),
    profile_revision: z.number().optional(),
    pending_approval: pendingApprovalSchema.nullish(),
  })
  .passthrough();
export const eventSchema = z.object({
  id: z.string(),
  sequence: z.number(),
  type: z.string(),
  payload: jsonObject,
  created_at: z.string().optional(),
});
export type AgentEvent = z.infer<typeof eventSchema>;
export class AgentDefaults {
  static readonly maxEvents = 500;
  /** 仅限制客户端流式预览的 UTF-16 长度；服务端正文和持久消息不裁剪。 */
  static readonly maxReplyCharacters = 1048576;
  static readonly maxFrameBytes = 1048576;
  static readonly projectionWindowMs = 50;
  static readonly reconnectMs = 1500;
  static readonly reconnectDelaysMs = [
    AgentDefaults.reconnectMs,
    3000,
    6000,
    12000,
    30000,
  ];
  static readonly reconnectAttempts = 10;
  static readonly jitter = 0.2;
  static readonly fatalStreamStatuses = new Set([400, 401, 403, 404, 410, 422]);
  static readonly streamStopStates = new Set([
    "SUCCEEDED",
    "FAILED",
    "CANCELLED",
    "TIMED_OUT",
    "WAITING_APPROVAL",
    "RECOVERY_PENDING",
    "INTERRUPTED",
  ]);
}
/** 每次创建独立草稿；默认值来自后端工厂的生成文件，不共享可变数组。 */
export function defaultConfig(): AgentConfig {
  return agentConfigSchema.parse(agentConfigDefaults);
}
