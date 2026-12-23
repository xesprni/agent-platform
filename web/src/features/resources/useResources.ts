import { useListPagination } from "../../hooks/usePagination";
import { useDirectoryPageBounds } from "../resource-management/useDirectoryPageBounds";
/** 目录查询只管理分页；写入与固定对象读取由各任务独立拥有。 */
import { useCallback } from "react";

import { useRequest } from "../../hooks/useRequest";
import { resourceApi } from "./api";
import type { ResourceKind } from "./types";
export function useResources(kind: ResourceKind) {
  const { page, setPage, pageSize, setPageSize, pageSizeOptions } =
    useListPagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        resourceApi.list(kind, { page, pageSize }, signal),
      [kind, page, pageSize],
    ),
    { keepPreviousData: true, previousDataKey: kind },
  );
  useDirectoryPageBounds({
    page,
    pageSize,
    total: query.data?.total,
    loading: query.loading,
    error: query.error,
    setPage,
  });
  return { page, setPage, pageSize, setPageSize, pageSizeOptions, query };
}
