import { useActionQueryFeedback } from "../resource-management/useActionQueryFeedback";
import { ArrowLeft, RefreshCw } from "lucide-react";
/** 策略容器协调候选、协作与单一离页保护；版本及短操作按需挂载。 */
import { useCallback, useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import {
  Link,
  useLocation,
  useParams,
  useSearchParams,
} from "react-router-dom";
import {
  IconButton,
  Button,
  Select,
  Panel,
  Loading,
  Feedback,
  Field,
  ConfirmationDialog,
  Tabs,
  JsonDetails,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { policyApi } from "./api";
import { ChangeEditor } from "./ChangeEditor";
import { PolicyAssistant } from "./PolicyAssistant";
import { TaskPage } from "../../components/TaskPage";
import { WorkspaceFrame } from "../../components/WorkspaceFrame";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import { OverlayActivityScope } from "../../components/overlay/ModalSurface";
import { useReturnTo } from "../../hooks/useListLocation";
import { PolicyOperations } from "./PolicyOperations";
import { PolicyDeleteAction } from "./PolicyDeleteAction";
import { PolicyVersionHistory } from "./PolicyVersionHistory";
import { PolicyActivityHistory } from "./PolicyActivityHistory";
import { PolicyWorkspaceNavigation } from "./workspaceNavigation";
import { usePolicyWorkspaceView } from "./usePolicyWorkspaceView";
import "./policy-task.css";
import "./PolicyAssistant.css";

export function PolicyDetail() {
  const { id = "" } = useParams();
  const [search] = useSearchParams();
  const auth = useAuth();
  const identity = `${id}:${search.get("change")}:${auth.user?.tenant_id}:${auth.user?.id}:${auth.can("read")}:${auth.can("data.read")}:${auth.can("edit")}:${auth.can("execute")}:${auth.can("review")}:${auth.can("publish")}`;
  const backTo = useReturnTo("/policies");
  if (!auth.can("read"))
    return (
      <TaskPage title="策略详情" backTo={backTo}>
        <p role="status">当前身份无策略读取权限。</p>
      </TaskPage>
    );
  return <PolicyDetailSession key={identity} identity={identity} />;
}
function PolicyDetailSession({ identity }: { identity: string }) {
  const { id = "" } = useParams();
  const [search, setSearch] = useSearchParams();
  const location = useLocation();
  const view = usePolicyWorkspaceView(id, location.search);
  const [visited, setVisited] = useState<string[]>([view]);
  useEffect(() => {
    setVisited((current) =>
      current.includes(view) ? current : [...current, view],
    );
  }, [view]);
  const requestedChangeId = search.get("change") || "";
  const auth = useAuth();
  const backTo = useReturnTo("/policies");
  const [auxDirty, setAuxDirty] = useState(false);
  const [assistantDirty, setAssistantDirty] = useState(false);
  const [selected, setSelected] = useState("");
  const [nextSelection, setNextSelection] = useState("");
  const selectCandidate = (changeId: string) => {
    const params = new URLSearchParams(search);
    params.set("change", changeId);
    setSearch(params);
  };
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);
  const [dirty, setDirty] = useState(false);
  const dirtyRef = useRef(false);
  const [agentRefreshPending, setAgentRefreshPending] = useState(false);
  const [agentRefreshError, setAgentRefreshError] = useState("");
  const handleDirtyChange = useCallback((value: boolean) => {
    dirtyRef.current = value;
    setDirty(value);
  }, []);
  // 身份或深链切换会重挂会话。首次读取须确认未删除，后续同策略刷新才可并发。
  const knownActive = useRef(false);
  const query = useRequest(
    useCallback(
      async (signal: AbortSignal) => {
        const detail = policyApi.detail(id, signal);
        const readChanges = () =>
          policyApi.changes(id, signal).then(
            (changes) => ({ changes }),
            (error: unknown) => ({ error }),
          );
        const [policy, result] = await Promise.all([
          detail,
          knownActive.current
            ? readChanges()
            : detail.then((item) =>
                item.deleted_at || signal.aborted ? null : readChanges(),
              ),
        ]);
        if (!signal.aborted) knownActive.current = !policy.deleted_at;
        // 并发刷新期间如已删除，仍以详情为准，只允许阅读历史版本与审计。
        if (policy.deleted_at || !result)
          return { policy, changes: { items: [], total: 0 } };
        if ("error" in result) throw result.error;
        const changes = result.changes;
        // 报告中的草稿可能不在当前列表页，单独读取并验证归属，不能误展示最新草稿。
        if (
          requestedChangeId &&
          !changes.items.some((item) => item.id === requestedChangeId)
        ) {
          const requestedChange = await policyApi.change(
            requestedChangeId,
            signal,
          );
          if (requestedChange.policy_id !== id)
            throw new Error("草稿不属于当前策略。");
          changes.items.unshift(requestedChange);
        }
        return { policy, changes };
      },
      [id, requestedChangeId],
    ),
  );
  const change =
    query.data?.changes.items.find(
      (item) => item.id === (selected || requestedChangeId),
    ) ?? query.data?.changes.items[0];
  const { readError, reloadForAction, refresh } = useActionQueryFeedback(query);
  const reloadAuthoritative = reloadForAction;
  const selectedChangeId = change?.id;
  const currentChangeId = useRef(selectedChangeId);
  currentChangeId.current = selectedChangeId;
  const handleAgentSettled = useCallback(() => {
    if (!live.current || currentChangeId.current !== selectedChangeId) return;
    if (dirtyRef.current) {
      setAgentRefreshPending(true);
      return;
    }
    if (selectedChangeId) setSelected(selectedChangeId);
    void reloadAuthoritative()
      .then(() => {
        if (!live.current || currentChangeId.current !== selectedChangeId)
          return;
        setAgentRefreshPending(false);
        setAgentRefreshError("");
      })
      .catch((error: unknown) => {
        if (!live.current || currentChangeId.current !== selectedChangeId)
          return;
        setAgentRefreshPending(true);
        setAgentRefreshError(
          error instanceof Error
            ? error.message
            : "读取 Agent 修改失败，请重试。",
        );
      });
  }, [reloadAuthoritative, selectedChangeId]);
  if (query.data?.policy.deleted_at)
    return (
      <TaskPage
        title={query.data.policy.name}
        backTo={backTo}
        description="策略已删除，保留历史记录；不能创建候选或新运行。"
      >
        <Panel title="发布版本">
          <PolicyVersionHistory
            policyId={id}
            activeVersion={query.data.policy.active_version}
          />
        </Panel>
        <Panel title="发布与回退记录">
          <PolicyActivityHistory policyId={id} />
        </Panel>
        <JsonDetails title="已删除策略信息" value={query.data.policy} />
      </TaskPage>
    );
  return (
    <>
      <WorkspaceFrame
        className="policy-detail-workspace"
        scroll="delegated"
        header={
          <header className="policy-workspace-header">
            <Link
              className="ui-button ui-header-action policy-workspace-back"
              to={backTo}
            >
              <ArrowLeft size={16} aria-hidden="true" />
              返回列表
            </Link>
            <div className="policy-workspace-title">
              <h1>{query.data?.policy.name ?? "策略详情"}</h1>
              <p>
                当前生效版本 {query.data?.policy.active_version ?? "未发布"}
              </p>
            </div>
            <div className="policy-workspace-actions">
              {query.data && (
                <>
                  <PolicyOperations
                    policy={query.data.policy}
                    change={change}
                    dirty={dirty || assistantDirty}
                    refreshing={query.loading}
                    reload={reloadForAction}
                    onCreated={selectCandidate}
                    onDirtyChange={setAuxDirty}
                  />
                  <PolicyDeleteAction
                    policy={query.data.policy}
                    disabled={
                      dirty ||
                      assistantDirty ||
                      auxDirty ||
                      Boolean(query.data.policy.rollout_active)
                    }
                    reload={reloadForAction}
                  />
                </>
              )}
              <IconButton label="刷新" onClick={refresh} disabled={dirty}>
                <RefreshCw size={16} aria-hidden="true" />
              </IconButton>
            </div>
          </header>
        }
        navigation={
          <div className="policy-workspace-navigation">
            <Tabs
              label="Workflow 工作视图"
              value={view}
              items={PolicyWorkspaceNavigation.views.filter(
                (item) => item.value !== "assistant" || auth.can("execute"),
              )}
              onChange={(next) => {
                const params = new URLSearchParams(search);
                params.set("view", next);
                setSearch(params);
              }}
            />
            {query.data && (
              <div className="policy-context-bar">
                <Field label="变更草稿">
                  <Select
                    value={change?.id ?? ""}
                    disabled={dirty}
                    onChange={(event) => {
                      if (assistantDirty) setNextSelection(event.target.value);
                      else selectCandidate(event.target.value);
                    }}
                  >
                    <option value="" disabled>
                      暂无草稿
                    </option>
                    {query.data.changes.items.map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.id.slice(0, 8)} · {item.status} · r{item.revision}
                      </option>
                    ))}
                  </Select>
                </Field>
              </div>
            )}
          </div>
        }
      >
        <UnsavedChangesGuard
          dirty={dirty || auxDirty || assistantDirty}
          resourceKey={identity}
          resourceName={query.data?.policy.name ?? "策略草稿"}
          shouldBlockNavigation={({ currentLocation, nextLocation }) =>
            currentLocation.pathname !== nextLocation.pathname ||
            !PolicyWorkspaceNavigation.preservesSession(
              currentLocation.search,
              nextLocation.search,
            )
          }
        />
        <ConfirmationDialog
          open={Boolean(nextSelection)}
          contextKey={`${identity}:${change?.id}:${nextSelection}`}
          title="切换变更草稿？"
          description="当前协作消息尚未发送，切换会丢弃这份输入；已保存会话继续保留。"
          confirmLabel="放弃消息并切换草稿"
          cancelLabel="继续当前草稿"
          onClose={() => setNextSelection("")}
          onConfirm={async () => {
            // 已明确确认丢弃消息；先清除该来源再导航，不能产生第二份离页确认。
            flushSync(() => setAssistantDirty(false));
            selectCandidate(nextSelection);
          }}
        />
        <Loading {...query} error={readError} retry={refresh} />
        {query.data && (
          <>
            <div className="policy-workbench">
              {(visited.some((item) => item !== "assistant") ||
                view !== "assistant") && (
                <section
                  hidden={view === "assistant"}
                  className="policy-editor-workspace"
                  aria-label="策略编辑工作区"
                >
                  <OverlayActivityScope active={view !== "assistant"}>
                    {change ? (
                      <ChangeEditor
                        key={`${change.id}-${change.revision}-${change.status}`}
                        initialMode={
                          search.get("section") === "outputs"
                            ? "outputs"
                            : undefined
                        }
                        change={change}
                        rolloutActive={query.data.policy.rollout_active}
                        refreshing={query.loading}
                        requirements={
                          query.data.policy.check_requirements ?? undefined
                        }
                        reload={reloadForAction}
                        onDirtyChange={handleDirtyChange}
                        workspaceView={
                          view === "validation" ? "validation" : "orchestration"
                        }
                        workspaceNavigationKey={view}
                      />
                    ) : (
                      <p className="empty">创建首个草稿，开始编排策略。</p>
                    )}
                  </OverlayActivityScope>
                </section>
              )}
              {change &&
                auth.can("execute") &&
                (visited.includes("assistant") || view === "assistant") && (
                  <section
                    hidden={view !== "assistant"}
                    className="policy-collaboration-workspace"
                    aria-label="Agent 协作工作区"
                  >
                    {agentRefreshPending && (
                      <div role="status">
                        <p>
                          Agent
                          已结束。本地编辑已保留；请保存或放弃本地修改，再读取服务端候选。
                        </p>
                        <Button disabled={dirty} onClick={handleAgentSettled}>
                          读取 Agent 修改
                        </Button>
                      </div>
                    )}
                    <Feedback error={agentRefreshError} />
                    <PolicyAssistant
                      active={view === "assistant"}
                      key={`${id}:${change.id}`}
                      context={{
                        policy_id: id,
                        change_id: change.id,
                        expected_revision: change.revision,
                      }}
                      dirty={dirty || agentRefreshPending}
                      onSettled={handleAgentSettled}
                      onDirtyChange={setAssistantDirty}
                    />
                  </section>
                )}
              {view === "assistant" && !auth.can("execute") && (
                <Panel>
                  <p role="status">当前身份无 Agent 协作执行权限。</p>
                </Panel>
              )}
            </div>
          </>
        )}
      </WorkspaceFrame>
    </>
  );
}
