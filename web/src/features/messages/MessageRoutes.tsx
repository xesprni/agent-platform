import { DiagnosticText } from "../../components/DebugMode";
/** 策略分支分别阅读与恢复；打开一个分支才加载其尝试和操作记录。 */
import { OverlayPresence } from "../../components/overlay/OverlayPresence";
import { useCallback, useState } from "react";
import { Link } from "react-router-dom";
import { History, Repeat2, RotateCcw } from "lucide-react";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import {
  ActionMenu,
  Button,
  DataTable,
  Drawer,
  Loading,
  MetadataList,
  Pagination,
  RowActions,
  Status,
  Tabs,
} from "../../components/ui";
import { usePagination } from "../../hooks/usePagination";
import { useRequest } from "../../hooks/useRequest";
import { withReturnTo } from "../../hooks/useListLocation";
import { useAuth } from "../auth/AuthProvider";
import {
  canRetryMessage,
  type KafkaMessage,
  type MessageRoute,
  messageRouteSchema,
  messageTime,
} from "./contracts";
import { MessageAction, type MessageActionKind } from "./MessageAction";
import { MessageRecords } from "./MessageEvidence";
import { MessageStatus } from "./MessageStatus";

export function MessageRoutes({
  message,
  source,
  reloadMessage,
}: {
  message: KafkaMessage;
  source: string;
  reloadMessage: () => Promise<void>;
}) {
  const auth = useAuth();
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const [selected, setSelected] = useState<MessageRoute>();
  const [action, setAction] = useState<{
    route: MessageRoute;
    kind: MessageActionKind;
  }>();
  const query = useRequest(
    useCallback(
      async (signal: AbortSignal) => {
        const result = await api.request(
          `/kafka/messages/${encodeURIComponent(message.id)}/routes?limit=${pageSize}&offset=${page * pageSize}`,
          listSchema(messageRouteSchema),
          { signal },
        );
        if (result.items.some((route) => route.message_id !== message.id))
          throw new Error("策略处理记录与当前消息不一致。");
        return result;
      },
      [message.id, page, pageSize],
    ),
  );
  const reload = async () => {
    await query.reloadAsync();
    await reloadMessage();
  };
  const canAct = auth.can("execute") && auth.can("data.read");
  return (
    <>
      <p className="message-cell-secondary">
        同一份原文分别提交各策略。已接受表示产生运行，运行结果请查看对应证据。
      </p>
      <Loading
        {...query}
        empty={!query.data?.items.length}
        retry={query.reload}
      />
      {Boolean(query.data?.items.length) && (
        <DataTable label="消息策略处理" fixedColumns="both">
          <thead>
            <tr>
              <th>策略 / 触发器</th>
              <th>提交状态</th>
              <th>尝试 / 时间</th>
              <th className="message-actions-column">证据与操作</th>
            </tr>
          </thead>
          <tbody>
            {query.data?.items.map((route) => (
              <tr key={route.id}>
                <td>
                  <Link
                    to={withReturnTo(
                      `/policies/${encodeURIComponent(route.policy_id)}`,
                      source,
                    )}
                  >
                    {route.policy_name}
                  </Link>
                  <small className="message-cell-secondary">
                    <Link
                      to={withReturnTo(
                        `/kafka-triggers/${encodeURIComponent(route.trigger_id)}`,
                        source,
                      )}
                    >
                      {route.trigger_name}
                    </Link>{" "}
                    · r{route.trigger_revision}
                  </small>
                  <div className="message-route-mobile-summary">
                    <span>
                      提交：
                      <MessageStatus value={route.status} />
                    </span>
                    {route.run_status && (
                      <span>
                        运行：
                        <Status value={route.run_status} />
                      </span>
                    )}
                    {route.error_code && (
                      <small>
                        错误：
                        <DiagnosticText value={route.error_code} />
                      </small>
                    )}
                  </div>
                </td>
                <td>
                  <MessageStatus value={route.status} />
                  {route.error_code && (
                    <small className="message-cell-secondary">
                      <DiagnosticText value={route.error_code} />
                    </small>
                  )}
                  {route.run_status && (
                    <small className="message-cell-secondary">
                      运行：
                      <Status value={route.run_status} />
                    </small>
                  )}
                </td>
                <td>
                  {route.submit_attempts} 次
                  <small className="message-cell-secondary">
                    {messageTime(route.updated_at)}
                  </small>
                </td>
                <td className="message-actions-column">
                  <RowActions>
                    {route.run_id && (
                      <Link
                        to={withReturnTo(
                          `/runs/${encodeURIComponent(route.run_id)}`,
                          source,
                        )}
                      >
                        运行证据
                      </Link>
                    )}
                    {auth.can("data.read") && (
                      <Button
                        variant="quiet"
                        onClick={() => setSelected(route)}
                      >
                        查看记录
                      </Button>
                    )}
                    {canAct && (
                      <RouteRecoveryMenu
                        route={route}
                        message={message}
                        onAction={(kind) => setAction({ route, kind })}
                      />
                    )}
                  </RowActions>
                </td>
              </tr>
            ))}
          </tbody>
        </DataTable>
      )}
      {query.data && (
        <Pagination
          page={page}
          pageSize={pageSize}
          onPageSizeChange={setPageSize}
          total={query.data.total}
          onChange={setPage}
        />
      )}
      {auth.can("data.read") && (
        <OverlayPresence>
          {selected && (
            <RouteEvidence
              key={selected.id}
              route={selected}
              messageId={message.id}
              source={source}
              onClose={() => setSelected(undefined)}
            />
          )}
        </OverlayPresence>
      )}
      {canAct && (
        <OverlayPresence>
          {action && (
            <MessageAction
              key={`${action.route.id}:${action.kind}`}
              message={message}
              route={action.route}
              action={action.kind}
              source={source}
              reload={reload}
              onClose={() => setAction(undefined)}
            />
          )}
        </OverlayPresence>
      )}
    </>
  );
}
function RouteRecoveryMenu({
  route,
  message,
  onAction,
}: {
  route: MessageRoute;
  message: KafkaMessage;
  onAction: (action: MessageActionKind) => void;
}) {
  const retryable = canRetryMessage({
    status: route.status,
    error_code: route.error_code,
    storage_status: message.storage_status,
  });
  return (
    <ActionMenu
      label={`${route.policy_name}恢复操作`}
      contextLabel={`${route.policy_name} · ${route.trigger_name}`}
      items={[
        {
          id: "retry",
          label: "重试提交",
          icon: <RotateCcw size={14} />,
          disabled: !retryable,
          description: retryable
            ? undefined
            : "仅待提交或自动提交预算耗尽的分支可重试。",
          onSelect: () => onAction("retry"),
        },
        {
          id: "reprocess",
          label: "重新处理",
          icon: <Repeat2 size={14} />,
          disabled: !route.run_id || message.storage_status !== "AVAILABLE",
          description:
            !route.run_id || message.storage_status !== "AVAILABLE"
              ? "需要此策略的源运行和已保存原文。"
              : undefined,
          onSelect: () => onAction("reprocess"),
        },
        {
          id: "replay",
          label: "快照回放",
          icon: <History size={14} />,
          disabled: !route.run_id,
          description: route.run_id ? undefined : "需要此策略的关联运行。",
          onSelect: () => onAction("replay"),
        },
      ]}
    />
  );
}
function RouteEvidence({
  route,
  messageId,
  source,
  onClose,
}: {
  route: MessageRoute;
  messageId: string;
  source: string;
  onClose: () => void;
}) {
  const [view, setView] = useState<"attempts" | "operations">("attempts");
  return (
    <Drawer
      open
      title={`${route.policy_name}处理记录`}
      description={`${route.trigger_name} r${route.trigger_revision}`}
      size="large"
      onClose={onClose}
      contextKey={`${messageId}:${route.id}`}
    >
      <MetadataList
        items={[
          { label: "状态", value: <MessageStatus value={route.status} /> },
          {
            label: "固定策略版本",
            value: route.policy_version
              ? `v${route.policy_version}`
              : "尚未接受运行",
          },
          { label: "下次提交", value: messageTime(route.next_attempt_at) },
        ]}
      />
      <Tabs
        label="策略处理证据"
        value={view}
        items={[
          { value: "attempts", label: "提交尝试" },
          { value: "operations", label: "执行与操作" },
        ]}
        onChange={(value) =>
          setView(value === "operations" ? "operations" : "attempts")
        }
      />
      <MessageRecords
        key={view}
        messageId={messageId}
        routeId={route.id}
        section={view}
        source={source}
      />
    </Drawer>
  );
}
