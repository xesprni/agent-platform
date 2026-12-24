import { DebugOnly } from "../../components/DebugMode";
import { usePagination } from "../../hooks/usePagination";
import { RefreshCw } from "lucide-react";
/** 人工审核事实独立于当前状态；旧批准可追溯，但不能作为当前版本的发布授权。 */
import { useCallback } from "react";
import { z } from "zod";
import { api } from "../../api/client";
import type { components } from "../../api/generated/openapi";
import {
  IconButton,
  EmptyState,
  JsonDetails,
  Loading,
  Pagination,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import "./change-history.css";

const reviewSchema = z.object({
  id: z.string(),
  revision: z.number(),
  content_digest: z.string(),
  base_version: z.number().nullable(),
  report_digest: z.string().nullable(),
  decision: z.string(),
  reason: z.string().nullable(),
  reviewer_id: z.string(),
  reviewed_at: z.string(),
  matches_current_content: z.boolean(),
});
const historySchema: z.ZodType<components["schemas"]["ReviewHistoryResponse"]> =
  z.object({
    change_id: z.string(),
    policy_id: z.string(),
    current_revision: z.number(),
    current_status: z.string(),
    origin: z.string(),
    items: z.array(reviewSchema),
    total: z.number(),
  });

interface ChangeHistoryProps {
  changeId: string;
  currentRevision: number;
}

export function ChangeHistory({
  changeId,
  currentRevision,
}: ChangeHistoryProps) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/changes/${encodeURIComponent(changeId)}/history?offset=${page * pageSize}&limit=${pageSize}`,
          historySchema,
          { signal },
        ),
      [changeId, page, pageSize],
    ),
  );
  return (
    <section className="change-history" aria-label="人工审核记录">
      <div className="toolbar">
        <h3>人工审核记录</h3>
        <IconButton
          label="刷新记录"
          disabled={query.loading}
          onClick={query.reload}
        >
          <RefreshCw size={16} aria-hidden="true" />
        </IconButton>
      </div>
      <p className="muted">
        每次决定绑定当时的修订、内容与检查报告。历史批准保留供追溯，发布时仍会核验当前门禁。
      </p>
      <Loading {...query} retry={query.reload} />
      {query.data && !query.error && !query.loading && (
        <>
          {query.data.current_revision !== currentRevision && (
            <p role="status">
              服务端候选已更新至 r{query.data.current_revision}
              ，请刷新候选后继续操作。
            </p>
          )}
          {!query.data.items.length ? (
            <EmptyState
              title="暂无人工审核记录"
              description="提交审核后，人工批准或拒绝会保存在这里。"
            />
          ) : (
            <ol className="review-timeline">
              {query.data.items.map((item) => (
                <li key={item.id}>
                  <div className="review-timeline-heading">
                    <strong>
                      {item.decision === "APPROVE"
                        ? "人工批准"
                        : item.decision === "REJECT"
                          ? "人工拒绝"
                          : `审核决定：${item.decision}`}
                      {" · "}r{item.revision}
                    </strong>
                    <time dateTime={item.reviewed_at}>
                      {new Date(item.reviewed_at).toLocaleString("zh-CN", {
                        hour12: false,
                        timeZoneName: "short",
                      })}
                    </time>
                  </div>
                  <p>
                    {item.matches_current_content
                      ? "匹配当前已保存内容"
                      : "历史记录，与当前内容绑定不匹配"}
                  </p>
                  <dl>
                    <DebugOnly>
                      {" "}
                      <div>
                        <dt>审核人</dt>
                        <dd>{item.reviewer_id}</dd>
                      </div>
                    </DebugOnly>
                    <div>
                      <dt>基线版本</dt>
                      <dd>{item.base_version ?? "首次发布"}</dd>
                    </div>
                    <DebugOnly>
                      <div>
                        <dt>内容摘要</dt>
                        <dd>
                          <code>{item.content_digest}</code>
                        </dd>
                      </div>
                      <div>
                        <dt>报告摘要</dt>
                        <dd>
                          <code>
                            {item.report_digest ??
                              "旧记录未保存，不作为有效绑定"}
                          </code>
                        </dd>
                      </div>
                    </DebugOnly>
                  </dl>
                  {item.reason && (
                    <p className="review-reason">审核原因：{item.reason}</p>
                  )}
                  <JsonDetails
                    title={`修订 ${item.revision} 审核原始记录`}
                    value={item}
                  />
                </li>
              ))}
            </ol>
          )}
          <Pagination
            pageSize={pageSize}
            onPageSizeChange={setPageSize}
            page={page}
            total={query.data.total}
            onChange={setPage}
          />
        </>
      )}
    </section>
  );
}
