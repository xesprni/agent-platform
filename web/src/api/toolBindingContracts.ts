/** Agent 与策略 LLM 共用的固定工具绑定；不依赖页面或完整策略包，避免循环初始化。 */
import { z } from "zod";
import { agentToolLimits } from "./generated/agentToolLimits";
import { listContractDefaults } from "./generated/listDefaults";
export class DatabaseAccountProtocol {
  static readonly version = 1;
  static readonly accessMode = "database_account";
  static readonly toolName = "database.execute";
}
export class DatabaseBindingLimits {
  static readonly maximum = 10;
  static readonly defaultMaxRows = 1000;
  static readonly timeoutMs = 30000;
}
export const databaseBindingSchema = z.object({
  binding_protocol_version: z.literal(DatabaseAccountProtocol.version),
  access_mode: z.literal(DatabaseAccountProtocol.accessMode),
  connection_id: z.string().min(1),
  revision: z.number().int().positive(),
  max_rows: z.number().int().positive().safe(),
  timeout_ms: z.number().int().min(1).max(DatabaseBindingLimits.timeoutMs),
});
export type DatabaseBinding = z.infer<typeof databaseBindingSchema>;
export const databaseBindingsSchema = z
  .array(databaseBindingSchema)
  .max(DatabaseBindingLimits.maximum);
export const dorisBindingSchema = z.object({
  connection_id: z.string(),
  revision: z.number().int().positive(),
  catalog: z.literal("internal"),
  database: z.string(),
  tables: z.array(z.string()),
  max_rows: z.number(),
  timeout_ms: z.number(),
});
/** 名单范围缺省不授权；旧持久正文由历史接口原样保留。 */
export const listResourceScopeSchema = z
  .object({
    mode: z.enum(["selected", "tenant"]),
    list_ids: z
      .array(z.string().min(1).max(36))
      .max(listContractDefaults.max_profile_lists),
  })
  .strict()
  .superRefine((scope, context) => {
    if (new Set(scope.list_ids).size !== scope.list_ids.length)
      context.addIssue({
        code: "custom",
        message: "名单标识不能重复",
        path: ["list_ids"],
      });
    if (scope.mode === "tenant" && scope.list_ids.length)
      context.addIssue({
        code: "custom",
        message: "当前租户范围不同时指定名单",
        path: ["list_ids"],
      });
  });
/** Skill 管理与执行绑定分开；旧配置缺失时由后端解释为空选。 */
export const skillResourceScopeSchema = z
  .object({
    mode: z.enum(["selected", "tenant"]),
    skill_ids: z
      .array(z.string().trim().min(1).max(36))
      .max(agentToolLimits.maxManagedSkills),
  })
  .strict()
  .superRefine((scope, context) => {
    if (new Set(scope.skill_ids).size !== scope.skill_ids.length)
      context.addIssue({
        code: "custom",
        message: "Skill 标识不能重复",
        path: ["skill_ids"],
      });
    if (scope.mode === "tenant" && scope.skill_ids.length)
      context.addIssue({
        code: "custom",
        message: "当前租户范围不同时指定 Skill",
        path: ["skill_ids"],
      });
  });

export type DorisBinding = z.infer<typeof dorisBindingSchema>;
export type ListResourceScope = z.infer<typeof listResourceScopeSchema>;
