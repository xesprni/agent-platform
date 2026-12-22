/** 管理台与运行证据共用的灰度单位、分桶证据和百分比换算。 */
import { z } from "zod";
import type { components } from "./generated/openapi";
import { rolloutBucketCount } from "./generated/policyTraffic";

export const rolloutDecisionSchema = z.object({
  stable_version: z.number().int(),
  candidate_version: z.number().int(),
  revision_id: z.string(),
  basis_points: z.number().int().positive().lt(rolloutBucketCount),
  bucket: z.number().int().nonnegative().lt(rolloutBucketCount),
}) satisfies z.ZodType<components["schemas"]["RolloutDecision"]>;

export class RolloutShares {
  static readonly perPercent = 100;
  static readonly total = rolloutBucketCount;

  static percent(basisPoints: number): number {
    return basisPoints / this.perPercent;
  }

  /** 按十进制解析，避免浮点乘法把合法比例截低一个基点。 */
  static parse(percent: string): number | null {
    if (!/^\d{1,2}(?:\.\d{1,2})?$/.test(percent)) return null;
    const [whole, fraction = ""] = percent.split(".");
    const value =
      Number(whole) * this.perPercent + Number(fraction.padEnd(2, "0"));
    return value > 0 && value < this.total ? value : null;
  }
}
