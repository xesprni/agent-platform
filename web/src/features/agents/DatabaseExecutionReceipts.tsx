import { Reference } from "../../components/DebugMode";
/** Agent/运行页共用只读回执目录；只在活动入口读取，详情按明确执行编号独立展示。 */
import { useCallback, useState } from "react";
import { RefreshCw } from "lucide-react";
import {
  Drawer,
  Button,
  DataTable,
  EmptyState,
  IconButton,
  Loading,
  Pagination,
  RowActions,
} from "../../components/ui";
import { useOverlayActivity } from "../../components/overlay/ModalSurface";
import { useRequest } from "../../hooks/useRequest";
import { usePagination } from "../../hooks/usePagination";
import { useAuth } from "../auth/AuthProvider";
import { databaseReceiptApi } from "./databaseReceiptApi";
import { DatabaseExecutionReceiptDetail } from "./DatabaseExecutionReceiptDetail";
import {
  ReceiptCompletionStatus,
  ReceiptRecordStatus,
} from "./databaseReceiptDisplay";
import "./database-receipts.css";

interface DatabaseExecutionReceiptsProps {
  /** 必须来自权威运行对象；读取权限为read+execute，与data.read无关。 */
  runId: string;
  /** 运行页直接显示目录；聊天保留一个辅助入口，不将表格放进输入动作栏。 */
  variant?: "inline" | "entry";
  /** 保留挂载的Tab必须传入当前活动性，失活时中止读取并关闭详情。 */
  active?: boolean;
}

/** 身份、运行与授权变化重建读取会话；纯视图切换仅保留页码，不保留旧事实。 */
export function DatabaseExecutionReceipts({
  runId,
  variant = "entry",
  active = true,
}: DatabaseExecutionReceiptsProps) {
  const { can, user } = useAuth();
  const overlayActive = useOverlayActivity();
  if (!runId || !can("read") || !can("execute")) return null;
  return (
    <ReceiptSession
      key={`${user?.tenant_id}:${user?.id}:${runId}:${variant}`}
      runId={runId}
      variant={variant}
      active={active && overlayActive}
    />
  );
}

function ReceiptSession({
  runId,
  variant,
  active,
}: Required<DatabaseExecutionReceiptsProps>) {
  const [open, setOpen] = useState(false);
  const { page, setPage, pageSize, setPageSize } = usePagination();
  // 活动性控制请求子树，而非只隐藏DOM；useRequest在卸载时abort并丢弃迟到结果。
  const directory = active && (variant === "inline" || open) && (
    <ReceiptList
      runId={runId}
      page={page}
      pageSize={pageSize}
      onPageChange={setPage}
      onPageSizeChange={setPageSize}
    />
  );
  if (variant === "inline") return directory;
  return (
    <>
      <Button variant="quiet" onClick={() => setOpen(true)}>
        核验数据库执行回执
      </Button>
      <Drawer
        open={active && open}
        title="数据库执行回执核验"
        size="large"
        onClose={() => setOpen(false)}
      >
        {directory}
      </Drawer>
    </>
  );
}

function ReceiptList({
  runId,
  page,
  pageSize,
  onPageChange,
  onPageSizeChange,
}: {
  runId: string;
  page: number;
  pageSize: number;
  onPageChange: (page: number) => void;
  onPageSizeChange: (pageSize: number) => void;
}) {
  const [selectedId, setSelectedId] = useState("");
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        databaseReceiptApi.list({ runId, page, pageSize }, signal),
      [runId, page, pageSize],
    ),
  );
  return (
    <div className="form-stack database-receipt-list">
      <div className="toolbar database-receipt-list__toolbar">
        <p className="muted">
          只读取已记录事实。受理不等于完成，结果未知时请核对源端。
        </p>
        <span className="spacer" />
        <IconButton
          label="刷新回执目录"
          disabled={query.loading}
          onClick={query.reload}
        >
          <RefreshCw size={16} aria-hidden="true" />
        </IconButton>
      </div>
      <Loading {...query} retry={query.reload} />
      {query.data && !query.loading && !query.error && (
        <>
          {query.data.items.length ? (
            <DataTable label="数据库执行回执目录">
              <thead>
                <tr>
                  <th>执行编号 / 连接</th>
                  <th>平台记录状态</th>
                  <th>源端完成状态</th>
                  <th className="row-actions-column">操作</th>
                </tr>
              </thead>
              <tbody>
                {query.data.items.map((item) => (
                  <tr key={item.execution_id}>
                    <td>
                      <code>
                        <Reference value={item.execution_id} />
                      </code>
                      <small>
                        <Reference value={item.connection_id} /> · r
                        {item.connection_revision}
                      </small>
                    </td>
                    <td>
                      <ReceiptRecordStatus value={item.status} />
                    </td>
                    <td>
                      <ReceiptCompletionStatus value={item.completion_state} />
                    </td>
                    <td className="row-actions-column">
                      <RowActions>
                        <Button
                          variant="quiet"
                          className="database-receipt-list__detail-action"
                          onClick={() => setSelectedId(item.execution_id)}
                        >
                          读取回执详情
                        </Button>
                      </RowActions>
                    </td>
                  </tr>
                ))}
              </tbody>
            </DataTable>
          ) : (
            <EmptyState
              title="暂无数据库执行回执"
              description="当前运行尚无已持久化的数据库执行回执。"
            />
          )}
          <Pagination
            pageSize={pageSize}
            onPageSizeChange={onPageSizeChange}
            page={page}
            total={query.data.total}
            onChange={onPageChange}
          />
        </>
      )}
      <Drawer
        open={!!selectedId}
        title="数据库执行回执详情"
        description="取消、超时或断线不等于源端回滚；此处只读取，不重新执行SQL。"
        size="large"
        onClose={() => setSelectedId("")}
      >
        {selectedId && (
          <DatabaseExecutionReceiptDetail
            key={selectedId}
            runId={runId}
            executionId={selectedId}
          />
        )}
      </Drawer>
    </div>
  );
}
