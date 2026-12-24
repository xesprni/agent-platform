import { DiagnosticText } from "../../components/DebugMode";
/** 投递目标独立管理；Workflow 只引用目标 ID。 */
import { displayTime } from "../../components/date-time/displayTime";
import { useCallback, useState, type ReactNode } from "react";
import { Link, useParams } from "react-router-dom";
import { z } from "zod";
import { api, ApiError, errorMessage } from "../../api/client";
import { listSchema } from "../../api/contracts";
import {
  Button,
  Checkbox,
  ConfirmationDialog,
  DataTable,
  Drawer,
  EllipsisText,
  Field,
  Input,
  Loading,
  PageHeader,
  Pagination,
  Panel,
  RowActions,
  Status,
  WorkspaceFrame,
} from "../../components/ui";
import { Button as ActionButton } from "../../components/ui/button";
import { useRequest } from "../../hooks/useRequest";
import { useListPagination } from "../../hooks/usePagination";
import { useDirectoryPageBounds } from "../resource-management/useDirectoryPageBounds";
import { useAuth } from "../auth/AuthProvider";
import {
  destinationSchema,
  destinationKind,
  destinationTitles,
  destinationAddress,
  type Destination,
} from "./destinationContracts";
import "./deliveries.css";
class DestinationHistoryLabels {
  static readonly time = new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
  static readonly actions: Readonly<Record<string, string>> = {
    "delivery.destination.create": "创建目标",
    "delivery.destination.update": "更新配置",
    "delivery.destination.enable": "启用目标",
    "delivery.destination.disable": "停止目标",
    "delivery.destination.delete": "删除目标",
    "delivery.destination.restore": "恢复目标",
  };
}
export function DeliveryChannelsPage() {
  const { kind } = useParams(),
    auth = useAuth(),
    parsed = destinationKind.safeParse(kind);
  if (!auth.can("read")) return <p role="status">当前身份无投递读取权限。</p>;
  if (!parsed.success) return <p role="status">投递方式不存在。</p>;
  return (
    <Directory
      key={`${kind}:${auth.user?.id}:${auth.user?.tenant_id}`}
      kind={parsed.data}
    />
  );
}
type DestinationAction = "enabled" | "delete" | "restore";
interface DestinationOperation {
  row: Destination;
  action: DestinationAction;
}
/** 确认绑定目标和修订，文案只说明真实的新运行/历史投递影响。 */
function destinationOperationLabel(operation: DestinationOperation): string {
  return operation.action === "enabled"
    ? operation.row.enabled
      ? "停止"
      : "启用"
    : operation.action === "delete"
      ? "删除"
      : "恢复";
}
function destinationOperationDescription(
  operation: DestinationOperation,
): string {
  if (operation.action === "delete")
    return "删除后，目标将从默认列表隐藏，新运行不再向其投递。可通过显示已删除目标恢复，已有投递记录保留。";
  if (operation.action === "restore")
    return "恢复后目标保持停用，请在列表中按需启用。";
  return operation.row.enabled
    ? "停止后，新运行不再向此目标投递；已接受运行和待投递任务继续使用原配置。"
    : "启用后，新的 Workflow 运行可向此目标投递结果。";
}
function Directory({ kind }: { kind: z.infer<typeof destinationKind> }) {
  const { can } = useAuth(),
    manage = can("edit") && can("connections.manage");
  const [name, setName] = useState(""),
    [filter, setFilter] = useState(""),
    [deleted, setDeleted] = useState(false),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [pending, setPending] = useState<DestinationOperation | null>(null),
    [confirmation, setConfirmation] = useState<DestinationOperation | null>(
      null,
    ),
    [history, setHistory] = useState<Destination | null>(null);
  const { page, setPage, pageSize, setPageSize, pageSizeOptions } =
    useListPagination();
  const path = `/delivery-destinations?${new URLSearchParams({ kind, name: filter, show_deleted: String(deleted), limit: String(pageSize), offset: String(page * pageSize) })}`;
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(path, listSchema(destinationSchema), { signal }),
      [path],
    ),
    {
      keepPreviousData: true,
      previousDataKey: JSON.stringify([kind, filter, deleted]),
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
  const reconcile = async () => {
    if (!pending) return;
    setBusy(true);
    setError("");
    try {
      const current = await api.request(
        `/delivery-destinations/${pending.row.id}`,
        destinationSchema,
      );
      const matched =
        current.revision === pending.row.revision + 1 &&
        (pending.action === "enabled"
          ? current.enabled === !pending.row.enabled
          : pending.action === "delete"
            ? current.deleted_at !== null
            : current.deleted_at === null && !current.enabled);
      if (!matched)
        throw new Error(
          "尚未确认操作结果，请继续核对；不要重复提交。若其他人已修改，请刷新目录查看。",
        );
      setPending(null);
      query.reload();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };
  const mutate = async (row: Destination, action: DestinationAction) => {
    if (!manage) throw new Error("当前身份无投递目标管理权限。");
    if (busy || pending)
      throw new Error("请先核对上次操作结果，再执行新的操作。");
    setBusy(true);
    setError("");
    try {
      await api.request(
        `/delivery-destinations/${row.id}/${action}`,
        destinationSchema,
        {
          method: "POST",
          body: {
            expected_revision: row.revision,
            ...(action === "enabled" ? { enabled: !row.enabled } : {}),
          },
        },
      );
      query.reload();
    } catch (e) {
      setError(errorMessage(e));
      if (!(e instanceof ApiError && e.status < 500)) {
        // 结果未知时退出确认，后续只允许核对原操作，禁止弹窗重复提交。
        setPending({ row, action });
        setConfirmation(null);
      }
      throw new Error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <WorkspaceFrame
      label={`${destinationTitles[kind]}工作区`}
      header={
        <PageHeader
          title={
            kind === "kafka"
              ? "Kafka Producer Management"
              : destinationTitles[kind]
          }
          description={
            kind === "http"
              ? "维护结果回调目标及连接、认证配置，用于 Skill、Workflow 等执行完成后，通过 HTTP API 向目标发送结果或通知。"
              : kind === "websocket"
                ? "维护 Skill、Workflow 等执行完成后的结果推送目标，通过 WebSocket 向目标发送结果或通知。"
                : "独立配置外部连接、认证及投递参数，供 Workflow 选择引用。"
          }
          actions={
            <>
              {manage && (
                <Link
                  className="ui-button ui-button--primary"
                  to={`/delivery-channels/${kind}/new`}
                >
                  新建投递目标
                </Link>
              )}
              <Button onClick={query.reload}>刷新</Button>
            </>
          }
        />
      }
      toolbar={
        <form
          className="toolbar list-filters"
          onSubmit={(e) => {
            e.preventDefault();
            setFilter(name);
            setPage(0);
          }}
        >
          <Field label="目标名称">
            <Input value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Button type="submit">搜索</Button>
          <Checkbox
            label="显示已删除目标"
            checked={deleted}
            onChange={(e) => {
              setDeleted(e.target.checked);
              setPage(0);
            }}
          />
        </form>
      }
      footer={
        query.data && (
          <Pagination
            page={page}
            pageSize={pageSize}
            pageSizeOptions={pageSizeOptions}
            total={query.data.total}
            onChange={setPage}
            onPageSizeChange={setPageSize}
          />
        )
      }
    >
      <Panel className="directory-panel">
        <p className="muted">
          配置更新用于新接受的运行；已接受运行和待投递任务继续使用原配置。停用或删除后，新运行不再向此目标投递。
        </p>
        {error && (
          <p role="alert">
            <DiagnosticText value={error} />
          </p>
        )}
        {pending && (
          <Button disabled={busy} onClick={() => void reconcile()}>
            核对操作结果
          </Button>
        )}
        <DataTable
          label="独立投递目标列表"
          className="delivery-channels-table"
          fixedColumns="both"
        >
          <colgroup>
            <col />
            <col />
            <col />
            <col />
            <col />
            <col />
            <col />
          </colgroup>
          <thead>
            <tr>
              <th>目标名称</th>
              <th>连接地址 / Topic</th>
              <th>说明</th>
              <th>状态</th>
              <th>配置版本</th>
              <th>创建时间</th>
              <th className="row-actions-column">操作</th>
            </tr>
          </thead>
          <tbody>
            {query.data?.items.map((row) => (
              <tr key={row.id}>
                <td>
                  <EllipsisText text={row.name} />
                </td>
                <td>
                  <EllipsisText text={destinationAddress(row)} />
                </td>
                <td>
                  <EllipsisText text={row.description || "—"} />
                </td>
                <td>
                  <Status
                    value={
                      row.deleted_at
                        ? "DELETED"
                        : row.enabled
                          ? "ENABLED"
                          : "DISABLED"
                    }
                    label={
                      row.deleted_at
                        ? "已删除"
                        : row.enabled
                          ? "已启用"
                          : "已停用"
                    }
                    tone={
                      row.deleted_at
                        ? "neutral"
                        : row.enabled
                          ? "success"
                          : "warning"
                    }
                  />
                </td>
                <td>
                  <EllipsisText text={`v${row.active_version}`} />
                </td>
                <td>
                  <EllipsisText text={displayTime(row.created_at, "local")} />
                </td>
                <td className="row-actions-column">
                  <RowActions>
                    {manage && !row.deleted_at && (
                      <>
                        <DestinationActionLink
                          to={`/delivery-channels/${kind}/${row.id}/edit`}
                        >
                          编辑
                        </DestinationActionLink>
                        <Button
                          disabled={busy || !!pending}
                          className={`delivery-target-action delivery-target-action--${row.enabled ? "warning" : "success"}`}
                          onClick={() =>
                            setConfirmation({ row, action: "enabled" })
                          }
                        >
                          {row.enabled ? "停止" : "启用"}
                        </Button>
                        <Button
                          disabled={busy || !!pending}
                          className="delivery-target-action delivery-target-action--danger"
                          onClick={() =>
                            setConfirmation({ row, action: "delete" })
                          }
                        >
                          删除
                        </Button>
                      </>
                    )}
                    {manage && row.deleted_at && (
                      <Button
                        disabled={busy || !!pending}
                        className="delivery-target-action delivery-target-action--success"
                        onClick={() =>
                          setConfirmation({ row, action: "restore" })
                        }
                      >
                        恢复
                      </Button>
                    )}
                    <Button
                      className="delivery-target-action"
                      onClick={() => setHistory(row)}
                    >
                      操作日志
                    </Button>
                    <DestinationActionLink
                      to={`/deliveries?kind=${kind}&destination_id=${row.id}`}
                    >
                      投递记录
                    </DestinationActionLink>
                  </RowActions>
                </td>
              </tr>
            ))}
          </tbody>
        </DataTable>
        <Loading
          {...query}
          empty={!query.data?.items.length}
          retry={query.reload}
        />
      </Panel>
      {confirmation && (
        <ConfirmationDialog
          open
          contextKey={`${confirmation.row.id}:${confirmation.row.revision}:${confirmation.action}:${manage}`}
          title={`确认${destinationOperationLabel(confirmation)}投递目标`}
          description={`目标：${confirmation.row.name}`}
          confirmLabel={`确认${destinationOperationLabel(confirmation)}`}
          confirmDisabled={!manage || !!pending}
          tone={confirmation.action === "delete" ? "danger" : "primary"}
          onConfirm={() => mutate(confirmation.row, confirmation.action)}
          onClose={() => setConfirmation(null)}
        >
          <p>{destinationOperationDescription(confirmation)}</p>
        </ConfirmationDialog>
      )}
      {history && (
        <DestinationHistory
          key={history.id}
          row={history}
          close={() => setHistory(null)}
        />
      )}
    </WorkspaceFrame>
  );
}
/** 导航和命令操作复用同一 Button 源组件，保持边框、间距和焦点样式一致。 */
function DestinationActionLink({
  to,
  children,
}: {
  to: string;
  children: ReactNode;
}) {
  return (
    <ActionButton
      asChild
      variant="outline"
      size="sm"
      className="ui-button ui-button--secondary ui-button--small delivery-target-action delivery-target-action--info"
    >
      <Link to={to}>{children}</Link>
    </ActionButton>
  );
}
function DestinationHistory({
  row,
  close,
}: {
  row: Destination;
  close: () => void;
}) {
  const [page, setPage] = useState(0);
  const path = `/delivery-destinations/${row.id}/history?limit=25&offset=${page * 25}`;
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          path,
          listSchema(
            z.object({
              id: z.string(),
              actor: z.string().nullable(),
              action: z.string(),
              created_at: z.string(),
              payload: z.record(z.string(), z.unknown()),
            }),
          ),
          { signal },
        ),
      [path],
    ),
  );
  return (
    <Drawer
      open
      placement="right"
      size="medium"
      title="操作日志"
      description={row.name}
      onClose={close}
      contextKey={row.id}
    >
      <div className="destination-history">
        <div className="destination-history__summary">
          <span>按时间倒序 · 最新在前</span>
          <span>共 {query.data?.total ?? "—"} 条</span>
        </div>
        <div className="destination-history__columns" aria-hidden="true">
          <span>操作人</span>
          <span>操作</span>
          <span>信息</span>
        </div>
        <ol
          className="destination-history__timeline"
          aria-label="投递目标操作时间线"
        >
          {query.data?.items.map((item) => (
            <li key={item.id}>
              <time dateTime={item.created_at}>
                {DestinationHistoryLabels.time.format(
                  new Date(item.created_at),
                )}
              </time>
              <dl className="destination-history__entry">
                <div>
                  <dt className="sr-only">操作人</dt>
                  <dd>{item.actor ?? "历史账号"}</dd>
                </div>
                <div>
                  <dt className="sr-only">操作</dt>
                  <dd>
                    {DestinationHistoryLabels.actions[item.action] ??
                      "目标操作"}
                  </dd>
                </div>
                <div>
                  <dt className="sr-only">信息</dt>
                  <dd>
                    {item.payload.version
                      ? `配置版本 v${String(item.payload.version)}`
                      : item.payload.revision
                        ? `操作修订 ${String(item.payload.revision)}`
                        : "—"}
                  </dd>
                </div>
              </dl>
            </li>
          ))}
        </ol>
        <Loading
          {...query}
          empty={query.data?.total === 0}
          retry={query.reload}
        />
        <div className="destination-history__pagination">
          <Button
            disabled={!page || query.loading}
            onClick={() => setPage(page - 1)}
          >
            上一页
          </Button>
          <span>第 {page + 1} 页</span>
          <Button
            disabled={
              query.loading ||
              !query.data ||
              (page + 1) * 25 >= query.data.total
            }
            onClick={() => setPage(page + 1)}
          >
            下一页
          </Button>
        </div>
      </div>
    </Drawer>
  );
}
