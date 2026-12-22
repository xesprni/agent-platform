/** 请求 DTO 从端点定义派生，路由/方法/字段漂移由类型检查暴露；响应继续经过 Zod。 */
import type { paths } from "./generated/openapi";

export type RequestBody<
  Path extends keyof paths,
  Method extends keyof paths[Path],
> = paths[Path][Method] extends {
  requestBody: { content: { "application/json": infer Body } };
}
  ? Body
  : never;

export type CreateThreadRequest = RequestBody<"/admin/riskcenter/agent-threads", "post">;
export type CreateSkillRequest = RequestBody<"/admin/riskcenter/skills", "post">;
export type UpdateSkillAssetRequest = RequestBody<
  "/admin/riskcenter/skills/{asset_id}",
  "patch"
>;
export type CreateScheduleRequest = RequestBody<"/admin/riskcenter/schedules", "post">;
export type UpdateScheduleRequest = RequestBody<
  "/admin/riskcenter/schedules/{schedule_id}",
  "patch"
>;
export type SendAgentMessageRequest = RequestBody<
  "/admin/riskcenter/agent-threads/{thread_id}/messages",
  "post"
>;
export type ResumeAgentRequest = RequestBody<
  "/admin/riskcenter/agent-runs/{run_id}/resume",
  "post"
>;
export type CreateConnectionRequest = RequestBody<"/admin/riskcenter/connections", "post">;
export type ReviseConnectionRequest = RequestBody<
  "/admin/riskcenter/connections/{connection_id}/revisions",
  "post"
>;
export type DorisGrantRequest = RequestBody<
  "/admin/riskcenter/connections/{connection_id}/doris-grants",
  "put"
>;
export type CreatePolicyRequest = RequestBody<"/admin/riskcenter/policies", "post">;
export type CreateChangeRequest = RequestBody<
  "/admin/riskcenter/policies/{policy_id}/changes",
  "post"
>;
export type SaveChangeRequest = RequestBody<"/admin/riskcenter/changes/{change_id}", "patch">;
export type RollbackPolicyRequest = RequestBody<
  "/admin/riskcenter/policies/{policy_id}/rollback",
  "post"
>;
export interface ChangeActionBodies {
  check: RequestBody<"/admin/riskcenter/changes/{change_id}/check", "post">;
  simulate: RequestBody<"/admin/riskcenter/changes/{change_id}/simulate", "post">;
  "submit-review": RequestBody<"/admin/riskcenter/changes/{change_id}/submit-review", "post">;
  approve: RequestBody<"/admin/riskcenter/changes/{change_id}/approve", "post">;
  reject: RequestBody<"/admin/riskcenter/changes/{change_id}/reject", "post">;
  publish: RequestBody<"/admin/riskcenter/changes/{change_id}/publish", "post">;
}
/** 可区分元组保持动作和请求体关联，禁止把发布参数错误地用于审核动作。 */
export type ChangeActionArguments = {
  [Action in keyof ChangeActionBodies]: [
    action: Action,
    body: ChangeActionBodies[Action],
  ];
}[keyof ChangeActionBodies];
export type PurgeThreadRequest = RequestBody<
  "/admin/riskcenter/agent-threads/{thread_id}/purge",
  "post"
>;
