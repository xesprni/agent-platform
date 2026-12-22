/** 来源、Topic 与策略作为紧凑表单保存；现有订阅固定修订和位置不能被草稿重置。 */
import { useCallback, useEffect, useId, useRef, useState } from "react";
import type { ReactNode } from "react";
import {
  Button,
  Feedback,
  Loading,
  Panel,
  Toggle,
  Tabs,
} from "../../components/ui";
import { RouteBindingEditor } from "./RouteBindingEditor";
import { MessageRoutingDebug } from "./MessageRoutingDebug";
import type { RouteDraft } from "./routingContracts";
import { MessageSchemaEditor } from "./MessageSchemaEditor";
import { TopicConnectionFields } from "./TopicConnectionFields";
import { triggerApi } from "./api";
import { useRequest } from "../../hooks/useRequest";
import {
  initialKafkaConnection,
  kafkaConnectionInput,
  kafkaConnectionErrors,
  type TopicSource,
} from "./directTopicContracts";
import { initialTriggerDraft, triggerDraftErrors } from "./triggerForm";
import type { KafkaTrigger } from "./types";
import { useDirectTopicSave } from "./useDirectTopicSave";

interface Props {
  editing?: KafkaTrigger;
  canEnable: boolean;
  onDirtyChange: (dirty: boolean) => void;
  onComplete: (id: string) => void;
  renderLayout: (parts: {
    children: ReactNode;
    footer: ReactNode;
  }) => ReactNode;
}
export function TriggerEditor(props: Props) {
  const id = props.editing?.subscription_id;
  const source = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        id ? triggerApi.topicSource(id, signal) : Promise.resolve(null),
      [id],
    ),
  );
  if (props.editing && !source.data)
    return <Loading {...source} retry={source.reload} />;
  return <TopicTriggerEditor {...props} source={source.data ?? undefined} />;
}
function TopicTriggerEditor({
  editing,
  canEnable,
  onDirtyChange,
  onComplete,
  renderLayout,
  source,
}: Props & { source?: TopicSource }) {
  const [draft, setDraft] = useState(() => initialTriggerDraft(editing));
  const initial = useRef(JSON.stringify(draft));
  const [connection, setConnection] = useState(() =>
    initialKafkaConnection(source),
  );
  const initialConnection = useRef(JSON.stringify(connection));
  const [attempted, setAttempted] = useState(false);
  const [tab, setTab] = useState<"topic" | "routes" | "debug">("topic");
  const [extraRoutes, setExtraRoutes] = useState<RouteDraft[]>([]);
  const [ruleErrors, setRuleErrors] = useState<Record<string, boolean>>({});
  const routeDirty = Object.values(ruleErrors).some(Boolean);
  const routes: RouteDraft[] = [
    {
      key: "primary",
      name: draft.name,
      policyId: draft.policyId,
      policyName: draft.policyName,
      routingRule: draft.routingRule,
    },
    ...extraRoutes,
  ];
  const routesInvalid =
    routes.some((route) => !route.name.trim() || !route.policyId) ||
    new Set(routes.map((route) => route.policyId)).size !== routes.length;

  const [schemaDirty, setSchemaDirty] = useState(false);
  const saving = useDirectTopicSave(editing);
  const formId = useId();
  const locked = saving.pending || saving.submitted || saving.unknown;
  const dirty =
    !saving.submitted &&
    (schemaDirty ||
      routeDirty ||
      extraRoutes.length > 0 ||
      JSON.stringify(draft) !== initial.current ||
      JSON.stringify(connection) !== initialConnection.current);
  const errors = attempted ? triggerDraftErrors(draft, !editing, "direct") : {};
  const connectionErrors = kafkaConnectionErrors(connection, source);
  useEffect(() => {
    if (saving.submitted)
      setConnection((current) => ({ ...current, username: "", password: "" }));
  }, [saving.submitted]);
  useEffect(() => onDirtyChange(dirty), [dirty, onDirtyChange]);
  useEffect(() => {
    if (saving.completed) onComplete(saving.completed);
  }, [saving.completed, onComplete]);
  return renderLayout({
    footer: (
      <div className="kafka-trigger-footer">
        <Button
          form={formId}
          type="submit"
          variant="primary"
          disabled={saving.pending || schemaDirty || routeDirty}
        >
          {saving.submitted
            ? "重新读取保存结果"
            : saving.unknown
              ? "核验保存结果"
              : "保存触发器"}
        </Button>
        {dirty && <small>配置尚未保存</small>}
        {(schemaDirty || routeDirty) && (
          <small>请完成并应用消息结构或路由条件。</small>
        )}
        <Feedback error={saving.error} />
      </div>
    ),
    children: (
      <Panel>
        <form
          id={formId}
          className="form-stack kafka-trigger-editor"
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            setAttempted(true);
            if (
              Object.keys(connectionErrors).length ||
              Object.keys(triggerDraftErrors(draft, !editing, "direct")).some(
                (key) =>
                  [
                    "connectionId",
                    "connectionRevision",
                    "topic",
                    "initialPosition",
                  ].includes(key),
              )
            )
              setTab("topic");
            else if (routesInvalid || routeDirty) setTab("routes");
            if (!saving.submitted && !saving.unknown) {
              if (
                saving.pending ||
                schemaDirty ||
                routeDirty ||
                routesInvalid ||
                Object.keys(connectionErrors).length ||
                Object.keys(triggerDraftErrors(draft, !editing, "direct"))
                  .length
              )
                return;
            }
            const common = {
              operation_id: saving.operationId,
              connection: kafkaConnectionInput(connection, source),
              topic: draft.topic.trim(),
              consumer_group: connection.consumerGroup.trim(),
              message_schema: draft.messageSchema,
            };
            const routeCommands = routes.map((route) => ({
              name: route.name.trim(),
              policy_id: route.policyId,
              routing_rule: route.routingRule,
            }));
            if (editing && source)
              void saving.save({
                ...common,
                expected_subscription_revision: source.subscription_revision,
                expected_route_revision: editing.revision,
                route: routeCommands[0],
              });
            else if (draft.initialPosition)
              void saving.save({
                ...common,
                initial_position: draft.initialPosition,
                enabled: draft.enabled,
                routes: routeCommands,
              });
          }}
        >
          <fieldset disabled={locked} className="kafka-trigger-fields">
            <Tabs
              label="Kafka 触发器配置"
              value={tab}
              onChange={setTab}
              items={[
                { value: "topic", label: "Topic连接信息" },
                { value: "routes", label: "Message路由策略与workflow" },
                { value: "debug", label: "消息 Schema 与路由调试" },
              ]}
            />
            <section
              role="tabpanel"
              aria-label="Topic连接信息"
              hidden={tab !== "topic"}
              className="form-stack"
            >
              <TopicConnectionFields
                value={connection}
                source={source}
                draft={draft}
                attempted={attempted}
                errors={connectionErrors}
                topicError={errors.topic}
                initialPositionError={errors.initialPosition}
                onChange={setConnection}
                onDraftChange={setDraft}
              />
            </section>
            <section
              role="tabpanel"
              aria-label="Message路由策略与workflow"
              hidden={tab !== "routes"}
              className="form-stack"
            >
              <p className="kafka-trigger-note">
                每条规则指定一个
                Workflow，所有命中规则分别调用；未命中任何规则的消息记录为已忽略并继续消费。同一
                Workflow 的多个条件请用“任一满足”组合。
              </p>
              {routes.map((route, index) => (
                <RouteBindingEditor
                  key={route.key}
                  route={route}
                  index={index}
                  disabled={locked}
                  attempted={attempted}
                  requirePublished={editing ? editing.enabled : draft.enabled}
                  onChange={(patch) => {
                    if (route.key === "primary")
                      setDraft((current) => ({ ...current, ...patch }));
                    else
                      setExtraRoutes((current) =>
                        current.map((item) =>
                          item.key === route.key ? { ...item, ...patch } : item,
                        ),
                      );
                  }}
                  onDirtyChange={(dirty) =>
                    setRuleErrors((current) => ({
                      ...current,
                      [route.key]: dirty,
                    }))
                  }
                  onRemove={
                    index > 0
                      ? () => {
                          setExtraRoutes((current) =>
                            current.filter((item) => item.key !== route.key),
                          );
                          setRuleErrors((current) => {
                            const next = { ...current };
                            delete next[route.key];
                            return next;
                          });
                        }
                      : undefined
                  }
                />
              ))}
              {!editing && (
                <div>
                  <Button
                    disabled={locked || routes.length >= 100}
                    onClick={() =>
                      setExtraRoutes((current) => [
                        ...current,
                        {
                          key: crypto.randomUUID(),
                          name: "",
                          policyId: "",
                          policyName: "",
                          routingRule: null,
                        },
                      ])
                    }
                  >
                    添加路由规则
                  </Button>
                </div>
              )}
              {attempted &&
                new Set(routes.map((route) => route.policyId)).size !==
                  routes.length && (
                  <p role="status">
                    同一 Topic 的路由不能重复选择
                    Workflow，请合并为任一满足条件。
                  </p>
                )}
              {!editing && (
                <Toggle
                  label="保存后启用触发器"
                  checked={draft.enabled}
                  disabled={!canEnable}
                  onCheckedChange={(enabled) => setDraft({ ...draft, enabled })}
                  description="启用后仅接入此数据源与 Topic；Workflow 由绑定决定，消息正文不能改选 Workflow。"
                />
              )}
              {editing && (
                <p className="kafka-trigger-note">
                  当前{editing.enabled ? "已启用" : "已停用"}
                  。启停在详情单独操作；编辑只影响后续首次接入的消息。
                </p>
              )}
            </section>
            <section
              role="tabpanel"
              aria-label="消息 Schema 与路由调试"
              hidden={tab !== "debug"}
              className="form-stack"
            >
              <MessageSchemaEditor
                value={draft.messageSchema}
                disabled={locked}
                onChange={(messageSchema) =>
                  setDraft({ ...draft, messageSchema })
                }
                onDirtyChange={setSchemaDirty}
              />
              <MessageRoutingDebug
                routes={routes}
                schema={draft.messageSchema}
                ready={!locked && !schemaDirty && !routeDirty && !routesInvalid}
              />
            </section>
          </fieldset>
        </form>
      </Panel>
    ),
  });
}
