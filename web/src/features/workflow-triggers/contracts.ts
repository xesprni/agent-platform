/** 触发器只保存Workflow与接入应用引用；秘密由原应用管理负责。 */
import { z } from "zod";
import type { components } from "../../api/generated/openapi";
export const workflowTriggerSchema = z.object({
  id: z.string(),
  kind: z.enum(["HTTP", "WEBSOCKET"]),
  name: z.string(),
  description: z.string(),
  policy_id: z.string(),
  policy_name: z.string(),
  application_id: z.string(),
  application_name: z.string(),
  enabled: z.boolean(),
  revision: z.number().int(),
  endpoint: z.string(),
  created_at: z.string(),
  updated_at: z.string(),
});
export type WorkflowTrigger = z.infer<typeof workflowTriggerSchema>;
export type TriggerKind = WorkflowTrigger["kind"];
export type CreateTriggerRequest =
  components["schemas"]["CreateWorkflowTrigger"];
export type UpdateTriggerRequest =
  components["schemas"]["UpdateWorkflowTrigger"];
export class TriggerDirectory {
  static readonly names = {
    HTTP: "HTTP API 触发器",
    WEBSOCKET: "WebSocket 触发器",
  };
  static path(kind: TriggerKind) {
    return kind === "HTTP" ? "/http-triggers" : "/websocket-triggers";
  }
}
export const triggerRunSchema = z.object({
  id: z.string(),
  status: z.string(),
  created_at: z.string(),
  policy_version: z.number().nullable(),
});
