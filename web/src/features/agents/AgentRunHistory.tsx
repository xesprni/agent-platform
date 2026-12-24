import { Reference } from "../../components/DebugMode";
/** 读取本人运行的服务端分页；只在选择后查询单次用量，避免每行额外请求。 */
import { OverlayPresence } from "../../components/overlay/OverlayPresence";
import { usePagination } from "../../hooks/usePagination";
import { useCallback, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import type { components } from "../../api/generated/openapi";
import {
  Drawer,
  EmptyState,
  Field,
  IconButton,
  Loading,
  Pagination,
  Status,
  Button,
  Input,
  Select,
} from "../../components/ui";
import { ArrowUpRight, RefreshCw, Search } from "lucide-react";
import { useRequest } from "../../hooks/useRequest";
import { withReturnTo } from "../../hooks/useListLocation";
import { useAuth } from "../auth/AuthProvider";
import { agentManagementApi } from "./managementApi";
import { AgentUsage } from "./AgentUsage";
import { AgentHistoryTime, reportedTokens } from "./agentHistoryDisplay";
import "./agent-management.css";

class HistoryFilters {
  static readonly statuses: Record<components["schemas"]["RunStatus"], string> =
    {
      QUEUED: "排队中",
      RUNNING: "运行中",
      RETRY_WAIT: "等待重试",
      SUCCEEDED: "成功",
      FAILED: "失败",
      CANCELLED: "已取消",
      TIMED_OUT: "已超时",
      WAITING_APPROVAL: "待人工确认",
      RECOVERY_PENDING: "等待恢复",
    };
}
export function AgentRunHistory({ profileId }: { profileId: string }) {
  const { can, user } = useAuth();
  if (!can("read")) return <p>当前身份无读取本人运行历史的权限。</p>;
  return (
    <RunHistorySession
      key={`${user?.tenant_id}:${user?.id}:${profileId}`}
      profileId={profileId}
    />
  );
}
function RunHistorySession({ profileId }: { profileId: string }) {
  const { can, user } = useAuth();
  const location = useLocation();
  const identity = user ? `${user.tenant_id}:${user.id}` : null;
  const allowed = can("read");
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const [status, setStatus] = useState("");
  const [revision, setRevision] = useState("");
  const [filter, setFilter] = useState({ status: "", revision: "" });
  const [selectedRun, setSelectedRun] = useState<string | null>(null);
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        allowed && identity
          ? agentManagementApi.history(
              { profileId, page, pageSize, ...filter },
              signal,
            )
          : Promise.resolve(null),
      [allowed, identity, profileId, page, pageSize, filter],
    ),
  );
  if (!allowed) return <p>当前身份无读取本人运行历史的权限。</p>;
  return (
    <div className="agent-management-section agent-run-history">
      <div className="agent-history-intro">
        <p>仅显示本人的运行，按运行时固定修订核对状态与用量。</p>
        <IconButton
          label="刷新运行历史"
          onClick={query.reload}
          disabled={query.loading}
        >
          <RefreshCw size={16} aria-hidden="true" />
        </IconButton>
      </div>
      <form
        className="filter-bar agent-management-filters list-filters"
        onSubmit={(event) => {
          event.preventDefault();
          setPage(0);
          setSelectedRun(null);
          setFilter({ status, revision });
        }}
      >
        <Field label="运行状态">
          <Select
            value={status}
            onChange={(event) => setStatus(event.target.value)}
          >
            <option value="">全部状态</option>
            {Object.entries(HistoryFilters.statuses).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="固定配置修订">
          <Input
            type="number"
            min={1}
            step={1}
            value={revision}
            onChange={(event) => setRevision(event.target.value)}
            placeholder="全部修订"
          />
        </Field>
        <Button type="submit">
          <Search size={14} aria-hidden="true" />
          应用筛选
        </Button>
      </form>
      <Loading {...query} retry={query.reload} />
      {query.data && !query.error && (
        <>
          {!query.loading && query.data.items.length === 0 && (
            <EmptyState
              title="暂无本人运行"
              description="当前筛选下没有本人的运行，可调整状态或固定修订。"
            />
          )}
          {query.data.items.length > 0 && (
            <div
              className="agent-history-directory"
              role="region"
              aria-label="本人 Agent 运行历史"
            >
              <div className="agent-run-columns" aria-hidden="true">
                <span>运行与创建时间</span>
                <span>状态与固定修订</span>
                <span>用量摘要</span>
                <span>操作</span>
              </div>
              <ul className="agent-history-list">
                {query.data.items.map((run) => (
                  <li className="agent-run-row" key={run.run_id}>
                    <div className="agent-record-identity">
                      <code className="agent-record-id">
                        <Reference value={run.run_id} />
                      </code>
                      <span className="agent-record-secondary">
                        <AgentHistoryTime value={run.created_at} />
                      </span>
                    </div>
                    <div className="agent-record-state">
                      <div className="agent-record-badges">
                        <Status value={run.status} />
                        <span className="agent-revision-tag">
                          r{run.profile_revision}
                        </span>
                      </div>
                      <span className="agent-record-secondary">
                        {run.writer_stopped
                          ? "写入器已停止"
                          : "写入器未标记停止"}
                      </span>
                    </div>
                    <div className="agent-record-usage">
                      <span className="agent-record-usage-total">
                        {reportedTokens(run.usage.reported_total_tokens)}
                        {run.usage.reported_total_tokens !== null && (
                          <small> token</small>
                        )}
                      </span>
                      <span className="agent-record-secondary">
                        已报告总用量
                      </span>
                      <span className="agent-record-secondary">
                        预算占用{" "}
                        {run.usage.budget_tokens.toLocaleString("zh-CN")} token
                      </span>
                    </div>
                    <div className="agent-record-actions">
                      <Button onClick={() => setSelectedRun(run.run_id)}>
                        查看用量
                      </Button>
                      <Link
                        className="agent-record-link"
                        to={withReturnTo(
                          `/runs/${encodeURIComponent(run.run_id)}`,
                          `${location.pathname}${location.search}`,
                        )}
                      >
                        查看运行与产物
                        <ArrowUpRight size={14} aria-hidden="true" />
                      </Link>
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          )}
          <Pagination
            pageSize={pageSize}
            onPageSizeChange={setPageSize}
            page={page}
            total={query.data.total}
            onChange={(next) => {
              setSelectedRun(null);
              setPage(next);
            }}
          />
        </>
      )}
      <OverlayPresence>
        {selectedRun && (
          <Drawer
            open
            title="所选运行用量"
            size="large"
            description={
              <code className="agent-record-id">
                <Reference value={selectedRun} />
              </code>
            }
            onClose={() => setSelectedRun(null)}
            footer={
              <Link
                className="agent-record-link"
                to={withReturnTo(
                  `/runs/${encodeURIComponent(selectedRun)}`,
                  `${location.pathname}${location.search}`,
                )}
              >
                查看运行与产物
                <ArrowUpRight size={14} aria-hidden="true" />
              </Link>
            }
          >
            <AgentUsage key={selectedRun} runId={selectedRun} />
          </Drawer>
        )}
      </OverlayPresence>
    </div>
  );
}
