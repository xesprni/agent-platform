/** 审核门禁投影仅展示服务端事实；前端不产生通过结论或审核身份。 */
import { z } from "zod";
import type { Change } from "../../api/contracts";
export const checkReportSchema = z.object({
  revision: z.number(),
  content_digest: z.string(),
  base_version: z.number().nullable(),
  requirements_digest: z.string(),
  passed: z.boolean(),
  checks: z.array(
    z
      .object({
        name: z.string(),
        required: z.boolean(),
        status: z.enum(["PASSED", "FAILED", "NOT_RUN", "NOT_APPLICABLE"]),
      })
      .passthrough(),
  ),
  evidence: z.object({
    fixed_sample_runs: z.record(z.string(), z.string()),
    replay_run_ids: z.array(z.string()),
  }),
});
export class ChangeStates {
  static readonly draft = "DRAFT";
  static readonly inReview = "IN_REVIEW";
  static readonly approved = "APPROVED";
  static readonly published = "PUBLISHED";
}
export function currentCheckPassed(change: Change): boolean {
  const report = checkReportSchema.safeParse(change.check_report);
  return (
    report.success &&
    report.data.passed &&
    report.data.revision === change.revision &&
    report.data.content_digest === change.content_digest &&
    report.data.base_version === change.base_version &&
    report.data.checks.some(
      (check) =>
        check.name === "compile" && check.required && check.status === "PASSED",
    ) &&
    report.data.checks.every(
      (check) => !check.required || check.status === "PASSED",
    )
  );
}
