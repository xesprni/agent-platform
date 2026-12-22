/** 管理只读接口统一接受取消信号；过滤条件仅传后端，前端不截断历史。 */
import { api, ApiDefaults } from "../../api/client";
import {
  agentDiffSchema,
  agentRunHistorySchema,
  agentUsageSchema,
  type AgentDiffData,
  type AgentRunHistoryData,
  type AgentUsageData,
} from "./managementContracts";

export interface AgentDiffQuery {
  profileId: string;
  fromRevision: number;
  toRevision: number;
}
export interface AgentHistoryQuery {
  profileId: string;
  page: number;
  pageSize?: number;
  status: string;
  revision: string;
}
export interface AgentUsageQuery {
  runId: string;
  page: number;
  pageSize?: number;
}
export const agentManagementApi = {
  diff(query: AgentDiffQuery, signal: AbortSignal): Promise<AgentDiffData> {
    return api.request(
      `/agents/${encodeURIComponent(query.profileId)}/diff?from_revision=${query.fromRevision}&to_revision=${query.toRevision}`,
      agentDiffSchema.refine(
        (value) =>
          value.profile_id === query.profileId &&
          value.from_revision === query.fromRevision &&
          value.to_revision === query.toRevision,
        "比较响应与所选修订不符",
      ),
      { signal },
    );
  },
  history(
    query: AgentHistoryQuery,
    signal: AbortSignal,
  ): Promise<AgentRunHistoryData> {
    const pageSize = query.pageSize ?? ApiDefaults.pageSize;
    const params = new URLSearchParams({
      offset: String(query.page * pageSize),
      limit: String(pageSize),
    });
    if (query.status) params.set("status", query.status);
    if (query.revision) params.set("profile_revision", query.revision);
    return api.request(
      `/agents/${encodeURIComponent(query.profileId)}/runs?${params}`,
      agentRunHistorySchema,
      { signal },
    );
  },
  usage(query: AgentUsageQuery, signal: AbortSignal): Promise<AgentUsageData> {
    const pageSize = query.pageSize ?? ApiDefaults.pageSize;
    const offset = query.page * pageSize;
    const params = new URLSearchParams({
      offset: String(offset),
      limit: String(pageSize),
    });
    return api.request(
      `/agent-runs/${encodeURIComponent(query.runId)}/usage?${params}`,
      agentUsageSchema.refine(
        (value) =>
          value.run_id === query.runId &&
          value.attempts_offset === offset &&
          value.attempts_limit === pageSize &&
          value.attempts.length <= pageSize,
        "用量响应与当前运行或请求分页不符",
      ),
      { signal },
    );
  },
};
