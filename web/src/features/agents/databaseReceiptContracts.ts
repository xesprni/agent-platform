/** 私人执行回执投影；读取不会回源，不包含 SQL、参数、凭据或重放令牌。 */
import { z } from "zod";
import type { components } from "../../api/generated/openapi";
import { jsonObject, listSchema } from "../../api/contracts";

export const databaseReceiptSummarySchema = z.object({
  execution_id: z.string(),
  run_id: z.string(),
  connection_id: z.string(),
  connection_revision: z.number().int().positive(),
  status: z.enum(["PENDING", "COMPLETED", "REJECTED", "OUTCOME_UNKNOWN"]),
  completion_state: z.enum(["completed", "accepted", "unknown"]),
  error_code: z.string().nullable(),
  source_error_code: z.number().int().nullable(),
  created_at: z.string(),
  observed_at: z.string().nullable(),
}) satisfies z.ZodType<
  Omit<components["schemas"]["DatabaseExecutionReceiptView"], "result">
>;
export const databaseExecutionResultSchema = z.object({
  execution_id: z.string(),
  result_kind: z.enum(["rows", "command"]),
  completion_state: z.enum(["completed", "accepted", "unknown"]),
  columns: z.array(z.object({ name: z.string(), type: z.string() })).optional(),
  rows: z.array(jsonObject).optional(),
  returned_rows: z.number().int().nonnegative().optional(),
  truncated: z.boolean().optional(),
  affected_rows: z.number().int().nullable().optional(),
  rowcount_semantics: z
    .enum(["matched", "driver_reported", "unknown"])
    .optional(),
  source_query_id: z.string().nullable().optional(),
  source_job_id: z.string().nullable().optional(),
  connection_revision: z.number().int().positive(),
  credential_generation: z.string().nullable().optional(),
  elapsed_ms: z.number().nonnegative().optional(),
  captured_at: z.string(),
  evidence_ref: z.string(),
  error_code: z.string().nullable().optional(),
  source_error_code: z.number().int().nullable().optional(),
}) satisfies z.ZodType<components["schemas"]["SqlExecutionResult"]>;
export const databaseReceiptSchema = databaseReceiptSummarySchema
  .extend({ result: databaseExecutionResultSchema.nullable() })
  .refine(
    (value) =>
      !value.result ||
      (value.result.execution_id === value.execution_id &&
        value.result.connection_revision === value.connection_revision),
    "回执正文与执行身份不一致",
  );
export const databaseReceiptPageSchema = listSchema(
  databaseReceiptSummarySchema,
);
export type DatabaseExecutionResult = z.infer<
  typeof databaseExecutionResultSchema
>;
export type DatabaseReceipt = z.infer<typeof databaseReceiptSchema>;
export const databaseReceiptLabels: Record<DatabaseReceipt["status"], string> =
  {
    PENDING: "待确认",
    COMPLETED: "已记录结果",
    REJECTED: "明确拒绝",
    OUTCOME_UNKNOWN: "结果未知",
  };
export const databaseCompletionLabels: Record<
  DatabaseReceipt["completion_state"],
  string
> = {
  completed: "已完成",
  accepted: "已受理，尚未确认完成",
  unknown: "完成状态未知",
};
