/** 本人运行产物按需读取，页面不解析模型文字来猜测报告身份。 */
import { useCallback, useState } from "react";
import { z } from "zod";
import { api } from "../../api/client";
import { Button, Loading } from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { ReportArtifacts } from "./ReportArtifacts";
import { historyReportReferenceSchema } from "./types";

const reportPageSchema = z.object({
  items: z.array(historyReportReferenceSchema),
  truncated: z.boolean(),
  limit: z.number().int().positive(),
});
function ReportList({ runId }: { runId: string }) {
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/history/agent-runs/${encodeURIComponent(runId)}/reports`,
          reportPageSchema,
          { signal },
        ),
      [runId],
    ),
  );
  return (
    <>
      <Loading {...query} retry={query.reload} />
      {!query.loading && !query.error && query.data && (
        <ReportArtifacts
          items={query.data.items}
          truncated={query.data.truncated}
        />
      )}
    </>
  );
}
export function AgentRunReports({ runId }: { runId: string }) {
  const [expanded, setExpanded] = useState(false);
  const { can, user } = useAuth();
  if (!can("read") || !can("data.read"))
    return <p>读取分析报告需要运行和数据读取权限。</p>;
  return (
    <>
      <Button aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
        {expanded ? "收起" : "查看"}本次分析报告
      </Button>
      {expanded && (
        <ReportList
          key={`${user?.tenant_id}:${user?.id}:${runId}`}
          runId={runId}
        />
      )}
    </>
  );
}
