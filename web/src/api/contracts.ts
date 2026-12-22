/** HTTP 边界的运行时校验。任意业务 JSON 只在配置编辑器中使用，协议字段保持具名类型。 */
import {
  workflowToolSchema,
  workflowAgentSchema,
  workflowPolicySchema,
} from "./workflowContracts";
import { z } from "zod";
import { rolloutDecisionSchema } from "./policyTraffic";
import { workflowBusinessDomains } from "./generated/workflowBusinessDomains";
import { llmConfigSchema, policyAssetBindingSchema } from "./llmContracts";
import { branchConfigSchema, mergeConfigSchema } from "./controlFlowContracts";
import {
  controlFlowDefaults,
  policyNodeKinds,
} from "./generated/controlFlowDefaults";
import { kafkaInputsSchema } from "./kafkaInputContracts";
import {
  policyFallbackSchema,
  resultSourceSchema,
} from "./policyFallbackContracts";
import {
  resultOutputReadSchema,
  resultOutputSchema,
} from "./resultOutputContracts";
import { policyListBindingSchema } from "./listContracts";
import {
  featureDefinitionSchema,
  temporalParameterSchema,
} from "./featureContracts";
export const jsonObject = z.record(z.string(), z.unknown());
export type JsonObject = z.infer<typeof jsonObject>;
export const userSchema = z.object({
  id: z.string(),
  tenant_id: z.string(),
  username: z.string(),
  is_admin: z.boolean().optional(),
  permissions: z.array(z.string()),
  display_name: z.string().optional(),
  kind: z.string().optional(),
  mfa_enabled: z.boolean().optional(),
  // 兼容旧服务端：只有当前会话明确返回 false 时才允许密码登录直达业务。
  mfa_required: z.boolean().default(true),
  session_expires_at: z.string().nullable().optional(),
  roles: z
    .array(
      z.object({
        id: z.string(),
        code: z.string(),
        name: z.string(),
        enabled: z.boolean(),
      }),
    )
    .optional(),
});
export type User = z.infer<typeof userSchema>;
export const loginSchema = z.object({
  access_token: z.string(),
  token_type: z.string(),
  user: userSchema,
});
export const checkRequirementsSchema = z.object({
  fixed_samples_required: z.boolean(),
  historical_replay_required: z.boolean(),
  fixed_samples: z.array(
    z.object({
      id: z.string(),
      inputs: jsonObject,
      expected_result: jsonObject,
    }),
  ),
  minimum_replay_samples: z.number(),
  minimum_replay_coverage: z.number(),
});
export type CheckRequirements = z.infer<typeof checkRequirementsSchema>;
export const policySchema = z.object({
  business_domain: z.enum(workflowBusinessDomains).nullish(),
  paused: z.boolean().optional(),
  lifecycle_revision: z.number().int().positive().optional(),
  status: z.enum(["UNPUBLISHED", "PUBLISHED", "PAUSED"]).optional(),
  created_at: z.string().optional(),
  id: z.string(),
  name: z.string(),
  scenario: z.string(),
  description: z.string().nullable().optional(),
  active_version: z.number().nullable(),
  rollout_active: z.boolean().optional(),
  deleted_at: z.string().nullable().optional(),
  check_requirements: checkRequirementsSchema.nullable().optional(),
});
/** 保留未知字段供高级编辑诊断，避免读取旧包时静默剥离；最终可执行性由服务端严格检查。 */
export const qualitySchema = z
  .object({
    required: z.boolean().optional(),
    max_age_seconds: z
      .number()
      .int()
      .min(0)
      .max(31536000)
      .nullable()
      .optional(),
    watermark_path: z.string().nullable().optional(),
    require_watermark: z.boolean().optional(),
  })
  .passthrough();
