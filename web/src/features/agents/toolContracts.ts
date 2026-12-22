/** JsonObject 服务端接口逐字段校验，禁止把原始 JSON 断言为目录或预览。 */
import { z } from "zod";
import { jsonObject, policyConnectionConfigSchema } from "../../api/contracts";
export const toolFamilySchema = z.enum([
  "rules",
  "data_operations",
  "connections",
  "database_receipts",
  "doris",
  "database",
  "history",
  "lists",
  "skills",
]);
export type ToolFamily = z.infer<typeof toolFamilySchema>;
export class AgentToolFamilies {
  static readonly labels: Record<ToolFamily, string> = {
    rules: "规则与策略",
    data_operations: "数据操作",
    connections: "连接发现与检查",
    database_receipts: "数据库执行回执",
    doris: "历史 Doris 只读工具",
    database: "数据库账号执行",
    history: "运行历史与分析",
    lists: "名单管理",
    skills: "Skill 管理",
  };
}
export const toolCatalogSchema = z.object({
  items: z.array(
    z.object({
      name: z.string(),
      wire_name: z.string(),
      description: z.string(),
      input_schema: jsonObject,
      required_permissions: z.array(z.string()),
      available: z.boolean(),
      forced_interrupt: z.boolean(),
      analysis_allowed: z.boolean(),
      side_effect: z.boolean(),
      family: toolFamilySchema,
    }),
  ),
});
export const mcpCatalogSchema = z.object({
  asset_id: z.string(),
  revision: z.number().int(),
  digest: z.string(),
  transport: z.string(),
  enabled: z.boolean(),
  has_credential: z.boolean(),
  schema_discovery: z.literal("runtime"),
  items: z.array(z.object({ name: z.string() })),
  total: z.number().int(),
});
export const dorisResourceSchema = z.object({
  connection_id: z.string(),
  name: z.string(),
  revision: z.number().int(),
  doris_version: policyConnectionConfigSchema.shape.doris_version,
  enabled: z.boolean(),
  deleted: z.boolean(),
  catalog: z.literal("internal"),
  database: z.string(),
  tables: z.record(z.string(), z.array(z.string())),
  can_analyze: z.boolean(),
});
export const runtimePreviewSchema = z.object({
  default_mcp: z.string().nullish(),
  profile_id: z.string(),
  revision: z.number().int(),
  schema_version: z.literal(4),
  skills: z.array(
    z.object({
      skill_id: z.string(),
      revision: z.number().int(),
      digest: z.string(),
      runtime_name: z.string(),
      source: z.string(),
      path: z.string(),
      enabled: z.boolean(),
    }),
  ),
  skill_budget: z
    .object({
      file_count: z.number().int().nonnegative(),
      state_bytes: z.number().int().nonnegative(),
      state_limit_bytes: z.number().int().positive(),
      remaining_initial_state_bytes: z.number().int().nonnegative(),
    })
    .nullish(),
  mcp_connections: z.array(
    z.object({
      connection_id: z.string(),
      revision: z.number().int(),
      digest: z.string(),
      selection_source: z.enum(["fixed_manifest", "draft_current"]),
      allowed_tools: z.array(z.string()),
      registered_tools: z.array(z.string()),
      timeout_seconds: z.number(),
      enabled: z.boolean(),
    }),
  ),
  issues: z.array(
    z.object({
      resource_id: z.string(),
      code: z.string(),
      message: z.string(),
    }),
  ),
  workspace: z
    .object({ mode: z.enum(["thread_draft", "read_only"]) })
    .nullable(),
  memory: z.object({
    context_scope: z.enum(["thread", "run"]),
    cross_thread: z.boolean(),
    experience_namespace: z.literal("v4"),
    imports_legacy_experience: z.literal(false),
    retention_days: z.number(),
  }),
  interrupts: z.object({
    forced_builtin: z.array(z.string()),
    all_mcp_forced: z.literal(true),
    additional_builtin: z.array(z.string()),
  }),
  notice: z.string(),
});
export type RuntimePreview = z.infer<typeof runtimePreviewSchema>;
export class AgentToolDefaults {
  static readonly mcpTimeoutSeconds = 30;
  static readonly dorisMaxRows = 100;
  static readonly dorisTimeoutMs = 10000;
  static readonly maxBindings = 10;
}
