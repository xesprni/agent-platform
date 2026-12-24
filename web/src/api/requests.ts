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

export type CreateThreadRequest = RequestBody<"/admin/platform/agent-threads", "post">;
export type CreateSkillRequest = RequestBody<"/admin/platform/skills", "post">;
export type UpdateSkillAssetRequest = RequestBody<
  "/admin/platform/skills/{asset_id}",
  "patch"
>;
export type CreateScheduleRequest = RequestBody<"/admin/platform/schedules", "post">;
export type UpdateScheduleRequest = RequestBody<
  "/admin/platform/schedules/{schedule_id}",
  "patch"
>;
export type SendAgentMessageRequest = RequestBody<
  "/admin/platform/agent-threads/{thread_id}/messages",
  "post"
>;
export type ResumeAgentRequest = RequestBody<
  "/admin/platform/agent-runs/{run_id}/resume",
  "post"
>;
export type CreateConnectionRequest = RequestBody<"/admin/platform/connections", "post">;
export type ReviseConnectionRequest = RequestBody<
  "/admin/platform/connections/{connection_id}/revisions",
  "post"
>;
export type DorisGrantRequest = RequestBody<
  "/admin/platform/connections/{connection_id}/doris-grants",
  "put"
>;
export type CreatePolicyRequest = RequestBody<"/admin/platform/policies", "post">;
export type CreateChangeRequest = RequestBody<
  "/admin/platform/policies/{policy_id}/changes",
  "post"
>;
export type SaveChangeRequest = RequestBody<"/admin/platform/changes/{change_id}", "patch">;
export type RollbackPolicyRequest = RequestBody<
  "/admin/platform/policies/{policy_id}/rollback",
  "post"
>;
export interface ChangeActionBodies {
  check: RequestBody<"/admin/platform/changes/{change_id}/check", "post">;
  simulate: RequestBody<"/admin/platform/changes/{change_id}/simulate", "post">;
  "submit-review": RequestBody<"/admin/platform/changes/{change_id}/submit-review", "post">;
  approve: RequestBody<"/admin/platform/changes/{change_id}/approve", "post">;
  reject: RequestBody<"/admin/platform/changes/{change_id}/reject", "post">;
  publish: RequestBody<"/admin/platform/changes/{change_id}/publish", "post">;
}
/** 可区分元组保持动作和请求体关联，禁止把发布参数错误地用于审核动作。 */
export type ChangeActionArguments = {
  [Action in keyof ChangeActionBodies]: [
    action: Action,
    body: ChangeActionBodies[Action],
  ];
}[keyof ChangeActionBodies];
export type PurgeThreadRequest = RequestBody<
  "/admin/platform/agent-threads/{thread_id}/purge",
  "post"
>;
