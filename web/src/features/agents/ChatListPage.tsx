import { DebugOnly } from "../../components/DebugMode";
/** Chat 首页按真实会话分页；每行直达指定会话，不把 Agent 配置当成聊天记录。 */
import { useCallback, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { MessageSquare, Plus, RefreshCw } from "lucide-react";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import { useRequest } from "../../hooks/useRequest";
import { useListPagination } from "../../hooks/usePagination";
import { withReturnTo } from "../../hooks/useListLocation";
import { useAuth } from "../auth/AuthProvider";
import { useActionQueryFeedback } from "../resource-management/useActionQueryFeedback";
import { useDirectoryPageBounds } from "../resource-management/useDirectoryPageBounds";
import {
  Button,
  DataTable,
  IconButton,
  Loading,
  PageHeader,
  Pagination,
  Panel,
  Status,
  WorkspaceFrame,
} from "../../components/ui";
import { threadSchema } from "./types";
import { NewChatDialog } from "./NewChatDialog";
import "./chat-directory.css";

import { chatThreadPath } from "./chatPaths";
export function ChatListPage() {
  const { user } = useAuth();
  return <ChatListSession key={`${user?.tenant_id}:${user?.id}`} />;
}
function ChatListSession() {
  const { can } = useAuth();
  const location = useLocation();
  const source = `${location.pathname}${location.search}`;
  const [creating, setCreating] = useState(false);
  const { page, setPage, pageSize, setPageSize, pageSizeOptions } =
    useListPagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/agent-threads?offset=${page * pageSize}&limit=${pageSize}`,
          listSchema(threadSchema),
          { signal },
        ),
      [page, pageSize],
    ),
    { keepPreviousData: true },
  );
  const { readError, refresh } = useActionQueryFeedback(query);
  useDirectoryPageBounds({
    page,
    pageSize,
    total: query.data?.total,
    loading: query.loading,
    error: query.error,
    setPage,
  });
  return (
    <>
      <WorkspaceFrame
        label="聊天会话列表"
        header={
          <PageHeader
            title="Agent 对话"
            description="选择一段对话继续交流，或点击“新建聊天”选择已发布的助手。"
            actions={
              <>
                {can("execute") && (
                  <Button variant="primary" onClick={() => setCreating(true)}>
                    <Plus size={16} aria-hidden="true" />
                    新建聊天
                  </Button>
                )}
              </>
            }
          />
        }
        toolbar={
          <div className="toolbar">
            <IconButton
              label="刷新会话"
              onClick={refresh}
              disabled={query.loading}
            >
              <RefreshCw size={16} />
            </IconButton>
            <span className="spacer" />
            {query.data && (
              <span className="muted">{query.data.total} 个会话</span>
            )}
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
        <Panel className="directory-panel">
          <Loading {...query} error={readError} retry={refresh} />
          {!query.loading && !query.error && query.data?.total === 0 && (
            <div className="chat-directory-empty">
              <MessageSquare size={28} aria-hidden="true" />
              <h2>还没有聊天会话</h2>
              <p>点击“新建聊天”，选择一个已发布的 Agent 开始。</p>
            </div>
          )}
          {query.data && query.data.items.length > 0 && (
            <DataTable label="聊天会话" className="chat-directory-table">
              <thead>
                <tr>
                  <th>聊天会话</th>
                  <th>最近运行</th>
                  <th>创建时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {query.data.items.map((thread) => {
                  const path = withReturnTo(
                    chatThreadPath(thread.profile_id, thread.id),
                    source,
                  );
                  return (
                    <tr key={thread.id}>
                      <td>
                        <Link to={path} className="chat-directory-title">
                          <MessageSquare size={18} aria-hidden="true" />
                          <strong>{thread.title || "未命名聊天"}</strong>
                        </Link>
                        <p className="chat-directory-meta">
                          {thread.profile_name ?? "Agent"}
                          {thread.profile_revision
                            ? ` · r${thread.profile_revision}`
                            : ""}
                          <DebugOnly>
                            <span>会话 {thread.id.slice(0, 8)}</span>
                          </DebugOnly>
                        </p>
                      </td>
                      <td>
                        {thread.latest_run_status ? (
                          <Status value={thread.latest_run_status} />
                        ) : (
                          <span className="muted">
                            {thread.active_run_id ? "处理中" : "尚未开始"}
                          </span>
                        )}
                      </td>
                      <td>
                        {thread.created_at &&
                        !Number.isNaN(Date.parse(thread.created_at))
                          ? new Date(thread.created_at).toLocaleString("zh-CN")
                          : "—"}
                      </td>
                      <td>
                        <Link
                          className="ui-button ui-button--secondary"
                          to={path}
                          aria-label={`继续聊天 ${thread.title || thread.id}`}
                        >
                          继续聊天
                        </Link>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </DataTable>
          )}
        </Panel>
      </WorkspaceFrame>
      {creating && (
        <NewChatDialog source={source} onClose={() => setCreating(false)} />
      )}
    </>
  );
}
