import { useActionQueryFeedback } from "../resource-management/useActionQueryFeedback";
import "../resource-management/directory-tables.css";
import { useListPagination } from "../../hooks/usePagination";
import { useDirectoryPageBounds } from "../resource-management/useDirectoryPageBounds";
/** 连接目录只呈现对象与状态，URL 保存页码和已有软删除筛选。 */
import {
  Checkbox,
  DataTable,
  IconButton,
  Loading,
  PageHeader,
  Pagination,
  Panel,
  Status,
  RowActions,
  WorkspaceFrame,
} from "../../components/ui";
import { RefreshCw } from "lucide-react";
import { useCallback, useState } from "react";
import {
  Link,
  useNavigate,
  useLocation,
  useSearchParams,
} from "react-router-dom";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";

import { withReturnTo } from "../../hooks/useListLocation";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { ConnectionStateToggle } from "./ConnectionStateToggle";
import { ConnectionOperations } from "./ConnectionOperations";
import { connectionDetailSchema } from "./types";
import "./connections.css";
import {
  ConnectionDirectoryCategory,
  type ConnectionCategory,
} from "./directoryCategory";
import { ConnectionPresentation } from "./presentation";
export function ConnectionsPage({
  category = "database",
}: {
  category?: ConnectionCategory;
}) {
  const auth = useAuth();
  if (!auth.can("read"))
    return <p role="status">当前账号无读取数据连接的权限。</p>;
  return (
    <ConnectionDirectory
      category={category}
      key={`${auth.user?.tenant_id}:${auth.user?.id}:${auth.user?.permissions.join(",")}:${category}`}
    />
  );
}
function ConnectionDirectory({ category }: { category: ConnectionCategory }) {
  const base = ConnectionDirectoryCategory.base(category);
  const label = ConnectionDirectoryCategory.labels[category];
  const { page, setPage, pageSize, setPageSize, pageSizeOptions } =
    useListPagination();
  const [search, setSearch] = useSearchParams();
  const includeDeleted = search.get("include_deleted") === "true";
  const [dirty, setDirty] = useState(false);
  const auth = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const source = `${location.pathname}${location.search}`;
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/connections?offset=${page * pageSize}&limit=${pageSize}&include_deleted=${includeDeleted}&category=${category}`,
          listSchema(connectionDetailSchema),
          { signal },
        ),
      [page, pageSize, includeDeleted, category],
    ),
    {
      keepPreviousData: true,
      previousDataKey: JSON.stringify([category, includeDeleted]),
    },
  );

  useDirectoryPageBounds({
    page,
    pageSize,
    total: query.data?.total,
    loading: query.loading,
    error: query.error,
    setPage,
  });
  const { readError, reloadForAction, refresh } = useActionQueryFeedback(query);

  return (
    <WorkspaceFrame
      label={`${label}工作区`}
      header={
        <PageHeader
          title={label}
          description={
            category === "http"
              ? "独立管理 HTTP API 地址、请求凭据、配置修订与连接测试。"
              : "管理 MySQL、Doris、PostgreSQL、ClickHouse、StarRocks、Redis 等数据库连接、配置修订与凭据。"
          }
          actions={
            auth.can("connections.manage") && (
              <Link
                className="ui-button ui-button--primary"
                to={withReturnTo(`${base}/new`, source)}
              >
                {category === "http" ? "新建 HTTP API" : "新建数据库连接"}
              </Link>
            )
          }
        />
      }
      toolbar={
        <div className="connection-directory-toolbar">
          <Checkbox
            label="显示已删除连接"
            checked={includeDeleted}
            onChange={(event) => {
              const next = new URLSearchParams(search);
              next.delete("page");
              if (event.target.checked) next.set("include_deleted", "true");
              else next.delete("include_deleted");
              setSearch(next);
            }}
          />
          <IconButton label="刷新列表" onClick={refresh}>
            <RefreshCw size={16} aria-hidden="true" />
          </IconButton>
        </div>
      }
      footer={
        query.data && (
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
      <UnsavedChangesGuard
        dirty={dirty}
        resourceKey="connection-directory"
        resourceName="连接凭据轮换"
      />
      <Panel className="directory-panel">
        <Loading
          {...query}
          error={readError}
          empty={!query.data?.items.length}
          retry={refresh}
        />
        {Boolean(query.data?.items.length) && (
          <DataTable
            label={`${label}目录`}
            fixedColumns="both"
            className="connection-directory-table"
          >
            <thead>
              <tr>
                <th>名称</th>
                <th>类型 / 修订</th>
                <th>状态</th>
                <th className="connection-directory-actions">操作</th>
              </tr>
            </thead>
            <tbody>
              {query.data?.items.map((item) => (
                <tr key={item.id}>
                  <td>
                    <Link
                      to={withReturnTo(
                        ConnectionDirectoryCategory.detail(item.id, item.kind),
                        source,
                      )}
                    >
                      <strong>{item.name}</strong>
                    </Link>
                  </td>
                  <td>
                    {ConnectionPresentation.kind(
                      item.kind,
                      item.config.doris_version,
                    )}{" "}
                    · r{item.revision}
                  </td>
                  <td>
                    {item.deleted_at ? (
                      <Status value="DELETED" />
                    ) : (
                      <Status
                        value={item.enabled ? "ENABLED" : "DISABLED"}
                        label={item.enabled ? "已启用" : "已停止"}
                        tone={item.enabled ? "success" : "warning"}
                      />
                    )}
                  </td>
                  <td className="connection-directory-actions">
                    <RowActions>
                      <ConnectionStateToggle
                        actionButton
                        key={`${item.id}:${item.enabled}`}
                        connection={item}
                        canManage={auth.can("connections.manage")}
                        reload={reloadForAction}
                      />
                      <ConnectionOperations
                        onHistory={() =>
                          navigate(
                            withReturnTo(
                              `${ConnectionDirectoryCategory.detail(item.id, item.kind)}?view=history`,
                              source,
                            ),
                          )
                        }
                        key={`${item.id}:${item.revision}:${item.credential_generation}:${item.enabled}:${item.deleted_at}`}
                        connection={item}
                        canManage={auth.can("connections.manage")}
                        reload={reloadForAction}
                        onDirtyChange={setDirty}
                        presentation="inline"
                      />
                    </RowActions>
                  </td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        )}
      </Panel>
    </WorkspaceFrame>
  );
}