export const nodeConfigSchema = z
  .object({
    display_name: z.string().max(100).nullable().optional(),
    capability_description: z.string().max(500).nullable().optional(),
    knowledge: z
      .object({ base_id: z.string(), revision: z.number().int().positive() })
      .nullish(),
    operation_ref: z.string().nullable().optional(),
    list_ref: z.string().nullable().optional(),
    rule_ref: z.string().nullable().optional(),
    llm: llmConfigSchema.optional(),
    tool: workflowToolSchema.optional(),
    policy: workflowPolicySchema.optional(),
    agent: workflowAgentSchema.optional(),
    branch: branchConfigSchema.optional(),
    merge: mergeConfigSchema.optional(),
    expressions: z.record(z.string(), z.string()).optional(),
    features: z.record(z.string(), featureDefinitionSchema).optional(),
    when: z.string().nullable().optional(),
    inherit_input_from: z
      .string()
      .regex(/^(?:[A-Za-z][A-Za-z0-9_-]{0,63})?$/)
      .nullable()
      .optional(),
    input_schema: jsonObject.optional(),
    output_schema: jsonObject.optional(),
    quality: qualitySchema.optional(),
  })
  .passthrough();
export const operationSchema = z
  .object({
    revision: z.number().int().min(1).optional(),
    connection_ref: z.string(),
    query: z.string().nullable().optional(),
    path: z.string().nullable().optional(),
    method: z.enum(["GET", "POST"]).optional(),
    read_only: z.literal(true).optional(),
    timeout_seconds: z.number().positive().max(300).optional(),
    max_rows: z.number().int().min(1).max(10000).optional(),
    max_bytes: z.number().int().min(1).max(10485760).optional(),
    outputs: z.record(z.string(), z.string()).optional(),
    features: z.record(z.string(), featureDefinitionSchema).optional(),
    time_parameters: z.record(z.string(), temporalParameterSchema).optional(),
    input_schema: jsonObject.optional(),
    output_schema: jsonObject.optional(),
    quality: qualitySchema.optional(),
  })
  .passthrough();
/** 连接公开配置与后端预算一致；保留扩展键，但不接受已知字段的错误类型。 */
export const policyConnectionConfigSchema = z
  .object({
    host: z.string().nullable().optional(),
    port: z.number().int().min(1).max(65535).optional(),
    database: z.string().nullable().optional(),
    doris_version: z
      .union([z.literal(2), z.literal(4)])
      .nullable()
      .optional(),
    base_url: z.string().nullable().optional(),
    tls: z.boolean().optional(),
    ca_file: z.string().nullable().optional(),
    pool_size: z.number().int().min(1).max(100).optional(),
    max_overflow: z.number().int().min(0).max(100).optional(),
    pool_timeout_seconds: z.number().positive().max(120).optional(),
    connect_timeout_seconds: z.number().positive().max(120).optional(),
    read_timeout_seconds: z.number().positive().max(300).optional(),
    pool_pre_ping: z.boolean().optional(),
    http_max_connections: z
      .number()
      .int()
      .min(1)
      .max(200)
      .nullable()
      .optional(),
    http_max_keepalive_connections: z
      .number()
      .int()
      .min(0)
      .max(200)
      .nullable()
      .optional(),
    keepalive_expiry_seconds: z.number().positive().max(3600).optional(),
    write_timeout_seconds: z.number().positive().max(300).nullable().optional(),
    source_max_connections: z.number().int().min(1).max(1000).optional(),
    source_max_concurrency: z.number().int().min(1).max(1000).optional(),
    drain_timeout_seconds: z.number().positive().max(300).optional(),
    pool_recycle_seconds: z.number().int().min(30).max(86400).optional(),
    redis_database: z.number().int().min(0).optional(),
    kafka_bootstrap_servers: z.array(z.string()).optional(),
    kafka_security_protocol: z
      .enum(["PLAINTEXT", "SSL", "SASL_PLAINTEXT", "SASL_SSL"])
      .optional(),
    kafka_sasl_mechanism: z
      .enum(["PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512"])
      .optional(),
  })
  .passthrough();
export const connectionSnapshotSchema = z
  .object({
    id: z.string().min(1).max(128),
    revision: z.number().int().min(1),
    kind: z.enum([
      "sql",
      "doris",
      "postgresql",
      "sqlserver",
      "clickhouse",
      "starrocks",
      "http",
      "redis",
      "kafka",
    ]),
    config: policyConnectionConfigSchema,
    secret_ref: z.string().nullable().optional(),
  })
  .passthrough();
