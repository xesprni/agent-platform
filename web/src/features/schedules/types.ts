/** 计划管理响应契约，表单与列表共同使用。 */
import { z } from "zod";
import { jsonObject, operationSchema } from "../../api/contracts";
import { ScheduleDefaults, ScanDefaults } from "./constants";
import { businessIdSchema } from "../../api/businessIdentity";
export const scheduleTargetSchema = z.enum([
  "RULE_EVALUATION",
  "DATA_SCAN",
  "AGENT_ANALYSIS",
  "REPLAY",
]);
export const scheduleTargetLabels = {
  RULE_EVALUATION: "Workflow 执行",
  DATA_SCAN: "数据扫描",
  AGENT_ANALYSIS: "Agent 历史分析",
  REPLAY: "历史回放",
};
/** 自由 JSON 编辑通过此边界进入生成的请求 DTO；服务器仍负责授权及资源有效性。 */
export const scheduleParametersSchema = z
  .object({
    business_id: businessIdSchema.nullable().optional(),
    policy_id: z.string().nullable().optional(),
    policy_version: z.number().int().positive().nullable().optional(),
    profile_id: z.string().nullable().optional(),
    profile_revision: z.number().int().positive().nullable().optional(),
    source_run_id: z.string().nullable().optional(),
    candidate_change_id: z.string().nullable().optional(),
    content: z.string().max(ScheduleDefaults.maxContentLength).optional(),
    payload: jsonObject.optional(),
    window_seconds: z
      .number()
      .int()
      .min(1)
      .max(ScheduleDefaults.maxWindowSeconds)
      .optional(),
    scan: z
      .object({
        connection_id: z.string(),
        connection_revision: z.number().int().positive(),
        operation: operationSchema,
        initial_cursor: z.object({
          event_time: z.string().datetime({ offset: true }),
          event_id: z.string().max(ScanDefaults.eventIdLength).optional(),
        }),
        batch_size: z
          .number()
          .int()
          .min(1)
          .max(ScanDefaults.batchSizeLimit)
          .optional(),
        max_batches: z
          .number()
          .int()
          .min(1)
          .max(ScanDefaults.batchesLimit)
          .optional(),
        source_consistency: z.enum(["append_only", "watermark"]).optional(),
      })
      .nullable()
      .optional(),
  })
  .strict();
export const scheduleSchema = z
  .object({
    id: z.string(),
    name: z.string(),
    revision: z.number(),
    enabled: z.boolean(),
    target_kind: scheduleTargetSchema,
    policy_name: z.string().nullable().optional(),
    schedule_type: z.enum(["interval", "cron"]),
    interval_seconds: z.number().nullable().optional(),
    cron_expression: z.string().nullable().optional(),
    timezone: z.string(),
    parameters: jsonObject,
    timeout_seconds: z.number(),
    max_attempts: z.number(),
    version_mode: z.enum(["active", "fixed"]),
    next_run_at: z.string().nullable().optional(),
  })
  .passthrough();
export type Schedule = z.infer<typeof scheduleSchema>;
