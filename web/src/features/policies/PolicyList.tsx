import { displayTime } from "../../components/date-time/displayTime";
import { useActionQueryFeedback } from "../resource-management/useActionQueryFeedback";
import "../resource-management/directory-tables.css";
import { useListPagination } from "../../hooks/usePagination";
import { useDirectoryPageBounds } from "../resource-management/useDirectoryPageBounds";
/** 策略目录只负责对象浏览；创建和检查要求在独立任务页完成。 */
import { RefreshCw } from "lucide-react";
import { useCallback } from "react";
import { Link, useLocation } from "react-router-dom";
import {
  DataTable,
  IconButton,
  PageHeader,
  Panel,
  Loading,
  Pagination,
  WorkspaceFrame,
  RowActions,
  EllipsisText,
  Status,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { withReturnTo } from "../../hooks/useListLocation";
import { useAuth } from "../auth/AuthProvider";
import { policyApi } from "./api";
import { PolicyDeleteAction } from "./PolicyDeleteAction";
import "./policy-directory.css";
import { WorkflowDirectoryFilters } from "./WorkflowDirectoryFilters";
import { WorkflowDomainAction } from "./WorkflowDomainAction";
import { parseWorkflowDomain } from "./WorkflowDomainField";
import { WorkflowStateActions } from "./WorkflowStateActions";
export function PolicyList() {
  const { page, setPage, pageSize, setPageSize, pageSizeOptions } =
    useListPagination();
  const location = useLocation();
  const source = `${location.pathname}${location.search}`;
  const auth = useAuth();
  const filters = new URLSearchParams(location.search);
  const name = filters.get("name") ?? "";
  const businessDomain = parseWorkflowDomain(filters.get("business_domain"));
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        policyApi.list(
          {
            page,
            pageSize,
            ...(name ? { name } : {}),
            ...(businessDomain ? { business_domain: businessDomain } : {}),
          },
          signal,
        ),
      [page, pageSize, name, businessDomain],
    ),
    {
      keepPreviousData: true,
      previousDataKey: JSON.stringify([
        auth.user?.tenant_id,
        auth.user?.id,
        name,
        businessDomain,
      ]),
    },
  );

  const { readError, reloadForAction, refresh } = useActionQueryFeedback(query);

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
      label="Workflow 工作区"
      header={
        <PageHeader
          title="Workflow"
          description="编排工具、策略与 Agent，集中管理流程调试和逐节点执行追踪。"
          actions={
            <>
              <IconButton
                label="刷新"
                onClick={refresh}
                disabled={query.loading}
              >
                <RefreshCw size={16} aria-hidden="true" />
              </IconButton>
              {auth.can("edit") && (
                <Link
                  className="ui-button ui-button--primary"
                  to={withReturnTo("/policies/new", source)}
                >
                  新建 Workflow
                </Link>
              )}
            </>
          }
        />
      }
      toolbar={<WorkflowDirectoryFilters />}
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
      <Panel className="directory-panel">
        <Loading
          {...query}
          error={readError}
          empty={!query.data?.items.length}
          retry={refresh}
        />
        {query.data && (
          <>
            <DataTable
              label="Workflow 目录"
              fixedColumns="both"
              className="policy-directory-table"
            >
              <thead>
                <tr>
                  <th>流程名称</th>
                  <th>归属业务</th>
                  <th>流程说明</th>
                  <th>流程状态</th>
                  <th>创建时间</th>
                  <th className="row-actions-column">操作</th>
                </tr>
              </thead>
              <tbody>
                {query.data.items.map((policy) => (
                  <tr key={policy.id}>
                    <td>
                      <Link
                        to={withReturnTo(
                          `/policies/${encodeURIComponent(policy.id)}`,
                          source,
                        )}
                      >
                        <strong>
                          <EllipsisText text={policy.name} />
                        </strong>
                      </Link>
                    </td>
                    <td>
                      <EllipsisText text={policy.business_domain ?? "未归类"} />
                    </td>
                    <td>
                      <EllipsisText
                        text={policy.description || "—"}
                        className="policy-directory-description"
                      />
                    </td>
                    <td>
                      <div>
                        {policy.status === "UNPUBLISHED" ||
                        (!policy.status && !policy.active_version) ? (
                          <span className="directory-revision">
                            未发布（创建完成）
                          </span>
                        ) : (
                          <Status
                            value={
                              policy.status ??
                              (policy.paused ? "PAUSED" : "PUBLISHED")
                            }
                          />
                        )}
                        <span className="directory-revision">
                          {policy.active_version
                            ? `v${policy.active_version}`
                            : "未发布"}
                          {policy.rollout_active && " · 灰度中"}
                        </span>
                      </div>
                    </td>
                    <td>
                      {policy.created_at ? displayTime(policy.created_at) : "—"}
                    </td>
                    <td className="row-actions-column">
                      <RowActions>
                        <Link
                          className="ui-button ui-button--secondary"
                          aria-label={`编排流程 ${policy.name}`}
                          to={withReturnTo(
                            `/policies/${encodeURIComponent(policy.id)}?view=orchestration`,
                            source,
                          )}
                        >
                          编排流程
                        </Link>
                        <Link
                          className="ui-button ui-button--secondary"
                          aria-label={`执行记录 ${policy.name}`}
                          to={`/runs?policy_id=${encodeURIComponent(policy.id)}`}
                        >
                          执行记录
                        </Link>
                        <WorkflowStateActions
                          policy={policy}
                          reload={reloadForAction}
                        />
                        <WorkflowDomainAction
                          policy={policy}
                          reload={reloadForAction}
                        />
                        <PolicyDeleteAction
                          policy={policy}
                          disabled={policy.rollout_active}
                          reload={reloadForAction}
                        />
                      </RowActions>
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
