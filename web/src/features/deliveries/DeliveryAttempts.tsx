import { DiagnosticText } from "../../components/DebugMode";
/** 投递逐次回执按访问加载；与详情装配分离，分页不拉取全量历史。 */
import { usePagination } from "../../hooks/usePagination";
import { useCallback } from "react";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import { DataTable, Loading, Pagination } from "../../components/ui";
import { formatUtcDateTime } from "../../components/date-time/localDateTime";
import { useRequest } from "../../hooks/useRequest";
import { deliveryAttemptSchema } from "./contracts";
import { DeliveryReceipt } from "./DeliveryReceipt";
import { DeliveryStatus } from "./DeliveryStatus";

export function DeliveryAttempts({ id }: { id: string }) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/deliveries/${encodeURIComponent(id)}/attempts?limit=${pageSize}&offset=${page * pageSize}`,
          listSchema(deliveryAttemptSchema),
          { signal },
        ),
      [id, page, pageSize],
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
        <DataTable label="投递尝试记录" className="delivery-attempts-table">
          <colgroup>
            <col />
            <col />
            <col />
            <col />
          </colgroup>
          <thead>
            <tr>
              <th>尝试</th>
              <th>状态</th>
              <th>开始 / 结束</th>
              <th>回执</th>
            </tr>
          </thead>
          <tbody>
            {query.data?.items.map((item) => (
              <tr key={item.id}>
                <td>{item.attempt}</td>
                <td>
                  <DeliveryStatus value={item.status} />
                  <small className="delivery-secondary">
                    {item.error_code && (
                      <DiagnosticText value={item.error_code} />
                    )}
                  </small>
                </td>
                <td className="delivery-time-cell">
                  {formatUtcDateTime(item.started_at)}
                  <small className="delivery-secondary">
                    {item.ended_at
                      ? formatUtcDateTime(item.ended_at)
                      : "未结束"}
                  </small>
                </td>
                <td>
                  <DeliveryReceipt
                    attempt={item.attempt}
                    receipt={item.receipt}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </DataTable>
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
