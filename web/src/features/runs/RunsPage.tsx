import { displayTime } from "../../components/date-time/displayTime";
import { useListPagination } from "../../hooks/usePagination";
import { useDirectoryPageBounds } from "../resource-management/useDirectoryPageBounds";
import "./run-task.css";
import { RefreshCw } from "lucide-react";
/** 运行目录保留已有筛选与分页，URL 记录浏览位置。 */
import { useCallback } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { api } from "../../api/client";
import { listSchema, runSchema } from "../../api/contracts";
import {
  IconButton,
  DataTable,
  Select,
  PageHeader,
  Panel,
  Field,
  Loading,
  MetadataList,
  Status,
  Pagination,
  WorkspaceFrame,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { withReturnTo } from "../../hooks/useListLocation";
import { useAuth } from "../auth/AuthProvider";
import { RunPresentation } from "./presentation";
import { PolicyFilter } from "../../components/PolicyFilter";
import { RunBusinessFilter } from "./RunBusinessFilter";
import { BusinessIdValue } from "../../components/BusinessIdField";
class RunListStates {
  static readonly labels: Readonly<Record<string, string>> = {
    QUEUED: "排队中",
    RUNNING: "运行中",
    RETRY_WAIT: "等待重试",
    SUCCEEDED: "成功",
    FAILED: "失败",
    CANCELLED: "已取消",
    TIMED_OUT: "已超时",
    INTERRUPTED: "已中断",
  };
  static readonly values = Object.keys(this.labels);
}
export function RunsPage() {
  const { page, setPage, pageSize, setPageSize, pageSizeOptions } =
    useListPagination();
  const [search, setSearch] = useSearchParams();
  const location = useLocation();
  const source = `${location.pathname}${location.search}`;
  const { can, user } = useAuth();
  const businessId = search.get("business_id") ?? "";
  const policyId = search.get("policy_id") ?? "";
  const filter = RunListStates.values.includes(search.get("status") ?? "")
    ? (search.get("status") ?? "")
    : "";
  const narrowed = Boolean(filter || businessId);
  const scope = `&kind=RULE&policy_id=${encodeURIComponent(policyId)}`;
  const listPath = policyId
    ? `/runs?offset=${page * pageSize}&limit=${pageSize}${filter ? `&status=${encodeURIComponent(filter)}` : ""}${scope}${businessId ? `&business_id=${encodeURIComponent(businessId)}` : ""}`
    : "";
  const query = useRequest(
    useCallback(
      async (signal: AbortSignal) => {
        if (!listPath) return undefined;
        const data = await api.request(listPath, listSchema(runSchema), {
          signal,
        });
        return data;
      },
      [listPath],
    ),
    {
      keepPreviousData: true,
      previousDataKey: JSON.stringify([
        user?.tenant_id,
        user?.id,
        policyId,
        filter,
        businessId,
      ]),
    },
  );
  const executionCount = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        policyId && narrowed
          ? api
              .request(
                `/runs?offset=0&limit=1${scope}`,
                listSchema(runSchema).pick({ total: true }),
                { signal },
              )
              .then((data) => ({ policyId, total: data.total }))
          : Promise.resolve(undefined),
      [policyId, narrowed, scope],
    ),
  );
  const listing = query.data;
  const total = narrowed
    ? executionCount.data?.policyId === policyId
      ? executionCount.data.total
      : undefined
    : listing?.total;

  useDirectoryPageBounds({
    page,
    pageSize,
    total: listing?.total,
    loading: query.loading,
    error: query.error,
    setPage,
  });
  return (
    <WorkspaceFrame
      label="Workflow 运行工作区"
      header={
        <PageHeader
          title="运行与Trace"
          description="选择一个 Workflow 查看执行记录。每条记录对应一次运行及其 Trace。"
          actions={
            <IconButton
              label="刷新"
              disabled={!policyId}
              onClick={() => {
                query.reload();
                if (narrowed) executionCount.reload();
              }}
            >
              <RefreshCw size={16} aria-hidden="true" />
            </IconButton>
          }
        />
      }
      toolbar={
        <div className="toolbar list-filters">
          <PolicyFilter
            key={`${user?.tenant_id}:${user?.id}`}
            label="Workflow 筛选"
            allLabel="请选择 Workflow"
            emptyMessage="暂无可选 Workflow。"
            value={policyId}
            onChange={(value) => {
              const next = new URLSearchParams(search);
              next.delete("page");
              if (value) next.set("policy_id", value);
              else next.delete("policy_id");
              setSearch(next);
            }}
          />
          {policyId && (
            <>
              <RunBusinessFilter
                key={businessId}
                value={businessId}
                onChange={(value) => {
                  const next = new URLSearchParams(search);
                  next.delete("page");
                  if (value) next.set("business_id", value);
                  else next.delete("business_id");
                  setSearch(next);
                }}
              />
              <Field label="状态筛选">
                <Select
                  value={filter}
                  onChange={(event) => {
                    const next = new URLSearchParams(search);
                    next.delete("page");
                    if (event.target.value)
                      next.set("status", event.target.value);
                    else next.delete("status");
                    setSearch(next);
                  }}
                >
                  <option value="">全部</option>
                  {RunListStates.values.map((status) => (
                    <option key={status} value={status}>
                      {RunListStates.labels[status]}
                    </option>
                  ))}
                </Select>
              </Field>
            </>
          )}
        </div>
      }
      footer={
        listing && (
          <Pagination
            page={page}
            total={listing.total}
            onChange={setPage}
            pageSize={pageSize}
            pageSizeOptions={pageSizeOptions}
            onPageSizeChange={setPageSize}
          />
        )
      }
    >
      <Panel className="directory-panel">
        {!policyId && <p className="empty">请选择 Workflow 查看执行记录。</p>}
        {policyId && narrowed && (
          <Loading
            loading={executionCount.loading}
            error={executionCount.error}
            retry={executionCount.reload}
          />
        )}
        {policyId && total !== undefined && (
          <MetadataList
            items={[
              { label: "累计执行次数", value: total },
              ...(narrowed && listing
                ? [{ label: "符合筛选", value: listing.total }]
                : []),
            ]}
          />
        )}
        {policyId && (
          <Loading
            {...query}
            empty={!listing?.items.length}
            retry={query.reload}
          />
        )}
        {policyId && listing && (
          <>
            <DataTable label="Workflow 运行目录" fixedColumns="first">
              <thead>
                <tr>
                  <th>执行记录</th>
                  <th>业务 ID</th>
                  <th>Workflow</th>
                  <th>运行方式</th>
                  <th>状态</th>
                  <th>创建时间</th>
                  <th>完成时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {listing.items.map((run) => (
                  <tr key={run.id}>
                    <td>
                      <code>{run.id.slice(0, 8)}</code>
                    </td>
                    <td className="run-business-id">
                      <BusinessIdValue value={run.business_id} />
                    </td>
                    <td className="run-policy-name">
                      {run.policy_name || "—"}
                    </td>
                    <td>{RunPresentation.label(run)}</td>
                    <td>
                      <Status value={run.status} />
                    </td>
                    <td>
                      {run.created_at ? displayTime(run.created_at) : "—"}
                    </td>
                    <td>
                      {run.completed_at ? displayTime(run.completed_at) : "—"}
                    </td>
                    <td>
                      <Link
                        aria-label={`运行 ${run.id.slice(0, 8)}`}
                        to={withReturnTo(
                          `/runs/${run.id}${can("data.read") ? "?view=nodes" : ""}`,
                          source,
                        )}
                      >
                        {can("data.read") ? "查看 Trace" : "查看运行"}
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </DataTable>
          </>
        )}
      </Panel>
    </WorkspaceFrame>
  );
}
