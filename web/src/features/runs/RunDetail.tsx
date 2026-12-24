import { useDebugMode } from "../../components/DebugMode";
import { OverlayPresence } from "../../components/overlay/OverlayPresence";
import { RefreshCw } from "lucide-react";
/** 运行摘要与敏感证据独立加载，证据拒绝访问不会遮蔽已获授权的运行结果。 */
import { useCallback, useRef, useState, useEffect } from "react";
import { useLocation, useParams, useSearchParams } from "react-router-dom";
import { z } from "zod";
import { api } from "../../api/client";
import { runSchema } from "../../api/contracts";
import {
  IconButton,
  Button,
  Panel,
  Loading,
  Feedback,
  ConfirmationDialog,
  MetadataList,
  Tabs,
  JsonView,
  Status,
} from "../../components/ui";
import {
  reloadConfirmedState,
  useMutation,
  useRequest,
} from "../../hooks/useRequest";
import { RunSummary } from "./RunSummary";
import { NodeTrace } from "./NodeTrace";
import { WorkflowRunTrace } from "./WorkflowRunTrace";
import { RunGraph } from "./RunGraph";
import { AgentRunReports } from "../history/AgentRunReports";
import { AgentUsage } from "../agents/AgentUsage";
import { useAuth } from "../auth/AuthProvider";
import { TaskPage } from "../../components/TaskPage";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import { useReturnTo } from "../../hooks/useListLocation";
import { RunReplay } from "./RunReplay";
import { ReplayComparison } from "./ReplayComparison";
import { DatabaseExecutionReceipts } from "../agents/DatabaseExecutionReceipts";
import { RunPresentation } from "./presentation";
import { RunMessages } from "../messages";
import { RunDeliveries } from "../deliveries";
import "./run-task.css";
class RunDetailStates {
  static readonly terminal = new Set([
    "SUCCEEDED",
    "FAILED",
    "CANCELLED",
    "TIMED_OUT",
    "INTERRUPTED",
  ]);
}

