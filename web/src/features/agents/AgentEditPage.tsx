/** 完整 Agent 草稿编辑与调试；配置保存、发布与正式对话保持独立。 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { z } from "zod";
import type { components } from "../../api/generated/openapi";
import { api } from "../../api/client";
import {
  Panel,
  Field,
  Loading,
  Feedback,
  ConfirmationDialog,
  MetadataList,
  Tabs,
  Button,
  Toggle,
  Input,
  Textarea,
  useToast,
} from "../../components/ui";
import { TaskPage } from "../../components/TaskPage";
import {
  reloadConfirmedState,
  useMutation,
  useRequest,
} from "../../hooks/useRequest";
import { useReturnTo } from "../../hooks/useListLocation";
import { AgentConfigForm, agentTabs } from "./AgentConfigForm";
import { useAuth } from "../auth/AuthProvider";
import { AgentPreviewDrawer } from "./AgentPreviewDrawer";
import { AgentBasicFields } from "./AgentBasicFields";
import { AgentChat } from "./AgentChat";
import { agentSchema, modelOutputTokensSchema, type Agent } from "./types";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
function AgentEditor({ agent: initialAgent }: { agent: Agent }) {
  const [agent, setAgent] = useState(initialAgent);
  const mutation = useMutation();
  const toast = useToast();
  const { can, user } = useAuth();
  const [publishOpen, setPublishOpen] = useState(false);
  const submission = useRef({ completed: false });
  const openPublishConfirmation = () => {
    submission.current = { completed: false };
    setPublishOpen(true);
  };
  const [tab, setTab] = useState<string>("basic");
  const [config, setConfig] = useState(agent.config);
  const [name, setName] = useState(agent.name);
  const [description, setDescription] = useState(agent.description ?? "");
  const [enabled, setEnabled] = useState(agent.enabled);
  const [rawDirty, setRawDirty] = useState<Record<string, boolean>>({});
  const [committedId, setCommittedId] = useState("");
  const committed = useRef<Agent>();
  const [chatDirty, setChatDirty] = useState(false);
  const backTo = useReturnTo(`/agents/${encodeURIComponent(agent.id)}`);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  /** 确认保存后只替换服务器基线，保留已访问章节及聊天实例。 */
  const adoptSavedAgent = (persisted: Agent) => {
    setAgent(persisted);
    setConfig(persisted.config);
    setName(persisted.name);
    setDescription(persisted.description ?? "");
    setEnabled(persisted.enabled);
    setVisibility(persisted.visibility ?? "tenant");
  };
  const reportRawDirty = (source: string, value: boolean) =>
    setRawDirty((current) =>
      current[source] === value ? current : { ...current, [source]: value },
    );
  const [visited, setVisited] = useState<string[]>(["basic"]);
  const selectTab = (next: string) => {
    setVisited((current) =>
      current.includes(next) ? current : [...current, next],
    );
    setTab(next);
  };
  const [visibility, setVisibility] = useState(agent.visibility ?? "tenant");
  const validOutputTokens = modelOutputTokensSchema.safeParse(
    config.model.max_tokens,
  ).success;
  const baseConfigJson = useMemo(
    () => JSON.stringify(agent.config),
    [agent.config],
  );
  const configJson = useMemo(() => JSON.stringify(config), [config]);
  const dirty =
    !committedId &&
    (Object.values(rawDirty).some(Boolean) ||
      configJson !== baseConfigJson ||
      name !== agent.name ||
      description !== (agent.description ?? "") ||
      enabled !== agent.enabled ||
      visibility !== (agent.visibility ?? "tenant"));
  return (
    <>
      <TaskPage
        backLabel="返回"
        title={`编辑 ${agent.name}`}
        backTo={backTo}
        description="完整配置与草稿调试 · 保存草稿不会自动发布"
        layout="workspace"
        scroll={tab === "debug" ? "delegated" : "content"}
        navigation={
          <Tabs
            label="Agent 配置"
            items={agentTabs.map(([value, label]) => ({ value, label }))}
            value={tab}
            onChange={selectTab}
          />
        }
        footer={
          <div className="agent-editor-actions">
            <div className="toolbar">
              <span>
                草稿 r{agent.revision} · 发布 {agent.active_revision ?? "无"}
              </span>
              {dirty && <span className="dirty">尚未保存</span>}
              <span className="spacer" />
              <Button
                disabled={
                  !can("edit") ||
                  mutation.pending ||
                  !validOutputTokens ||
                  Object.values(rawDirty).some(Boolean) ||
                  (!dirty && !committedId && !agent.dependency_notice)
                }
                onClick={() =>
                  void mutation.run(async () => {
                    const persisted =
                      committed.current ??
                      (await api.request(`/agents/${agent.id}`, agentSchema, {
                        method: "PATCH",
                        body: {
                          expected_revision: agent.revision,
                          name,
                          description,
                          enabled,
                          visibility,
                          config,
                        } satisfies components["schemas"]["UpdateAgentCommand"],
                      }));
                    committed.current = persisted;
                    if (!mounted.current) return;
                    setCommittedId(persisted.id);
                    await reloadConfirmedState(async () => {
                      await api.request(
                        `/agents/${encodeURIComponent(persisted.id)}`,
                        agentSchema,
                      );
                    });
                    if (!mounted.current) return;
                    adoptSavedAgent(persisted);
                    committed.current = undefined;
                    setCommittedId("");
                    toast.notify("Agent草稿已保存");
                  })
                }
              >
                {committedId ? "重新读取已保存配置" : "保存草稿"}
              </Button>
              <Button
                variant="primary"
                disabled={
                  !can("publish") || mutation.pending || dirty || !!committedId
                }
                onClick={openPublishConfirmation}
              >
                发布配置
              </Button>
            </div>
            <Feedback
              error={mutation.error}
              notice={
                committedId
                  ? "配置已提交；若读取失败，再次保存只读取状态。"
                  : undefined
              }
            />
          </div>
        }
      >
        <UnsavedChangesGuard
          dirty={dirty || chatDirty}
          resourceKey={`${agent.id}:${agent.revision}`}
          resourceName={agent.name}
        />
        <ConfirmationDialog
          open={publishOpen}
          contextKey={`${agent.id}:${agent.revision}:${agent.active_revision}:${dirty}:${can("publish")}`}
          title="发布 Agent 配置"
          confirmLabel="确认发布配置"
          description="后续运行使用此配置修订，已开始的运行保留原配置。"
          onClose={() => setPublishOpen(false)}
          onConfirm={async () => {
            const attempt = submission.current;
            if (!publishOpen || !can("publish") || dirty)
              throw new Error("配置已变化或没有发布权限，请重新确认。");
            if (!attempt.completed)
              await api.request(`/agents/${agent.id}/publish`, z.unknown(), {
                method: "POST",
                body: { expected_revision: agent.revision },
              });
            attempt.completed = true;
            await reloadConfirmedState(async () => {
              const published = await api.request(
                `/agents/${encodeURIComponent(agent.id)}`,
                agentSchema,
              );
              if (mounted.current) adoptSavedAgent(published);
            });
            if (mounted.current) toast.notify("Agent配置已发布");
          }}
        >
          <MetadataList
            items={[
              { label: "Agent", value: agent.name },
              {
                label: "当前生效修订",
                value: agent.active_revision ?? "未发布",
              },
              {
                label: "目标修订",
                value: agent.revision,
              },
            ]}
          />
        </ConfirmationDialog>
        {agent.dependency_notice && (
          <p role="status" className="alert">
            {agent.dependency_notice}
          </p>
        )}
        <Panel className={tab === "debug" ? "agent-debug-panel" : undefined}>
          {visited.map((section) => (
            <section
              key={section}
              hidden={tab !== section}
              className={
                section === "debug"
                  ? "agent-debug-workspace"
                  : "agent-editor-fields"
              }
              aria-label={`${agentTabs.find(([value]) => value === section)?.[1]}配置区`}
            >
              {section === "basic" ? (
                <div className="form-stack">
                  <Field label="名称">
                    <Input
                      required
                      disabled={
                        !can("edit") || mutation.pending || !!committedId
                      }
                      value={name}
                      onChange={(event) => setName(event.target.value)}
                    />
                  </Field>
                  <Field label="说明">
                    <Textarea
                      disabled={
                        !can("edit") || mutation.pending || !!committedId
                      }
                      value={description}
                      onChange={(event) => setDescription(event.target.value)}
                    />
                  </Field>
                  <AgentBasicFields
                    config={config}
                    ownerId={agent.owner_id}
                    ownerName={
                      agent.owner_id === user?.id ? user?.username : undefined
                    }
                    visibility={visibility}
                    disabled={!can("edit") || mutation.pending || !!committedId}
                    onChange={setConfig}
                    onVisibilityChange={setVisibility}
                  />
                  <Toggle
                    checked={enabled}
                    label="启用 Agent"
                    description="只修改当前草稿，保存后生效；不会自动发布。"
                    disabled={!can("edit") || mutation.pending || !!committedId}
                    onCheckedChange={setEnabled}
                  />
                  <p>
                    模型、工具、技能
                    与权限在独立页签配置。保存后才能使用当前修订调试。
                  </p>
                </div>
              ) : section === "debug" ? (
                <>
                  {dirty && (
                    <p className="alert">
                      请先保存草稿，再启动调试以固定配置版本。
                    </p>
                  )}
                  <AgentChat
                    active={tab === "debug"}
                    profileId={agent.id}
                    revision={agent.revision}
                    initialMode="debug"
                    disabled={dirty}
                    onDirtyChange={setChatDirty}
                  />
                </>
              ) : (
                <fieldset
                  className="agent-config-fieldset"
                  disabled={!can("edit") || mutation.pending || !!committedId}
                >
                  <AgentConfigForm
                    tab={section}
                    fixedModelRevision={
                      agent.config.model.connection_id ===
                      config.model.connection_id
                        ? agent.dependency_bindings?.model_revision
                        : undefined
                    }
                    onRawDirtyChange={reportRawDirty}
                    config={config}
                    onChange={setConfig}
                    disabled={!can("edit") || mutation.pending || !!committedId}
                  />
                  {(section === "tools" ||
                    section === "memory" ||
                    section === "execution") && (
                    <AgentPreviewDrawer
                      kind="runtime"
                      profileId={agent.id}
                      revision={agent.revision}
                      config={config}
                      disabled={
                        !can("edit") || mutation.pending || !!committedId
                      }
                    />
                  )}
                  {section === "prompt" && (
                    <AgentPreviewDrawer
                      kind="prompt"
                      onDirtyChange={(value) =>
                        reportRawDirty("preview", value)
                      }
                      profileId={agent.id}
                      revision={agent.revision}
                      config={config}
                    />
                  )}
                </fieldset>
              )}
            </section>
          ))}
        </Panel>
      </TaskPage>
    </>
  );
}
export function AgentEditPage() {
  const { id = "" } = useParams();
  const { can, user } = useAuth();
  return (
    <AgentEditSession
      key={`${user?.tenant_id}:${user?.id}:${id}:${can("edit")}:${can("execute")}:${can("publish")}`}
      id={id}
    />
  );
}
function AgentEditSession({ id }: { id: string }) {
  const { can } = useAuth();
  const backTo = useReturnTo(`/agents/${encodeURIComponent(id)}`);
  const allowed = can("read") && can("edit");
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        allowed
          ? api.request(`/agents/${encodeURIComponent(id)}`, agentSchema, {
              signal,
            })
          : Promise.resolve(null),
      [id, allowed],
    ),
  );
  if (!allowed)
    return (
      <TaskPage backLabel="返回" title="编辑 Agent" backTo={backTo}>
        <p role="status">当前身份无编辑 Agent 的权限。</p>
      </TaskPage>
    );
  if (!query.data)
    return (
      <TaskPage backLabel="返回" title="编辑 Agent" backTo={backTo}>
        <Loading {...query} retry={query.reload} />
      </TaskPage>
    );
  if (query.data.deleted_at)
    return (
      <TaskPage backLabel="返回" title={query.data.name} backTo={backTo}>
        <p role="status">
          此Agent已删除，不能继续编辑；版本与运行历史仍可在详情查看。
        </p>
      </TaskPage>
    );
  return <AgentEditor key={query.data.id} agent={query.data} />;
}
