/** 二级任务只装配权限、路由与读取，表单和操作由专用组件维护。 */
import { useCallback, useEffect, useState } from "react";
import {
  Link,
  useLocation,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { RefreshCw } from "lucide-react";
import {
  IconButton,
  JsonDetails,
  Loading,
  MetadataList,
  Panel,
  Tabs,
  TaskPage,
} from "../../components/ui";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import { useReturnTo, withReturnTo } from "../../hooks/useListLocation";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { triggerApi } from "./api";
import { TriggerEditor } from "./TriggerEditor";
import { TriggerHistory } from "./TriggerHistory";
import { TriggerStateToggle } from "./TriggerStateToggle";
import { TopicConnectionSummary } from "./TopicConnectionSummary";
import { type KafkaTrigger, TriggerPresentation } from "./types";
import "./triggers.css";

export function TriggerCreatePage() {
  return <TriggerRoute mode="create" />;
}
export function TriggerDetailPage() {
  return <TriggerRoute mode="detail" />;
}
export function TriggerEditPage() {
  return <TriggerRoute mode="edit" />;
}
function TriggerRoute({ mode }: { mode: "create" | "detail" | "edit" }) {
  const auth = useAuth();
  const { id = "" } = useParams();
  const backTo = useReturnTo("/kafka-triggers");
  const allowed =
    auth.can("read") &&
    (mode === "detail" || auth.can("edit")) &&
    (mode !== "create" || auth.can("execute"));
  if (!allowed)
    return (
      <TaskPage title="Kafka 消费触发器" backTo={backTo}>
        <p role="status">
          当前身份无{mode === "detail" ? "读取" : "保存"}
          触发器的权限。创建与启用需要执行权限。
        </p>
      </TaskPage>
    );
  const key = `${auth.user?.tenant_id}:${auth.user?.id}:${id}:${mode}:${auth.can("execute")}`;
  return mode === "create" ? (
    <TriggerTask key={key} backTo={backTo} />
  ) : (
    <LoadedTrigger
      key={key}
      id={id}
      backTo={backTo}
      editing={mode === "edit"}
    />
  );
}
function LoadedTrigger({
  id,
  backTo,
  editing,
}: {
  id: string;
  backTo: string;
  editing: boolean;
}) {
  const query = useRequest(
    useCallback((signal: AbortSignal) => triggerApi.get(id, signal), [id]),
  );
  if (!query.data)
    return (
      <TaskPage title="Kafka 消费触发器" backTo={backTo}>
        <Loading {...query} retry={query.reload} />
      </TaskPage>
    );
  return editing ? (
    <TriggerTask
      key={`${id}:${query.data.revision}`}
      editing={query.data}
      backTo={backTo}
    />
  ) : (
    <TriggerOverview
      trigger={query.data}
      reload={query.reloadAsync}
      backTo={backTo}
    />
  );
}
function TriggerTask({
  editing,
  backTo,
}: {
  editing?: KafkaTrigger;
  backTo: string;
}) {
  const { can } = useAuth();
  const navigate = useNavigate();
  const [dirty, setDirty] = useState(false);
  const [destination, setDestination] = useState("");
  useEffect(() => {
    if (destination && !dirty) navigate(destination, { replace: true });
  }, [destination, dirty, navigate]);
  const completed = useCallback(
    (id: string) => {
      setDirty(false);
      setDestination(
        withReturnTo(`/kafka-triggers/${encodeURIComponent(id)}`, backTo),
      );
    },
    [backTo],
  );
  return (
    <>
      <UnsavedChangesGuard
        dirty={dirty}
        resourceKey={`kafka-trigger:${editing?.id ?? "new"}:${editing?.revision ?? 0}`}
        resourceName={editing?.name ?? "新触发器"}
      />
      <TriggerEditor
        editing={editing}
        canEnable={can("execute")}
        onDirtyChange={setDirty}
        onComplete={completed}
        renderLayout={({ footer, children }) => (
          <TaskPage
            title={editing ? `编辑 ${editing.name}` : "创建 Kafka 消费触发器"}
            description="先配置 Topic 连接，再按消息规则路由到不同 Workflow；支持消息结构校验与样例调试。"
            layout="workspace"
            backTo={backTo}
            footer={footer}
          >
            {children}
          </TaskPage>
        )}
      />
    </>
  );
}
function TriggerOverview({
  trigger,
  reload,
  backTo,
}: {
  trigger: KafkaTrigger;
  reload: () => Promise<void>;
  backTo: string;
}) {
  const { can } = useAuth();
  const location = useLocation();
  const [search, setSearch] = useSearchParams();
  const source = `${location.pathname}${location.search}`;
  const views = [
    { value: "overview", label: "触发配置" },
    { value: "subscription", label: "Topic连接信息" },
    { value: "history", label: "配置历史" },
  ];
  const view =
    views.find((item) => item.value === search.get("view"))?.value ??
    "overview";
  return (
    <TaskPage
      title={trigger.name}
      description={`Kafka 消费触发器 r${trigger.revision}`}
      backTo={backTo}
      layout="workspace"
      actions={
        <>
          {can("edit") && (
            <Link
              className="ui-button ui-header-action"
              to={withReturnTo(
                `/kafka-triggers/${encodeURIComponent(trigger.id)}/edit`,
                source,
              )}
            >
              编辑配置
            </Link>
          )}
          <IconButton
            label="刷新触发器"
            onClick={() => void reload().catch(() => undefined)}
          >
            <RefreshCw size={16} />
          </IconButton>
        </>
      }
      navigation={
        <Tabs
          label="触发器详情"
          value={view}
          items={views}
          onChange={(value) => {
            const next = new URLSearchParams(search);
            next.set("view", value);
            setSearch(next);
          }}
        />
      }
    >
      <Panel>
        {view === "overview" && (
          <>
            <MetadataList
              items={[
                { label: "Topic", value: trigger.topic },
                { label: "连接修订", value: `r${trigger.connection_revision}` },
                {
                  label: "关联 Workflow",
                  value: (
                    <Link
                      to={withReturnTo(
                        `/policies/${encodeURIComponent(trigger.policy_id)}`,
                        source,
                      )}
                    >
                      {trigger.policy_name}
                    </Link>
                  ),
                },
                { label: "业务场景", value: trigger.scenario },
                {
                  label: "首次起点",
                  value:
                    TriggerPresentation.initialPositions[
                      trigger.initial_position
                    ],
                },
                {
                  label: "版本策略",
                  value: "每个处理分支首次接受运行时固定当前已发布版本",
                },
              ]}
            />
            {trigger.message_schema ? (
              <JsonDetails
                title="消息 Schema · 执行前校验"
                value={trigger.message_schema}
              />
            ) : (
              <p className="muted">未声明消息 Schema；沿用标准评估请求协议。</p>
            )}
            <TriggerStateToggle
              key={`${trigger.id}:${trigger.revision}`}
              trigger={trigger}
              canEdit={can("edit")}
              canExecute={can("execute")}
              reload={reload}
            />
            <p className="kafka-trigger-note">
              启停只影响新的接入匹配；已保存的 Workflow
              运行和证据继续保留。配置启用不代表消费者已经运行。
            </p>
            <Link
              className="ui-button"
              to={withReturnTo(
                `/messages?trigger_id=${encodeURIComponent(trigger.id)}`,
                source,
              )}
            >
              查看此触发器消息
            </Link>
          </>
        )}
        {view === "subscription" && (
          <TopicConnectionSummary subscriptionId={trigger.subscription_id} />
        )}
        {view === "history" && <TriggerHistory triggerId={trigger.id} />}
      </Panel>
    </TaskPage>
  );
}
