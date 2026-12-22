/** 流程状态操作复用发布权限，操作日志仅解析脱敏字段。 */
import { z } from "zod";
import { api } from "../../api/client";
import { changeSchema, listSchema, policySchema } from "../../api/contracts";
import type { components } from "../../api/generated/openapi";
export const workflowManagementApi = {
  domain: (
    id: string,
    body: components["schemas"]["SetWorkflowDomainCommand"],
  ) =>
    api.request(
      `/policies/${encodeURIComponent(id)}/business-domain`,
      policySchema,
      { method: "PATCH", body },
    ),
  state: (id: string, body: components["schemas"]["WorkflowStateCommand"]) =>
    api.request(`/policies/${encodeURIComponent(id)}/state`, policySchema, {
      method: "PATCH",
      body,
    }),
  approved: (id: string, page: number, pageSize: number, signal: AbortSignal) =>
    api.request(
      `/changes?policy_id=${encodeURIComponent(id)}&status=APPROVED&offset=${page * pageSize}&limit=${pageSize}`,
      listSchema(changeSchema),
      { signal },
    ),
  operations: (
    id: string,
    page: number,
    pageSize: number,
    signal: AbortSignal,
  ) =>
    api.request(
      `/policies/${encodeURIComponent(id)}/operations?offset=${page * pageSize}&limit=${pageSize}`,
      listSchema(
        z.object({
          id: z.string(),
          action: z.string(),
          actor: z.string().nullable(),
          outcome: z.string(),
          created_at: z.string(),
        }),
      ),
      { signal },
    ),
};
