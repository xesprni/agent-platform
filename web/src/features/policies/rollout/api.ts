/** 灰度命令使用生成的协议类型，读取时校验回执和服务端统计。 */
import { z } from "zod";
import { api } from "../../../api/client";
import type { components } from "../../../api/generated/openapi";
import { rolloutActions } from "../../../api/generated/policyTraffic";

const counts = z.object({
  accepted: z.number().int().nonnegative(),
  failed: z.number().int().nonnegative(),
  timed_out: z.number().int().nonnegative(),
});
const overview = z.object({
  revision_id: z.string(),
  action: z.enum(rolloutActions),
  stable_version: z.number(),
  candidate_version: z.number(),
  basis_points: z.number().int(),
  stable: counts,
  candidate: counts,
}) satisfies z.ZodType<components["schemas"]["RolloutOverview"]>;
const receipt = z.object({ id: z.string(), version: z.number() });
export type RolloutOverview = z.infer<typeof overview>;
export type RolloutAction = components["schemas"]["RolloutAction"];

export const rolloutApi = {
  read: (id: string, signal: AbortSignal) =>
    api.request(
      `/policies/${encodeURIComponent(id)}/rollout`,
      overview.nullable(),
      { signal },
    ),
  start: (
    changeId: string,
    body: components["schemas"]["StartRolloutCommand"],
  ) =>
    api.request(`/changes/${encodeURIComponent(changeId)}/rollout`, receipt, {
      method: "POST",
      body,
    }),
  update: (
    policyId: string,
    body: components["schemas"]["UpdateRolloutCommand"],
  ) =>
    api.request(`/policies/${encodeURIComponent(policyId)}/rollout`, receipt, {
      method: "POST",
      body,
    }),
};
