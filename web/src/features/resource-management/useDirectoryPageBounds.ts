/** 服务端返回真实总量后收缩失效末页；加载中的旧总量不能覆盖新筛选页码。 */
import { useEffect } from "react";
import { PaginationDefaults } from "../../hooks/usePagination";

interface DirectoryPageBounds {
  page: number;
  pageSize: number;
  total: number | undefined;
  loading: boolean;
  error: string;
  setPage: (page: number) => void;
}
export function useDirectoryPageBounds({
  page,
  pageSize,
  total,
  loading,
  error,
  setPage,
}: DirectoryPageBounds): void {
  useEffect(() => {
    if (loading || error || total === undefined) return;
    const lastPage = PaginationDefaults.lastPage(total, pageSize);
    if (page > lastPage) setPage(lastPage);
  }, [page, pageSize, total, loading, error, setPage]);
}
