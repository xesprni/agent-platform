/** 管理页面共用的权限边界、格式及一次性秘密阅读层；不隐式授予业务能力。 */
import { useCallback, type ReactNode } from "react";
import { z } from "zod";
import { useAuth } from "../auth/AuthProvider";
import { useRequest } from "../../hooks/useRequest";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import { useListPagination } from "../../hooks/usePagination";
import { useDirectoryPageBounds } from "../resource-management/useDirectoryPageBounds";
import { Loading, Pagination, Button, CodeBlock } from "../../components/ui";
import { formatUtcDateTime } from "../../components/date-time/localDateTime";
import { FormDialog } from "../../components/overlay/FormDialog";
export function PermissionBoundary({
  permission,
  children,
}: {
  permission: string;
  children: ReactNode;
}) {
  const auth = useAuth();
  return auth.can(permission) ? (
    <>{children}</>
  ) : (
    <p role="status">当前账号没有此页面的权限（{permission}）。</p>
  );
}
export function identityKey(user: ReturnType<typeof useAuth>["user"]): string {
  return user
    ? `${user.tenant_id}:${user.id}:${user.permissions.join(",")}`
    : "guest";
}
export function localTime(value: string | null | undefined): string {
  return value ? `${new Date(value).toLocaleString()}（本地时间）` : "未记录";
}
export function useDirectory<T>(
  path: string,
  schema: z.ZodType<T, unknown>,
  filters = "",
) {
  const pagination = useListPagination();
  const { page, pageSize } = pagination;
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `${path}?limit=${pageSize}&offset=${page * pageSize}${filters}`,
          listSchema(schema),
          { signal },
        ),
      [path, schema, page, pageSize, filters],
    ),
    {
      keepPreviousData: true,
      previousDataKey: JSON.stringify([path, filters]),
    },
  );
  useDirectoryPageBounds({
    page,
    pageSize,
    total: query.data?.total,
    loading: query.loading,
    error: query.error,
    setPage: pagination.setPage,
  });
  return { ...query, pagination };
}
export function DirectoryState<T>({
  query,
}: {
  query: ReturnType<typeof useDirectory<T>>;
}) {
  return (
    <Loading
      loading={query.loading}
      error={query.error}
      empty={!query.data?.items.length}
      retry={query.reload}
    />
  );
}
export function DirectoryPagination<T>({
  query,
}: {
  query: ReturnType<typeof useDirectory<T>>;
}) {
  return query.data ? (
    <Pagination
      {...query.pagination}
      onChange={query.pagination.setPage}
      onPageSizeChange={query.pagination.setPageSize}
      total={query.data.total}
    />
  ) : null;
}
export interface OneTimeSecret {
  title: string;
  value: string;
  expiresAt?: string;
}
export function SecretDialog({
  secret,
  onClose,
}: {
  secret: OneTimeSecret | null;
  onClose: () => void;
}) {
  return (
    <FormDialog
      open={Boolean(secret)}
      title={secret?.title ?? "一次性秘密"}
      onClose={onClose}
      cancelLabel="关闭"
      footer={
        <Button variant="primary" onClick={onClose}>
          已安全保存，关闭
        </Button>
      }
    >
      <p>完整内容只在本次响应展示，关闭后无法再次读取。请通过可信渠道交付。</p>
      {secret?.expiresAt && <p>到期：{formatUtcDateTime(secret.expiresAt)}</p>}
      {secret && <CodeBlock text={secret.value} language="text" />}
    </FormDialog>
  );
}
