/** 运行详情的公开消息关联入口，只有活动章节才挂载请求。 */
import { usePagination } from "../../hooks/usePagination";
import { useCallback } from "react";
import { useLocation } from "react-router-dom";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import { Loading, Pagination } from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { messageSchema } from "./contracts";
import { MessageTable } from "./MessageTable";

export function RunMessages({ runId }: { runId: string }) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const location = useLocation();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/runs/${encodeURIComponent(runId)}/messages?limit=${pageSize}&offset=${page * pageSize}`,
          listSchema(messageSchema),
          { signal },
        ),
      [runId, page, pageSize],
    ),
  );
  return (
    <>
      <Loading
        {...query}
        empty={!query.data?.items.length}
        retry={query.reload}
      />
      {Boolean(query.data?.items.length) && (
        <MessageTable
          items={query.data?.items ?? []}
          source={`${location.pathname}${location.search}`}
        />
      )}
      {query.data && (
        <Pagination
          pageSize={pageSize}
          onPageSizeChange={setPageSize}
          page={page}
          total={query.data.total}
          onChange={setPage}
        />
      )}
    </>
  );
}