export const nodeSchema = z
  .object({
    id: z.string().regex(/^[A-Za-z][A-Za-z0-9_-]{0,63}$/),
    kind: z.enum(policyNodeKinds),
    config: nodeConfigSchema.prefault({}),
    bindings: z.record(z.string(), z.string()).prefault({}),
  })
  .passthrough();
export const bundleSchema = z
  .object({
    schema_version: z.literal(2),
    graph: z
      .object({
        control_flow_version: z.literal(controlFlowDefaults.version).optional(),
        nodes: z.array(nodeSchema).min(1).max(256),
        edges: z
          .array(
            z
              .object({
                source: z.string(),
                target: z.string(),
                source_case: z.string().optional(),
              })
              .passthrough(),
          )
          .max(2048),
      })
      .passthrough(),
    rules: z.record(z.string(), jsonObject),
    operations: z.record(z.string(), operationSchema),
    connections: z.record(z.string(), connectionSnapshotSchema),
    list_bindings: z.record(z.string(), policyListBindingSchema).optional(),
    model_bindings: z.record(z.string(), policyAssetBindingSchema).optional(),
    skill_bindings: z.record(z.string(), policyAssetBindingSchema).optional(),
    input_schema: jsonObject.prefault({}),
    output_schema: jsonObject.prefault({}),
    outputs: z.array(resultOutputSchema).max(20).optional(),
    kafka_inputs: kafkaInputsSchema.optional(),
    fallback: policyFallbackSchema.optional(),
  })
  .passthrough();
/** 历史读取只放宽已知旧 MySQL 输出引用；当前草稿和新提交继续使用 bundleSchema。 */
export const bundleReadSchema = bundleSchema.extend({
  outputs: z.array(resultOutputReadSchema).max(20).optional(),
});
export type DataOperation = z.infer<typeof operationSchema>;
export type ConnectionSnapshot = z.infer<typeof connectionSnapshotSchema>;
export type QualityPolicy = z.infer<typeof qualitySchema>;
export type PolicyBundle = z.infer<typeof bundleSchema>;
export type PolicyNode = z.infer<typeof nodeSchema>;
export const changeSchema = z.object({
  id: z.string(),
  policy_id: z.string(),
  origin: z.string().optional(),
  revision: z.number(),
  status: z.string(),
  bundle: bundleReadSchema,
  base_version: z.number().nullable(),
  check_report: z.unknown().optional(),
  content_digest: z.string().nullable().optional(),
});
export type Change = z.infer<typeof changeSchema>;
export const runSchema = z
  .object({
    id: z.string(),
    business_id: z.string().nullable(),
    status: z.string(),
    kind: z.string().optional(),
    mode: z.string().optional(),
    scenario: z.string().optional(),
    created_at: z.string().optional(),
    completed_at: z.string().nullable().optional(),
    attempt: z.number().int().nonnegative().optional(),
    policy_version: z.number().nullable().optional(),
    rollout: rolloutDecisionSchema.nullish(),
    policy_name: z.string().nullable().optional(),
    result: z.unknown().optional(),
    fallback_result: jsonObject.nullable().optional(),
    effective_result: jsonObject.nullable().optional(),
    result_source: resultSourceSchema.optional(),
    error: z.unknown().optional(),
  })
  .passthrough();
export const connectionSchema = z
  .object({
    id: z.string(),
    name: z.string(),
    kind: z.enum([
      "sql",
      "doris",
      "postgresql",
      "sqlserver",
      "clickhouse",
      "starrocks",
      "http",
      "redis",
      "kafka",
    ]),
    config: jsonObject.optional(),
    revision: z.number().optional(),
    active_revision: z.number().optional(),
  })
  .passthrough();
export const resourceSchema = z
  .object({
    id: z.string(),
    name: z.string(),
    revision: z.number().optional(),
    active_revision: z.number().nullable().optional(),
    config: jsonObject.optional(),
    status: z.string().optional(),
  })
  .passthrough();
export type Resource = z.infer<typeof resourceSchema>;
export const listSchema = <T extends z.ZodTypeAny>(item: T) =>
  z.object({ items: z.array(item), total: z.number() });
