/** 确定性报告响应边界；未知证据保持null，不从模型自然语言推断统计。 */
import { z } from "zod";
import type { components } from "../../api/generated/openapi";

const runStatusSchema = z.enum([
  "QUEUED",
  "RUNNING",
  "RETRY_WAIT",
  "SUCCEEDED",
  "FAILED",
  "CANCELLED",
  "TIMED_OUT",
  "WAITING_APPROVAL",
  "RECOVERY_PENDING",
]) satisfies z.ZodType<components["schemas"]["RunStatus"]>;

const rateSchema = z.object({
  numerator: z.number().int().nonnegative(),
  denominator: z.number().int().nonnegative(),
  ratio: z.number().finite().min(0).max(1).nullable(),
});
const versionSchema = z.object({
  policy_version: z.number().int().positive().nullable(),
  candidate_change_id: z.string().nullable(),
  candidate_revision: z.number().int().positive().nullable(),
  bundle_digest: z.string(),
});
const qualityRatesSchema = z.object({
  OK: rateSchema,
  MISSING: rateSchema,
  STALE: rateSchema,
  ERROR: rateSchema,
  SKIPPED: rateSchema,
  UNKNOWN: rateSchema,
});
const sideSchema = z.object({
  statuses: z.partialRecord(runStatusSchema, z.number().int().nonnegative()),
  failure_rate: rateSchema,
  quality: z.object({
    nodes: qualityRatesSchema,
    fields: qualityRatesSchema,
    graph_unknown_runs: z.number().int().nonnegative(),
    field_contract_unknown_nodes: z.number().int().nonnegative(),
    truncated_trace_runs: z.number().int().nonnegative(),
  }),
  timing: z.array(
    z.object({
      status: runStatusSchema,
      samples: z.number().int().nonnegative(),
      available: z.number().int().nonnegative(),
      total_ms: z.number().finite().nonnegative().nullable(),
      mean_ms: z.number().finite().nonnegative().nullable(),
    }),
  ),
});
export const reportEvidenceSchema = z.object({
  source_run_id: z.string(),
  replay_run_id: z.string(),
  baseline: versionSchema,
  replay_version: versionSchema,
  source_status: runStatusSchema,
  replay_status: runStatusSchema,
  source_elapsed_ms: z.number().finite().nonnegative().nullable(),
  replay_elapsed_ms: z.number().finite().nonnegative().nullable(),
  result_changed: z.boolean().nullable(),
  decision_changed: z.boolean().nullable(),
  excluded_reason: z.string().nullable(),
  source_snapshot_keys: z.array(z.string()),
  replay_snapshot_keys: z.array(z.string()),
  snapshot_keys_truncated: z.boolean(),
});
export const statisticsSchema = z.object({
  schema_version: z.literal(1),
  selection: z.object({
    policy_id: z.string(),
    kind: z.enum(["RULE", "SIMULATION"]),
    window: z.object({ start: z.string(), end: z.string() }),
  }),
  selection_method: z.literal("EXPLICIT_RUNS"),
  time_field: z.literal("created_at"),
  interval: z.literal("[start,end)"),
  sample_count: z.number().int().positive(),
  comparison_mode: z.enum(["CANDIDATE", "ORIGINAL_RECHECK"]),
  baselines: z.array(versionSchema),
  candidate: versionSchema.nullable(),
  decision_path: z.array(z.string()).nullable(),
  result_change: rateSchema,
  decision_change: rateSchema.nullable(),
  result_unknown: z.number().int().nonnegative(),
  decision_unknown: z.number().int().nonnegative().nullable(),
  baseline: sideSchema,
  replay: sideSchema,
  evidence: z.array(reportEvidenceSchema),
  labels: z.object({
    status: z.literal("NOT_AVAILABLE"),
    accuracy: z.null(),
    benefit: z.null(),
  }),
  conclusion: z.literal("行为差异与证据不足"),
  timing_note: z.literal("回放复用快照，耗时差异不代表生产提速"),
}) satisfies z.ZodType<components["schemas"]["HistoryReportStatistics"]>;
export const historyReportSchema = z.object({
  id: z.string(),
  report_digest: z.string(),
  created_at: z.string(),
  parent_run_id: z.string().nullable(),
  statistics: statisticsSchema,
}) satisfies z.ZodType<components["schemas"]["HistoryReportDocument"]>;
export const historyReportReferenceSchema = z.object({
  id: z.string(),
  report_digest: z.string(),
  created_at: z.string(),
  policy_id: z.string(),
  sample_count: z.number().int().positive(),
  comparison_mode: z.enum(["CANDIDATE", "ORIGINAL_RECHECK"]),
}) satisfies z.ZodType<components["schemas"]["HistoryReportReference"]>;
export type ReportStatistics = z.infer<typeof statisticsSchema>;
export type ReportRate = z.infer<typeof rateSchema>;
export type ReportVersion = z.infer<typeof versionSchema>;
export type ReportEvidence = z.infer<typeof reportEvidenceSchema>;
export type HistoryReport = z.infer<typeof historyReportSchema>;

/** 文案集中管理，状态未知时不渲染成功标签。 */
export class ReportDisplay {
  static readonly quality = [
    ["OK", "正常"],
    ["MISSING", "缺失"],
    ["STALE", "陈旧"],
    ["ERROR", "错误"],
    ["SKIPPED", "跳过"],
    ["UNKNOWN", "未知"],
  ] as const;
  static readonly evidencePageSize = 10;
  static readonly exclusions: Record<string, string> = {
    RUN_NOT_SUCCEEDED: "至少一侧运行未成功，不能比较结果",
    RESULT_UNAVAILABLE: "缺少可用结果，不能比较",
    DECISION_PATH_MISSING: "缺少决策字段，决策变化未知",
  };
}

export function formatReportRate(rate: ReportRate): string {
  return rate.ratio === null
    ? `不可计算（${rate.numerator}/${rate.denominator}）`
    : `${rate.numerator}/${rate.denominator}（${(rate.ratio * 100).toFixed(1)}%）`;
}
export function formatDuration(value: number | null): string {
  return value === null
    ? "未知"
    : `${value.toLocaleString("zh-CN", { maximumFractionDigits: 2 })} ms`;
}
