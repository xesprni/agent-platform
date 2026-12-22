/** 普通与计划报告共用正文视图，授权路径由可信页面上下文决定。 */
import { useCallback } from "react";
import { api } from "../../api/client";
import { Loading } from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { AnalysisReportView } from "./AnalysisReportView";
import { historyReportSchema } from "./types";

export interface ReportSource {
  reportId: string;
  schedule?: { scheduleId: string; triggerId: string };
}
function ReportRequest({ reportId, schedule }: ReportSource) {
  const { can } = useAuth();
  const allowed = can("read") && can("data.read") && (!schedule || can("edit"));
  const path = schedule
    ? `/schedules/${encodeURIComponent(schedule.scheduleId)}/triggers/${encodeURIComponent(schedule.triggerId)}/reports/${encodeURIComponent(reportId)}`
    : `/history/reports/${encodeURIComponent(reportId)}`;
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        allowed
          ? api.request(
              path,
              historyReportSchema.refine(
                (value) => value.id === reportId,
                "报告身份与请求不匹配",
              ),
              { signal },
            )
          : Promise.resolve(null),
      [allowed, path, reportId],
    ),
  );
  if (!allowed)
    return <p role="status">当前身份没有读取此确定性报告所需的权限。</p>;
  return (
    <>
      <Loading {...query} retry={query.reload} />
      {!query.loading && !query.error && query.data && (
        <AnalysisReportView document={query.data} />
      )}
    </>
  );
}
/** 身份或来源切换时卸载旧请求和分页状态，迟到结果不能跨身份显示。 */
export function HistoryReportLoader(props: ReportSource) {
  const { user } = useAuth();
  return (
    <ReportRequest
      key={`${user?.tenant_id}:${user?.id}:${props.schedule?.scheduleId ?? "personal"}:${props.schedule?.triggerId ?? ""}:${props.reportId}`}
      {...props}
    />
  );
}
