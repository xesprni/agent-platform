import { Reference, DebugOnly } from "../../components/DebugMode";
import { RefreshCw } from "lucide-react";
/** 计划报告使用专用受限投影；不绕过会话所有权读取通用 run 或 checkpoint。 */
import { useCallback } from "react";
import { Link } from "react-router-dom";
import { z } from "zod";
import { api } from "../../api/client";
import { jsonObject } from "../../api/contracts";
import type { components } from "../../api/generated/openapi";
import {
  JsonDetails,
  Loading,
  Panel,
  Status,
  IconButton,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { ReportArtifacts } from "../history/ReportArtifacts";
import { historyReportReferenceSchema } from "../history/types";
const reportSchema = z.object({
  schedule_id: z.string(),
  trigger_id: z.string(),
  schedule_revision: z.number(),
  run_id: z.string(),
  status: z.string(),
  result: jsonObject.nullable(),
  error_code: z.string().nullable(),
  drafts: z.array(
    z.object({
      id: z.string(),
      policy_id: z.string(),
      revision: z.number(),
      status: z.string(),
    }),
  ),
  drafts_truncated: z.boolean(),
  artifacts: z.array(historyReportReferenceSchema).default([]),
  artifacts_truncated: z.boolean().default(false),
}) satisfies z.ZodType<components["schemas"]["ScheduleAnalysisReport"]>;
interface ReportProps {
  scheduleId: string;
  triggerId: string;
}
function ScheduleReportRequest({ scheduleId, triggerId }: ReportProps) {
  const { can } = useAuth();
  const allowed = can("read") && can("edit") && can("data.read");
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        allowed
          ? api.request(
              `/schedules/${encodeURIComponent(scheduleId)}/triggers/${encodeURIComponent(triggerId)}/report`,
              reportSchema.refine(
                (value) =>
                  value.schedule_id === scheduleId &&
                  value.trigger_id === triggerId,
                "报告来源与当前计划触发不匹配",
              ),
              { signal },
            )
          : Promise.resolve(null),
      [allowed, scheduleId, triggerId],
    ),
  );
  return (
    <Panel title="计划分析报告">
      <p>
        来源计划：
        <Reference value={scheduleId} /> · 触发：
        <Reference value={triggerId} />
      </p>
      {!allowed ? (
        <p>读取分析报告需要 read、edit 和 data.read 权限。</p>
      ) : (
        <>
          <IconButton label="刷新报告" onClick={query.reload}>
            <RefreshCw size={16} aria-hidden="true" />
          </IconButton>
          <Loading {...query} retry={query.reload} />
          {!query.loading && !query.error && query.data && (
            <>
              <p>
                固定计划修订 r{query.data.schedule_revision} · 运行{" "}
                <Reference value={query.data.run_id} /> ·{" "}
                <Status value={query.data.status} />
              </p>
              {query.data.error_code && (
                <p role="alert">
                  任务运行失败，请检查任务设置。
                  <DebugOnly>运行错误码：{query.data.error_code}</DebugOnly>
                </p>
              )}
              <ReportArtifacts
                key={`${scheduleId}:${triggerId}`}
                items={query.data.artifacts}
                truncated={query.data.artifacts_truncated}
                schedule={{ scheduleId, triggerId }}
              />
              {query.data.result === null ? (
                <p className="empty">
                  服务端尚无模型最终输出，仍可查看本次已生成的报告和草稿。
                </p>
              ) : (
                <JsonDetails
                  business
                  title="查看模型最终输出（非确定性统计）"
                  value={query.data.result}
                />
              )}
              <h3>本次生成的草稿</h3>
              <p className="muted">
                草稿须进入普通策略审核与发布流程；分析报告不代表审核批准。
              </p>
              {query.data.drafts.length ? (
                <ul>
                  {query.data.drafts.map((draft) => (
                    <li key={draft.id}>
                      <Link
                        to={`/policies/${encodeURIComponent(draft.policy_id)}?change=${encodeURIComponent(draft.id)}`}
                      >
                        查看草稿 <Reference value={draft.id} />
                      </Link>{" "}
                      · r{draft.revision} · <Status value={draft.status} />
                    </li>
                  ))}
                </ul>
              ) : (
                <p>暂无关联草稿。</p>
              )}
              {query.data.drafts_truncated && (
                <p>关联草稿超过单次展示上限，请在Workflow继续查询。</p>
              )}
            </>
          )}
        </>
      )}
    </Panel>
  );
}

/** 切换身份、计划或触发时卸载旧查询，旧摘要不能借新上下文构造产物请求。 */
export function ScheduleAnalysisReport(props: ReportProps) {
  const { user } = useAuth();
  return (
    <ScheduleReportRequest
      key={`${user?.tenant_id}:${user?.id}:${props.scheduleId}:${props.triggerId}`}
      {...props}
    />
  );
}
