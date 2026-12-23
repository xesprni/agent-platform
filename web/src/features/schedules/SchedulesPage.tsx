import { useActionQueryFeedback } from "../resource-management/useActionQueryFeedback";
import "../resource-management/directory-tables.css";
import { useListPagination } from "../../hooks/usePagination";
import { useDirectoryPageBounds } from "../resource-management/useDirectoryPageBounds";
import { RefreshCw, Pencil, History } from "lucide-react";
/** 计划目录只承载对象浏览；创建、编辑、历史和短操作进入各自任务层。 */
import { useCallback, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import {
  Pagination,
  PageHeader,
  WorkspaceFrame,
  RowActions,
  Status,
  Loading,
  DataTable,
  Tooltip,
  EllipsisText,
  IconButton,
} from "../../components/ui";
import { withReturnTo } from "../../hooks/useListLocation";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import "./schedules.css";
import { ScheduleActions } from "./ScheduleActions";
import { formatInterval } from "./formatInterval";
import { ScheduleNextRun } from "./ScheduleNextRun";
import { scheduleSchema, scheduleTargetLabels } from "./types";
export function SchedulesPage() {
  const { user, can } = useAuth();
  return (
    <SchedulesSession
      key={`${user?.tenant_id}:${user?.id}:${can("read")}:${can("edit")}:${can("execute")}`}
    />
  );
}
function SchedulesSession() {
  const { can } = useAuth();
  const allowed = can("read");
  const { page, setPage, pageSize, setPageSize, pageSizeOptions } =
    useListPagination();
  const location = useLocation();
  const navigate = useNavigate();
  const source = `${location.pathname}${location.search}`;
  const [actionDirty, setActionDirty] = useState<Record<string, boolean>>({});
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        allowed
          ? api.request(
              `/schedules?offset=${page * pageSize}&limit=${pageSize}`,
              listSchema(scheduleSchema),
              { signal },
            )
          : Promise.resolve(null),
      [page, pageSize, allowed],
    ),
    { keepPreviousData: true },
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
    <>
      <UnsavedChangesGuard
        dirty={Object.values(actionDirty).some(Boolean)}
        resourceKey="schedule-list-actions"
        resourceName="计划执行 / 补跑参数"
      />
      <WorkspaceFrame
        header={
          <PageHeader
            title="定时任务"
            description="按时间触发绑定的 Workflow，由流程统一编排工具、策略、Skill、Agent 与 MCP。"
            actions={
              <>
                {can("edit") && can("execute") && (
                  <Link
                    className="ui-button ui-button--primary"
                    to={withReturnTo("/schedules/new", source)}
                  >
                    新建定时任务
                  </Link>
                )}
                {allowed && (
                  <IconButton
                    label="刷新列表"
                    disabled={query.loading}
                    onClick={refresh}
                  >
                    <RefreshCw size={16} aria-hidden="true" />
                  </IconButton>
                )}
              </>
            }
          />
        }
        footer={
          allowed &&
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
        {!allowed ? (
          <p role="status">当前身份无读取计划的权限。</p>
        ) : (
          <>
            <Loading
              {...query}
              error={readError}
              empty={!query.data?.items.length}
              retry={refresh}
            />
            {query.data && (
              <>
                <DataTable
                  fixedColumns="both"
                  label="计划目录"
                  className="schedules-directory"
                >
                  <colgroup>
                    <col />
                    <col />
                    <col className="schedule-frequency-column" />
                    <col className="schedule-next-column" />
                    <col className="schedule-status-column" />
                    <col className="schedule-actions-column" />
                  </colgroup>
                  <thead>
                    <tr>
                      <th>计划名称</th>
                      <th>关联 Workflow</th>
                      <th>执行频率</th>
                      <th>下次执行</th>
                      <th>启用状态</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {query.data.items.map((schedule) => (
                      <tr key={schedule.id}>
                        <td>
                          <Tooltip content={schedule.name}>
                            <Link
                              className="schedule-name-link"
                              to={withReturnTo(
                                `/schedules/${encodeURIComponent(schedule.id)}`,
                                source,
                              )}
                            >
                              {schedule.name}
                            </Link>
                          </Tooltip>
                          <small>r{schedule.revision}</small>
                        </td>
                        <td>
                          {(schedule.target_kind === "RULE_EVALUATION" ||
                            schedule.target_kind === "DATA_SCAN") &&
                          typeof schedule.parameters.policy_id === "string" ? (
                            <>
                              <Tooltip
                                content={
                                  schedule.policy_name || "查看关联 Workflow"
                                }
                              >
                                <Link
                                  className="schedule-workflow-link"
                                  to={`/policies/${encodeURIComponent(schedule.parameters.policy_id)}`}
                                >
                                  {schedule.policy_name || "查看关联 Workflow"}
                                </Link>
                              </Tooltip>
                              {schedule.target_kind === "DATA_SCAN" && (
                                <small>{scheduleTargetLabels.DATA_SCAN}</small>
                              )}
                            </>
                          ) : (
                            scheduleTargetLabels[schedule.target_kind]
                          )}
                        </td>
                        <td>
                          <EllipsisText
                            text={
                              schedule.cron_expression ??
                              formatInterval(schedule.interval_seconds)
                            }
                          />
                        </td>
                        <td>
                          <ScheduleNextRun
                            value={schedule.next_run_at}
                            timeZone={schedule.timezone}
                          />
                          {schedule.next_run_at == null && (
                            <small>{schedule.timezone}</small>
                          )}
                        </td>
                        <ScheduleActions
                          key={`${schedule.id}:${schedule.revision}`}
                          schedule={schedule}
                          reload={reloadForAction}
                          menuItems={[
                            ...(can("edit")
                              ? [
                                  {
                                    id: "edit",
                                    label: "编辑计划",
                                    icon: <Pencil size={16} />,
                                    group: "navigate",
                                    onSelect: () =>
                                      navigate(
                                        withReturnTo(
                                          `/schedules/${encodeURIComponent(schedule.id)}/edit`,
                                          source,
                                        ),
                                      ),
                                  },
                                ]
                              : []),
                            {
                              id: "history",
                              label: "运行历史",
                              icon: <History size={16} />,
                              group: "navigate",
                              onSelect: () =>
                                navigate(
                                  withReturnTo(
                                    `/schedules/${encodeURIComponent(schedule.id)}?view=history`,
                                    source,
                                  ),
                                ),
                            },
                          ]}
                          onDirtyChange={(dirty) =>
                            setActionDirty((current) =>
                              current[schedule.id] === dirty
                                ? current
                                : { ...current, [schedule.id]: dirty },
                            )
                          }
                          renderControls={({ toggle, menu }) => (
                            <>
                              <td>
                                <Status
                                  value={
                                    schedule.enabled ? "ENABLED" : "DISABLED"
                                  }
                                  label={schedule.enabled ? "已启用" : "已停止"}
                                  tone={
                                    schedule.enabled ? "success" : "warning"
                                  }
                                />
                              </td>
                              <td className="schedule-directory-actions">
                                <RowActions label={`${schedule.name}的操作`}>
                                  {toggle}
                                  {menu}
                                </RowActions>
                              </td>
                            </>
                          )}
                        />
                      </tr>
                    ))}
                  </tbody>
                </DataTable>
              </>
            )}
          </>
        )}
      </WorkspaceFrame>
    </>
  );
}
