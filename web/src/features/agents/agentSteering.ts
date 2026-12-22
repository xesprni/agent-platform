/** 运行中纠正的公开协议；正文是用户输入，不能提供可信策略或身份。 */
import { z } from "zod";
import { listSchema } from "../../api/contracts";
import type { components } from "../../api/generated/openapi";
import type { RequestBody } from "../../api/requests";

export type AgentSteeringInput = RequestBody<
  "/admin/riskcenter/agent-runs/{run_id}/steering",
  "post"
>;
export const agentSteeringSchema = z.object({
  id: z.string().min(1),
  run_id: z.string().min(1),
  content: z.string(),
  status: z.enum(["queued", "applied", "not_applied"]),
  created_at: z.string(),
}) satisfies z.ZodType<components["schemas"]["SteeringMessageView"]>;
export const agentSteeringListSchema = listSchema(agentSteeringSchema);
export type AgentSteering = components["schemas"]["SteeringMessageView"];

export class AgentSteeringLabels {
  static readonly status: Readonly<Record<AgentSteering["status"], string>> = {
    queued: "待加入上下文",
    applied: "已加入上下文",
    not_applied: "本轮未确认加入",
  };
  static readonly acceptedEvents = new Set([
    "message.steering.queued",
    "message.steering.applied",
    "run.status",
  ]);
}
