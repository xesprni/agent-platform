/** Agent 使用页默认只读；正式对话、本人历史与版本均有可深链的独立视图。 */
import { Undo2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  Link,
  Navigate,
  useLocation,
  useNavigate,
  useParams,
} from "react-router-dom";
import { z } from "zod";
import { api } from "../../api/client";
import {
  Field,
  Loading,
  Panel,
  Tabs,
  ConfirmationDialog,
  Input,
  OverlayActivityScope,
} from "../../components/ui";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import { TaskPage } from "../../components/TaskPage";
import { ActionMenu } from "../../components/ActionMenu";
import { useReturnTo, withReturnTo } from "../../hooks/useListLocation";
import { reloadConfirmedState, useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { AgentChat } from "./AgentChat";
import { AgentRunHistory } from "./AgentRunHistory";
import { AgentVersionHistory } from "./AgentVersionHistory";
import { AgentVersionDiff } from "./AgentVersionDiff";
import { AgentManagementActions } from "./AgentManagementActions";
import { AgentNavigation } from "./agentNavigation";
import { AgentOverviewSummary } from "./AgentOverviewSummary";
import { agentSummarySchema, type AgentSummary } from "./types";
import "./agent-config.css";

export function AgentDetail() {
  const { id = "" } = useParams();
  const { user, can } = useAuth();
  const location = useLocation();
  const backTo = useReturnTo("/agents");
  if (new URLSearchParams(location.search).get("view") === "configuration")
    return (
      <Navigate
        replace
        to={withReturnTo(`/agents/${encodeURIComponent(id)}/edit`, backTo)}
      />
    );
  return (
    <AgentDetailSession
      key={`${user?.tenant_id}:${user?.id}:${id}:${can("read")}:${can("edit")}:${can("execute")}:${can("publish")}`}
      id={id}
    />
  );
}
function AgentDetailSession({ id }: { id: string }) {
  const { can } = useAuth();
  const backTo = useReturnTo("/agents");
  const allowed = can("read");
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        allowed
          ? api.request(
              `/agents/${encodeURIComponent(id)}`,
              agentSummarySchema,
              {
                signal,
              },
            )
          : Promise.resolve(null),
      [id, allowed],
    ),
  );
  if (!can("read"))
    return (
      <TaskPage backLabel="返回" title="Agent" backTo={backTo}>
        <p role="status">当前身份无读取 Agent 的权限。</p>
      </TaskPage>
    );
  if (!query.data)
    return (
      <TaskPage backLabel="返回" title="Agent" backTo={backTo}>
        <Loading {...query} retry={query.reload} />
      </TaskPage>
    );
  return <AgentOverview agent={query.data} reload={query.reloadAsync} />;
}
function AgentOverview({
  agent,
  reload,
}: {
  agent: AgentSummary;
  reload: () => Promise<void>;
}) {
  const { can, user } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const backTo = useReturnTo("/agents");
  const currentPath = `${location.pathname}${location.search}`;
  const view = AgentNavigation.view(location.search);
  const [visited, setVisited] = useState<string[]>([view]);
  const historySection = useRef<HTMLDivElement>(null);
  useEffect(() => {
    setVisited((current) =>
      current.includes(view) ? current : [...current, view],
    );
    if (view === "runs") {
      historySection.current?.focus({ preventScroll: true });
      historySection.current?.scrollIntoView?.({ block: "start" });
    }
  }, [view]);
  const [rollback, setRollback] = useState(false);
  const [versionSection, setVersionSection] = useState("history");
  const [diffVisited, setDiffVisited] = useState(false);
  const [managementDirty, setManagementDirty] = useState(false);
  const [chatDirty, setChatDirty] = useState(false);
  const [revision, setRevision] = useState(1);
  const submitted = useRef(false);
  return (
    <TaskPage
      backLabel="返回"
      title={agent.name}
      backTo={backTo}
      description="管理配置、进入对话并查看运行记录。"
      layout="workspace"
      scroll={view === "conversation" ? "delegated" : "content"}
      navigation={
        <Tabs
          label="Agent 对话"
          value={view}
          items={[
            { value: "overview", label: "概览" },
            { value: "conversation", label: "对话" },
            { value: "runs", label: "本人运行" },
            { value: "versions", label: "版本与记录" },
          ]}
          onChange={(next) => {
            const search = new URLSearchParams(location.search);
            search.delete("view");
            if (next !== "overview") search.set("view", next);
            navigate({
              pathname: location.pathname,
              search: search.toString(),
            });
          }}
        />
      }
      actions={
        <>
          {can("edit") && AgentNavigation.isExecutable(agent) && (
            <Link
              className="ui-button ui-button--primary ui-header-action"
              to={withReturnTo(
                `/agents/${encodeURIComponent(agent.id)}/edit`,
                currentPath,
              )}
            >
              编辑配置
            </Link>
          )}
          <AgentManagementActions
            agent={agent}
            onReload={reload}
            onDirtyChange={setManagementDirty}
          />
        </>
      }
    >
      <UnsavedChangesGuard
        dirty={
          chatDirty ||
          managementDirty ||
          (rollback &&
            !submitted.current &&
            revision !== (agent.active_revision ?? 1))
        }
        resourceKey={`conversation:${agent.id}`}
        resourceName={`${agent.name}本地输入`}
        shouldBlockNavigation={({ currentLocation, nextLocation }) =>
          currentLocation.pathname !== nextLocation.pathname ||
          new URLSearchParams(nextLocation.search).get("view") ===
            "configuration"
        }
      />
      {agent.dependency_notice && (
        <p role="status" className="alert">
          {agent.dependency_notice}
        </p>
      )}
      <section hidden={view !== "overview"}>
        <AgentOverviewSummary agent={agent} />
      </section>
      {(visited.includes("conversation") || view === "conversation") && (
        <section
          hidden={view !== "conversation"}
          className="agent-conversation-workspace"
          aria-label="正式对话工作区"
        >
          <Panel title="正式对话" className="agent-conversation-panel">
            {AgentNavigation.canConverse(agent, can("execute")) ? (
              <AgentChat
                active={view === "conversation"}
                key={`${agent.id}:${user?.tenant_id}:${user?.id}:${new URLSearchParams(location.search).get("thread") ?? ""}`}
                profileId={agent.id}
                initialThreadId={
                  new URLSearchParams(location.search).get("thread") ??
                  undefined
                }
                revision={agent.revision}
                publishedRevision={agent.active_revision}
                initialMode="published"
                onDirtyChange={setChatDirty}
              />
            ) : (
              <p className="alert">
                当前配置不可进入正式对话：需要执行权限、已启用配置和已发布修订。
              </p>
            )}
          </Panel>
        </section>
      )}
      <div
        hidden={view !== "runs"}
        ref={historySection}
        tabIndex={-1}
        aria-label="本人运行历史工作区"
      >
        {(visited.includes("runs") || view === "runs") && (
          <OverlayActivityScope active={view === "runs"}>
            <Panel title="本人运行历史" className="agent-records-panel">
              <AgentRunHistory key={agent.id} profileId={agent.id} />
            </Panel>
          </OverlayActivityScope>
        )}
      </div>
      {(visited.includes("versions") || view === "versions") && (
        <section hidden={view !== "versions"}>
          <OverlayActivityScope active={view === "versions"}>
            <Panel
              title="配置版本与记录"
              className="agent-records-panel agent-versions-panel"
              actions={
                can("publish") &&
                AgentNavigation.isExecutable(agent) && (
                  <ActionMenu
                    contextLabel={agent.name}
                    items={[
                      {
                        id: "rollback",
                        label: "回退已发布修订",
                        icon: <Undo2 size={16} />,
                        group: "danger",
                        danger: true,
                        onSelect: () => {
                          submitted.current = false;
                          setRevision(agent.active_revision ?? 1);
                          setRollback(true);
                        },
                      },
                    ]}
                  />
                )
              }
            >
              <Tabs
                label="版本阅读"
                value={versionSection}
                items={[
                  { value: "history", label: "版本记录" },
                  { value: "diff", label: "修订比较" },
                ]}
                onChange={(next) => {
                  setVersionSection(next);
                  if (next === "diff") setDiffVisited(true);
                }}
              />
              <div hidden={versionSection !== "history"}>
                <OverlayActivityScope active={versionSection === "history"}>
                  <AgentVersionHistory
                    profileId={agent.id}
                    activeRevision={agent.active_revision}
                  />
                </OverlayActivityScope>
              </div>
              {diffVisited && (
                <div hidden={versionSection !== "diff"}>
                  <AgentVersionDiff key={agent.id} profileId={agent.id} />
                </div>
              )}
            </Panel>
          </OverlayActivityScope>
        </section>
      )}
      <ConfirmationDialog
        open={rollback}
        contextKey={`${user?.tenant_id}:${user?.id}:${agent.id}:${agent.revision}:${agent.active_revision}:${can("publish")}`}
        title="回退 Agent 配置"
        confirmLabel="确认回退配置"
        tone="danger"
        description="恢复曾发布的配置修订，服务端将重新检查当前依赖与授权。已开始的运行保留固定快照。"
        onClose={() => setRollback(false)}
        onConfirm={async () => {
          if (!can("publish") || !Number.isInteger(revision) || revision < 1)
            throw new Error("请选择有效目标修订并核对发布权限。");
          if (!submitted.current) {
            await api.request(
              `/agents/${encodeURIComponent(agent.id)}/rollback`,
              z.unknown(),
              { method: "POST", body: { revision } },
            );
            submitted.current = true;
          }
          await reloadConfirmedState(reload);
        }}
      >
        <Field label="目标修订">
          <Input
            type="number"
            min={1}
            value={revision}
            disabled={submitted.current}
            onChange={(event) => setRevision(Number(event.target.value))}
          />
        </Field>
      </ConfirmationDialog>
    </TaskPage>
  );
}