export function RunDetail() {
  const { id = "" } = useParams();
  const auth = useAuth();
  const backTo = useReturnTo("/runs");
  const identity = `${id}:${auth.user?.tenant_id}:${auth.user?.id}:${auth.can("read")}:${auth.can("execute")}:${auth.can("data.read")}`;
  if (!auth.can("read"))
    return (
      <TaskPage title="运行证据详情" backTo={backTo}>
        <p role="status">当前身份无运行读取权限。</p>
      </TaskPage>
    );
  return <RunDetailSession key={identity} identity={identity} />;
}
function RunDetailSession({ identity }: { identity: string }) {
  const { id = "" } = useParams();
  const mutation = useMutation();
  const { can } = useAuth();
  const canReadEvidence = can("data.read");
  const canExecute = can("execute");
  const [confirmCancel, setConfirmCancel] = useState(false);
  const submission = useRef({ completed: false });
  const backTo = useReturnTo("/runs");
  const location = useLocation();
  const [replayOpen, setReplayOpen] = useState(false);
  const [replayDirty, setReplayDirty] = useState(false);
  const [search, setSearch] = useSearchParams();
  const requestedView = search.get("view") ?? "result";
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(`/runs/${id}`, runSchema, { signal }),
      [id],
    ),
  );
  const workflowRun = query.data?.kind === "RULE";
  const { enabled } = useDebugMode();
  const views = [
    { value: "result", label: "概览与结果" },
    { value: "nodes", label: workflowRun ? "全流程 Trace" : "节点证据" },
    { value: "graph", label: workflowRun ? "执行依赖图" : "固定策略图" },
    { value: "messages", label: "来源消息" },
    { value: "deliveries", label: "结果投递" },
    { value: "reports", label: "分析产物" },
    { value: "usage", label: "运行用量" },
    { value: "tools", label: "数据库执行回执" },
    ...(enabled ? [{ value: "raw", label: "原始记录" }] : []),
  ];
  const view = views.some((item) => item.value === requestedView)
    ? requestedView
    : "result";
  const [visited, setVisited] = useState<string[]>([view]);
  useEffect(() => {
    setVisited((current) =>
      current.includes(view) ? current : [...current, view],
    );
  }, [view]);
  const readTrace =
    visited.some((item) => ["nodes", "graph", "raw"].includes(item)) ||
    ["nodes", "graph", "raw"].includes(view);
  const trace = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        canReadEvidence && readTrace
          ? api.request(`/runs/${id}/trace`, z.unknown(), { signal })
          : Promise.resolve(undefined),
      [id, canReadEvidence, readTrace],
    ),
  );
  const refresh = () => {
    query.reload();
    trace.reload();
  };
  return (
    <>
      <TaskPage
        layout="workspace"
        backTo={backTo}
        navigation={
          query.data && (
            <Tabs
              label="运行证据视图"
              value={view}
              items={views.filter((item) =>
                query.data?.kind === "AGENT"
                  ? item.value !== "graph"
                  : !["reports", "usage", "tools"].includes(item.value),
              )}
              onChange={(next) => {
                const params = new URLSearchParams(search);
                if (next === "result") params.delete("view");
                else params.set("view", next);
                setSearch(params);
              }}
            />
          )
        }
        toolbar={
          query.data && (
            <div className="run-context-bar">
              <Status value={query.data.status} />
              <span>
                {workflowRun
                  ? "Workflow 版本"
                  : `${RunPresentation.kind(query.data.kind)} · 策略版本`}{" "}
                {query.data.policy_version ?? "未关联"}
              </span>
              {canExecute &&
                canReadEvidence &&
                !workflowRun &&
                query.data.kind !== "AGENT" && (
                  <Button onClick={() => setReplayOpen(true)}>快照回放</Button>
                )}
            </div>
          )
        }
        title={workflowRun ? "Workflow 运行 Trace" : "运行证据详情"}
        description={`运行 ${id.slice(0, 8)}`}
        actions={
          <>
            <IconButton label="刷新状态" onClick={refresh}>
              <RefreshCw size={16} aria-hidden="true" />
            </IconButton>
            {canExecute &&
              query.data &&
              !workflowRun &&
              !RunDetailStates.terminal.has(query.data.status) && (
                <Button
                  disabled={mutation.pending}
                  onClick={() => {
                    submission.current = { completed: false };
                    setConfirmCancel(true);
                  }}
                >
                  取消运行
                </Button>
              )}
          </>
        }
      >
        <UnsavedChangesGuard
          dirty={replayDirty}
          resourceKey={identity}
          resourceName="回放参数"
          shouldBlockNavigation={({ currentLocation, nextLocation }) => {
            const current = new URLSearchParams(currentLocation.search);
            const next = new URLSearchParams(nextLocation.search);
            current.delete("view");
            next.delete("view");
            current.sort();
            next.sort();
            return (
              currentLocation.pathname !== nextLocation.pathname ||
              current.toString() !== next.toString()
            );
          }}
        />
        <ConfirmationDialog
          open={confirmCancel}
          contextKey={`${id}:${query.data?.kind}:${query.data?.status}:${canExecute}`}
          title="取消当前运行"
          confirmLabel="确认取消运行"
          tone="danger"
          description="发送取消请求后，将重新读取服务端状态。请求已接受不代表执行器已停止。"
          onClose={() => setConfirmCancel(false)}
          onConfirm={async () => {
            const attempt = submission.current;
            if (
              !canExecute ||
              !query.data ||
              RunDetailStates.terminal.has(query.data.status)
            )
              throw new Error("运行状态已变化，请刷新后重试。");
            if (!attempt.completed)
              await api.request(
                `/${query.data.kind === "AGENT" ? "agent-runs" : "runs"}/${id}/cancel`,
                z.unknown(),
                { method: "POST" },
              );
            attempt.completed = true;
            await reloadConfirmedState(query.reloadAsync);
          }}
        >
          <MetadataList
            items={[
              { label: "运行", value: id },
              { label: "状态", value: query.data?.status ?? "加载中" },
            ]}
          />
        </ConfirmationDialog>
        <Loading {...query} retry={query.reload} />
        <Feedback error={mutation.error} notice={mutation.notice} />
        {query.data && (
          <>
            <section hidden={view !== "result"}>
              <Panel title="运行结果">
                <RunSummary run={query.data} includeRaw={false} />
              </Panel>
              {view === "result" &&
                query.data.kind === "REPLAY" &&
                canReadEvidence && (
                  <ReplayComparison
                    key={`${id}:${query.data.status}`}
                    runId={id}
                  />
                )}
              {!canReadEvidence && (
                <p>
                  当前账号无数据读取权限，可查看运行结果，但不能读取输入快照与
                  trace。
                </p>
              )}
            </section>
            {query.data.kind === "AGENT" &&
              (visited.includes("reports") || view === "reports") && (
                <section hidden={view !== "reports"}>
                  <Panel title="确定性分析产物">
                    <AgentRunReports key={id} runId={id} />
                  </Panel>
                </section>
              )}
            {query.data.kind === "AGENT" &&
              (visited.includes("usage") || view === "usage") && (
                <section hidden={view !== "usage"}>
                  <Panel title="运行用量">
                    <AgentUsage key={id} runId={id} />
                  </Panel>
                </section>
              )}
            {query.data.kind === "AGENT" &&
              (visited.includes("tools") || view === "tools") && (
                <section hidden={view !== "tools"}>
                  <Panel title="数据库执行回执">
                    <DatabaseExecutionReceipts
                      key={id}
                      runId={id}
                      variant="inline"
                      active={view === "tools"}
                    />
                    {!canExecute && (
                      <p role="status">核验数据库执行回执需要执行权限。</p>
                    )}
                  </Panel>
                </section>
              )}
            {(visited.includes("nodes") || view === "nodes") && (
              <section hidden={view !== "nodes"}>
                <Panel title={workflowRun ? "全流程分析" : "逐节点执行证据"}>
                  {canReadEvidence ? (
                    <>
                      <Loading {...trace} retry={trace.reload} />
                      {!trace.loading &&
                        !trace.error &&
                        (workflowRun ? (
                          <WorkflowRunTrace
                            run={query.data}
                            trace={trace.data}
                          />
                        ) : (
                          <NodeTrace value={trace.data} />
                        ))}
                    </>
                  ) : (
                    <p>当前账号无数据读取权限，无法读取 trace。</p>
                  )}
                </Panel>
              </section>
            )}
            {canReadEvidence &&
              query.data.kind !== "AGENT" &&
              (visited.includes("graph") || view === "graph") && (
                <section hidden={view !== "graph"}>
                  <Panel title="运行时策略图">
                    <RunGraph key={id} runId={id} trace={trace.data} />
                  </Panel>
                </section>
              )}
            {view === "raw" && (
              <Panel title="原始运行记录">
                <JsonView value={query.data} />
                {canReadEvidence && (
                  <>
                    <Loading {...trace} retry={trace.reload} />
                    <JsonView value={trace.data} />
                  </>
                )}
              </Panel>
            )}
            {view === "messages" && (
              <Panel title="关联来源消息">
                <RunMessages key={id} runId={id} />
              </Panel>
            )}
            {view === "deliveries" && (
              <Panel title="结果投递">
                <RunDeliveries key={id} runId={id} />
              </Panel>
            )}
            {view === "graph" && !canReadEvidence && (
              <p role="status">当前身份无固定图与数据证据读取权限。</p>
            )}
            {query.data.kind !== "AGENT" &&
              ["reports", "usage", "tools"].includes(view) && (
                <p role="status">
                  此运行不是 Agent 运行，请选择结果或节点证据视图。
                </p>
              )}
            {query.data.kind === "AGENT" && view === "graph" && (
              <p role="status">
                Agent 运行请从节点证据与分析产物查看固定事实。
              </p>
            )}
            {canExecute &&
              canReadEvidence &&
              !workflowRun &&
              query.data.kind !== "AGENT" && (
                <OverlayPresence>
                  {replayOpen && (
                    <RunReplay
                      sourceRunId={id}
                      sourceBusinessId={query.data.business_id}
                      sourcePath={`${location.pathname}${location.search}`}
                      onClose={() => setReplayOpen(false)}
                      onDirtyChange={setReplayDirty}
                    />
                  )}
                </OverlayPresence>
              )}
          </>
        )}
      </TaskPage>
    </>
  );
}
