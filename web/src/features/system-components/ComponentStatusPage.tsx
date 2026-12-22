/** 用同一份快照展示运行监控和组件检查；维护期间暂停轮询，保留原有权限边界。 */
import { useState } from "react";
import { RefreshCw, TriangleAlert } from "lucide-react";
import {
  Button,
  Checkbox,
  EmptyState,
  Loading,
  PageHeader,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { localTime, PermissionBoundary } from "../management/shared";
import { readComponentStatus } from "./api";
import { ComponentChecks } from "./ComponentChecks";
import { MonitoringOverview } from "./MonitoringOverview";
import { QueueTrend } from "./QueueTrend";
import { StatusRefresh, useStatusRefresh } from "./useStatusRefresh";
import "./component-status.css";

export function ComponentStatusPage() {
  const { user } = useAuth();
  return (
    <PermissionBoundary permission="security.read">
      <ComponentStatusOverview
        key={JSON.stringify([user?.tenant_id, user?.id])}
      />
    </PermissionBoundary>
  );
}

function ComponentStatusOverview() {
  const { can } = useAuth();
  const query = useRequest(readComponentStatus);
  const report = query.data;
  const [autoRefresh, setAutoRefresh] = useState(false);
  const [dialogOpen, setDialogOpen] = useState(false);
  useStatusRefresh(
    autoRefresh && !query.loading && !dialogOpen,
    query.reloadAsync,
  );
  return (
    <div className="management-content component-status-page">
      <PageHeader
        title="组件状态"
        description={
          report ? `最近检查于 ${localTime(report.checked_at)}` : undefined
        }
        actions={
          <>
            <Checkbox
              label={`每 ${StatusRefresh.intervalSeconds} 秒刷新`}
              checked={autoRefresh}
              onChange={(event) => setAutoRefresh(event.target.checked)}
            />
            <Button
              variant="primary"
              icon={<RefreshCw size={15} aria-hidden="true" />}
              loading={query.loading}
              onClick={query.reload}
            >
              重新检查
            </Button>
          </>
        }
      />
      <Loading
        loading={!report && query.loading}
        error={query.error}
        retry={query.reload}
      />
      {query.error && report && (
        <p className="component-status-page__stale" role="status">
          <TriangleAlert size={16} aria-hidden="true" />
          刷新失败，当前显示上次成功检查的结果。
        </p>
      )}
      {report &&
        (report.components.length ? (
          <>
            <MonitoringOverview
              queues={report.queues}
              components={report.components}
            />
            {report.metrics !== null && (
              <QueueTrend
                checkedAt={report.checked_at}
                queues={report.queues}
              />
            )}
            <ComponentChecks
              components={report.components}
              metrics={report.metrics}
              canManage={can("security.manage")}
              disabled={query.loading || Boolean(query.error)}
              reload={query.reloadAsync}
              onDialogChange={setDialogOpen}
            />
          </>
        ) : (
          <EmptyState
            title="未收到组件检查结果"
            description="请重新检查以获取组件状态。"
          />
        ))}
    </div>
  );
}
