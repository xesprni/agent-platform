import { useListPagination } from "../../hooks/usePagination";
import { useReturnTo } from "../../hooks/useListLocation";
import { useDirectoryPageBounds } from "../resource-management/useDirectoryPageBounds";
/** 消息目录由服务端筛选分页，URL 只保存安全查询条件。 */
import { useCallback } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { RefreshCw } from "lucide-react";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import {
  IconButton,
  Loading,
  Feedback,
  MetadataList,
  PageHeader,
  Pagination,
  Panel,
  WorkspaceFrame,
} from "../../components/ui";

import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import {
  messageSchema,
  messageStatisticsSchema,
  messageTime,
} from "./contracts";
import { MessageFilters } from "./MessageFilters";
import { MessageTable } from "./MessageTable";
import { messageTimeQueryError } from "./messageFilterTime";
import "./messages.css";

export function MessagesPage() {
  const auth = useAuth();
  if (!auth.can("read")) return <p role="status">当前身份无消息读取权限。</p>;
  return <MessageDirectory key={`${auth.user?.tenant_id}:${auth.user?.id}`} />;
}
function MessageDirectory() {
  const [search, setSearch] = useSearchParams();
  const { page, setPage, pageSize, setPageSize, pageSizeOptions } =
    useListPagination();
  const location = useLocation();
  const backTo = useReturnTo("/kafka-triggers");
  const params = new URLSearchParams({
    limit: String(pageSize),
    offset: String(page * pageSize),
  });
  for (const key of [
    "policy_id",
    "unclassified",
    "status",
    "source_id",
    "trigger_id",
    "topic",
    "route_id",
    "created_from",
    "created_to",
  ]) {
    const value = search.get(key);
    if (value) params.set(key, value);
  }
  if (params.get("unclassified") === "true") params.delete("policy_id");
  const timeError = messageTimeQueryError(search);
  const path = `/kafka/messages?${params}`;
  const statisticsParams = new URLSearchParams(params);
  statisticsParams.delete("limit");
  statisticsParams.delete("offset");
  const statisticsPath = `/kafka/messages/statistics?${statisticsParams}`;
  const statistics = useRequest(
    useCallback(
      (signal: AbortSignal) => {
        if (timeError) throw new Error(timeError);
        return api.request(statisticsPath, messageStatisticsSchema, { signal });
      },
      [statisticsPath, timeError],
    ),
  );
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) => {
        if (timeError) throw new Error(timeError);
        return api.request(path, listSchema(messageSchema), { signal });
      },
      [path, timeError],
    ),
    { keepPreviousData: true, previousDataKey: statisticsPath },
  );

  useDirectoryPageBounds({
    page,
    pageSize,
    total: query.data?.total,
    loading: query.loading,
    error: query.error,
    setPage,
  });
  return (
    <WorkspaceFrame
      label="Kafka 消息日志工作区"
      header={
        <PageHeader
          title="Kafka 消息日志"
          description="逐条查看来源消息、策略处理和关联运行证据。"
          actions={
            <>
              <Link className="ui-button" to={backTo}>
                返回触发器
              </Link>
              <IconButton
                label="刷新消息"
                onClick={() => {
                  query.reload();
                  statistics.reload();
                }}
              >
                <RefreshCw size={16} />
              </IconButton>
            </>
          }
        />
      }
      toolbar={
        <MessageFilters
          key={JSON.stringify([
            search.get("source_id"),
            search.get("topic"),
            search.get("created_from"),
            search.get("created_to"),
          ])}
          search={search}
          onChange={setSearch}
        />
      }
      footer={
        query.data &&
        !timeError && (
          <Pagination
            page={page}
            pageSize={pageSize}
            pageSizeOptions={pageSizeOptions}
            onPageSizeChange={setPageSize}
            total={query.data.total}
            onChange={setPage}
          />
        )
      }
    >
      <Panel className="directory-panel">
        {statistics.data && !timeError && (
          <div className="message-statistics" aria-label="消息统计">
            <MetadataList
              items={[
                {
                  label: "待提交消息",
                  value: statistics.data.pending_messages,
                },
                {
                  label: "已拒绝消息",
                  value: statistics.data.rejected_messages,
                },
                {
                  label: "已保存体积",
                  value: `${statistics.data.stored_bytes.toLocaleString()} 字节`,
                },
                {
                  label: "原文不可用",
                  value: statistics.data.unavailable_payloads,
                },
                {
                  label: "最早积压时间",
                  value: messageTime(statistics.data.oldest_pending_at),
                },
              ]}
            />
            {statistics.data.total_routes > 0 && (
              <p className="message-cell-secondary">
                策略处理 {statistics.data.total_routes} 项，待提交{" "}
                {statistics.data.pending_routes} 项，拒绝{" "}
                {statistics.data.rejected_routes}{" "}
                项。消息和保存体积按原文去重，待提交与拒绝消息可能来自不同策略。
              </p>
            )}
          </div>
        )}
        {statistics.error && !timeError && (
          <Feedback error={statistics.error} retry={statistics.reload} />
        )}
        {!timeError && (
          <Loading
            {...query}
            empty={!query.data?.items.length}
            retry={query.reload}
          />
        )}
        {timeError && <p role="status">请修正或清除时间范围后查询消息。</p>}
        {!timeError && Boolean(query.data?.items.length) && (
          <MessageTable
            items={query.data?.items ?? []}
            source={`${location.pathname}${location.search}`}
          />
        )}
      </Panel>
    </WorkspaceFrame>
  );
}
