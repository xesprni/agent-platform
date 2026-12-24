import { Reference, useDebugMode } from "../../components/DebugMode";
/** 消息详情只装配摘要、原文及恢复操作，保留原始消息与派生执行的区别。 */
import { OverlayPresence } from "../../components/overlay/OverlayPresence";
import { useCallback, useState } from "react";
import {
  Link,
  useLocation,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { RefreshCw, RotateCcw, Repeat2, History } from "lucide-react";
import { api } from "../../api/client";
import {
  ActionMenu,
  RowActions,
  IconButton,
  JsonDetails,
  Loading,
  MetadataList,
  Panel,
  Tabs,
  TaskPage,
} from "../../components/ui";
import { useReturnTo, withReturnTo } from "../../hooks/useListLocation";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import {
  messageSchema,
  MessagePresentation,
  messageTime,
  canRetryMessage,
} from "./contracts";
import { MessageAction, type MessageActionKind } from "./MessageAction";
import { MessagePayload, MessageRecords } from "./MessageEvidence";
import { MessageStatus } from "./MessageStatus";
import { MessageRoutes } from "./MessageRoutes";
import "./messages.css";

export function MessageDetail() {
  const { id = "" } = useParams();
  const auth = useAuth();
  if (!auth.can("read")) return <p role="status">当前身份无消息读取权限。</p>;
  return (
    <MessageDetailSession
      key={`${id}:${auth.user?.id}:${auth.user?.tenant_id}:${auth.can("data.read")}:${auth.can("execute")}`}
      messageId={id}
    />
  );
}
function MessageDetailSession({ messageId }: { messageId: string }) {
  const auth = useAuth();
  const backTo = useReturnTo("/kafka-triggers");
  const location = useLocation();
  const [search, setSearch] = useSearchParams();
  const [action, setAction] = useState<MessageActionKind>();
  const source = `${location.pathname}${location.search}`;
  const query = useRequest(
    useCallback(
      async (signal: AbortSignal) => {
        const result = await api.request(
          `/kafka/messages/${encodeURIComponent(messageId)}`,
          messageSchema,
          { signal },
        );
        if (result.id !== messageId) throw new Error("返回的消息身份不一致。");
        return result;
      },
      [messageId],
    ),
  );
  const item = query.data;
  const managed = item?.routing_mode === "TRIGGER";
  const { enabled } = useDebugMode();
  const views = [
    { value: "summary", label: "消息概览" },
    ...(managed
      ? [{ value: "routes", label: "各策略处理" }]
      : [
          { value: "operations", label: "执行与操作" },
          { value: "attempts", label: "提交尝试" },
        ]),
    ...(enabled ? [{ value: "payload", label: "原始消息" }] : []),
  ];
  const view =
    views.find((entry) => entry.value === search.get("view"))?.value ??
    "summary";
  const canAct = auth.can("execute") && auth.can("data.read");
  return (
    <TaskPage
      title="Kafka 消息详情"
      description={
        item
          ? `${item.topic} · 分区 ${item.partition} · offset ${item.offset}`
          : messageId
      }
      backTo={backTo}
      layout="workspace"
      actions={
        <IconButton label="刷新消息状态" onClick={query.reload}>
          <RefreshCw size={16} />
        </IconButton>
      }
      navigation={
        <Tabs
          label="消息详情视图"
          value={view}
          items={views}
          onChange={(value) => {
            const next = new URLSearchParams(search);
            next.set("view", value);
            setSearch(next);
          }}
        />
      }
      toolbar={
        item && (
          <div className="message-detail-toolbar">
            <MessageStatus value={item.status} />
            {canAct && !managed && (
              <RowActions>
                <ActionMenu
                  label="消息恢复操作"
                  contextLabel={`${item.topic} · ${item.partition}:${item.offset}`}
                  items={[
                    {
                      id: "retry",
                      label: "重试提交",
                      icon: <RotateCcw size={14} />,
                      disabled: !canRetryMessage(item),
                      description: canRetryMessage(item)
                        ? undefined
                        : "仅尚未接受或自动提交预算耗尽的消息可重试。",
                      onSelect: () => setAction("retry"),
                    },
                    {
                      id: "reprocess",
                      label: "重新处理",
                      icon: <Repeat2 size={14} />,
                      disabled:
                        !item.run_id || item.storage_status !== "AVAILABLE",
                      description:
                        !item.run_id || item.storage_status !== "AVAILABLE"
                          ? "需要原始运行和已保存原文。"
                          : undefined,
                      onSelect: () => setAction("reprocess"),
                    },
                    {
                      id: "replay",
                      label: "快照回放",
                      icon: <History size={14} />,
                      disabled: !item.run_id,
                      description: item.run_id
                        ? undefined
                        : "需要可关联的历史运行。",
                      onSelect: () => setAction("replay"),
                    },
                  ]}
                />
              </RowActions>
            )}
          </div>
        )
      }
    >
      <div className="message-detail">
        <Loading {...query} retry={query.reload} />
        {item && (
          <>
            {view === "summary" && (
              <Panel title="接收与处理事实">
                <MetadataList
                  items={[
                    {
                      label: "处理状态",
                      value: <MessageStatus value={item.status} />,
                    },
                    {
                      label: "策略",
                      value: managed ? (
                        `${item.route_count} 个策略，按触发器分别处理`
                      ) : item.policy_id ? (
                        <Link
                          to={`/policies/${encodeURIComponent(item.policy_id)}`}
                        >
                          <Reference
                            value={item.policy_name ?? item.policy_id}
                          />
                        </Link>
                      ) : (
                        "未归类"
                      ),
                    },
                    {
                      label: "业务场景",
                      value: managed
                        ? "由各触发器的目标策略固定"
                        : item.scenario,
                    },
                    { label: "来源", value: item.source_id },
                    { label: "接收时间", value: messageTime(item.created_at) },
                    {
                      label: "首次运行",
                      value: managed ? (
                        <Link
                          to={`${location.pathname}?${new URLSearchParams({ ...Object.fromEntries(search), view: "routes" })}`}
                        >
                          按策略查看运行证据
                        </Link>
                      ) : item.run_id ? (
                        <Link
                          to={withReturnTo(
                            `/runs/${encodeURIComponent(item.run_id)}`,
                            source,
                          )}
                        >
                          查看运行证据
                        </Link>
                      ) : (
                        "尚未产生运行"
                      ),
                    },
                    {
                      label: "原文状态",
                      value:
                        MessagePresentation.storage[item.storage_status] ??
                        item.storage_status,
                    },
                    {
                      label: "原文大小",
                      value:
                        item.payload_size === null
                          ? "历史未记录"
                          : `${item.payload_size} 字节`,
                    },
                    {
                      label: managed ? "策略处理进度" : "提交次数",
                      value: managed
                        ? `已接受 ${item.accepted_routes} · 待提交 ${item.pending_routes} · 拒绝 ${item.rejected_routes}`
                        : item.submit_attempts,
                    },
                    {
                      label: "最近错误",
                      value: item.error_code
                        ? enabled
                          ? item.error_code
                          : "处理未完成，请检查任务状态"
                        : "无",
                    },
                    {
                      label: "下次提交时间",
                      value: messageTime(item.next_attempt_at),
                    },
                  ]}
                />
                <JsonDetails title="完整消息元数据" value={item} />
              </Panel>
            )}
            {view !== "summary" &&
              view !== "routes" &&
              !auth.can("data.read") && (
                <p role="status">
                  当前身份无原文及消息操作证据读取权限，消息摘要仍可查看。
                </p>
              )}
            {auth.can("data.read") && view === "payload" && (
              <Panel title="原始消息">
                <MessagePayload key={messageId} messageId={messageId} />
              </Panel>
            )}
            {managed && view === "routes" && (
              <Panel title="各策略处理">
                <MessageRoutes
                  key={messageId}
                  message={item}
                  source={source}
                  reloadMessage={query.reloadAsync}
                />
              </Panel>
            )}
            {auth.can("data.read") &&
              !managed &&
              (view === "operations" || view === "attempts") && (
                <Panel
                  title={
                    view === "operations"
                      ? "关联执行与操作回执"
                      : "提交阶段尝试"
                  }
                >
                  <MessageRecords
                    key={`${messageId}:${view}:${item.updated_at}`}
                    messageId={messageId}
                    section={view}
                    source={source}
                  />
                </Panel>
              )}
            {canAct && !managed && (
              <OverlayPresence>
                {action && (
                  <MessageAction
                    key={`${messageId}:${action}`}
                    message={item}
                    action={action}
                    source={source}
                    reload={query.reloadAsync}
                    onClose={() => setAction(undefined)}
                  />
                )}
              </OverlayPresence>
            )}
          </>
        )}
      </div>
    </TaskPage>
  );
}
