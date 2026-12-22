/** 触发器历史按需分页读取，公开修订正文不根据当前配置重算。 */
import { useCallback } from "react";
import {
  DataTable,
  JsonDetails,
  Loading,
  Pagination,
} from "../../components/ui";
import { formatUtcDateTime } from "../../components/date-time/localDateTime";
import { usePagination } from "../../hooks/usePagination";
import { useRequest } from "../../hooks/useRequest";
import { triggerApi } from "./api";

export function TriggerHistory({ triggerId }: { triggerId: string }) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        triggerApi.revisions(
          triggerId,
          new URLSearchParams({
            limit: String(pageSize),
            offset: String(page * pageSize),
          }),
          signal,
        ),
      [triggerId, page, pageSize],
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
        <DataTable label="触发器配置历史">
          <thead>
            <tr>
              <th>修订</th>
              <th>保存时间</th>
              <th>公开配置</th>
            </tr>
          </thead>
          <tbody>
            {query.data?.items.map((item) => (
              <tr key={item.revision}>
                <td>r{item.revision}</td>
                <td>{formatUtcDateTime(item.created_at)}</td>
                <td>
                  <JsonDetails
                    title={`查看 r${item.revision} 配置`}
                    value={item.definition}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </DataTable>
      )}
      {query.data && (
        <Pagination
          page={page}
          pageSize={pageSize}
          onPageSizeChange={setPageSize}
          total={query.data.total}
          onChange={setPage}
        />
      )}
    </>
  );
}
