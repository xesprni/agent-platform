/** Agent 管理响应边界；保留缺失、裁剪与未知用量，不从配置猜历史事实。 */
import { z } from "zod";
import type { components } from "../../api/generated/openapi";
import { jsonObject } from "../../api/contracts";

type JsonValue =
  | string
  | number
  | boolean
  | null
  | JsonValue[]
  | { [key: string]: JsonValue };
const jsonValue: z.ZodType<JsonValue> = z.lazy(() =>
  z.union([
    z.string(),
    z.number(),
    z.boolean(),
    z.null(),
    z.array(jsonValue),
    z.record(z.string(), jsonValue),
  ]),
);

export class AgentManagementLimits {
  static readonly nameLength = 120;
  static readonly reasonMin = 5;
  static readonly reasonMax = 2000;
}
export const agentRevisionSchema = z.object({
  revision: z.number().int().positive(),
  digest: z.string(),
  published: z.boolean(),
});
export type AgentRevision = z.infer<typeof agentRevisionSchema>;
const diffValueSchema = z.object({
  exists: z.boolean(),
  value: jsonValue,
  truncated: z.boolean(),
  digest: z.string().nullable(),
});
export const agentDiffSchema = z.object({
  profile_id: z.string(),
  from_revision: z.number(),
  to_revision: z.number(),
  from_digest: z.string(),
  to_digest: z.string(),
  changes: z.array(
    z.object({
      path: z.string(),
      operation: z.enum(["add", "remove", "replace"]),
      before: diffValueSchema,
      after: diffValueSchema,
    }),
  ),
  truncated: z.boolean(),
  scope: z.literal("config_and_dependency_bindings"),
  notice: z.string(),
});
export const usageSummarySchema = z.object({
  model_reservations: z.number().int().nonnegative(),
  tool_reservations: z.number().int().nonnegative(),
  budget_tokens: z.number().nonnegative(),
  active_seconds_recorded: z.number().nonnegative(),
  wall_seconds: z.number().nonnegative(),
  wall_complete: z.boolean(),
  human_wait_seconds: z.number().nonnegative().nullable().default(null),
  human_wait_status: z.enum(["unknown", "recorded"]).default("unknown"),
  instrumentation: z.enum(["physical_requests", "not_instrumented"]),
  coverage: z.enum(["unknown", "partial", "complete"]),
  recorded_attempts: z.number().int().nonnegative(),
  reported_attempts: z.number().int().nonnegative(),
  unknown_usage_attempts: z.number().int().nonnegative(),
  reported_input_tokens: z.number().int().nonnegative().nullable(),
  reported_output_tokens: z.number().int().nonnegative().nullable(),
  reported_total_tokens: z.number().int().nonnegative().nullable(),
}) satisfies z.ZodType<components["schemas"]["AgentUsageSummary"]>;
export const agentUsageSchema = usageSummarySchema.extend({
  run_id: z.string(),
  fixed_limits: jsonObject,
  notice: z.string(),
  attempts_total: z.number().int().nonnegative(),
  attempts_offset: z.number().int().nonnegative(),
  attempts_limit: z.number().int().positive(),
  attempts: z.array(
    z.object({
      call_index: z.number().int().positive(),
      reserved_tokens: z.number().nonnegative(),
      reported_input_tokens: z.number().nonnegative().nullable(),
      reported_output_tokens: z.number().nonnegative().nullable(),
      reported_total_tokens: z.number().nonnegative().nullable(),
      settled: z.boolean(),
      outcome: z.enum([
        "RESERVED",
        "SUCCEEDED",
        "FAILED",
        "CANCELLED",
        "TIMED_OUT",
        "UNKNOWN",
      ]),
      started_at: z.string(),
      finished_at: z.string().nullable(),
    }),
  ),
  human_wait_intervals: z
    .array(
      z.object({
        attempt: z.number().int().positive(),
        started_at: z.string(),
        finished_at: z.string(),
        seconds: z.number().nonnegative(),
        source: z.literal("pause_resume_audit"),
      }),
    )
    .default([]),
}) satisfies z.ZodType<components["schemas"]["AgentUsageView"]>;
export const agentRunHistorySchema = z.object({
  items: z.array(
    z.object({
      run_id: z.string(),
      thread_id: z.string(),
      profile_revision: z.number().int().positive(),
      status: z.string(),
      created_at: z.string(),
      completed_at: z.string().nullable(),
      writer_stopped: z.boolean(),
      usage: usageSummarySchema,
    }),
  ),
  total: z.number().int().nonnegative(),
}) satisfies z.ZodType<components["schemas"]["AgentRunHistoryPage"]>;
export type AgentUsageData = z.infer<typeof agentUsageSchema>;
export type AgentDiffData = z.infer<typeof agentDiffSchema>;
export type AgentRunHistoryData = z.infer<typeof agentRunHistorySchema>;
