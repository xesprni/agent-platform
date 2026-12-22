/** 计划二级页复用同一编辑契约；直接地址重新读取对象，不依赖目录选择。 */
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { api } from "../../api/client";
import { TaskPage } from "../../components/TaskPage";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import {
  Disclosure,
  Loading,
  MetadataList,
  Panel,
  JsonView,
  Tabs,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { useReturnTo, withReturnTo } from "../../hooks/useListLocation";
import { useAuth } from "../auth/AuthProvider";
import { ScheduleEditor } from "./ScheduleEditor";
import { ScheduleHistory } from "./ScheduleHistory";
import { ScheduleActions } from "./ScheduleActions";
import { scheduleSchema, scheduleTargetLabels, type Schedule } from "./types";
import { formatInterval } from "./formatInterval";

export function ScheduleCreatePage() {
  const { user, can } = useAuth();
  const backTo = useReturnTo("/schedules");
  return (
    <ScheduleTask
      key={`${user?.tenant_id}:${user?.id}:${can("edit")}:${can("execute")}`}
      backTo={backTo}
    />
  );
}
export function ScheduleEditPage() {
  const { id = "" } = useParams();
  const { user, can } = useAuth();
  return (
    <ScheduleObject
      key={`${user?.tenant_id}:${user?.id}:${id}:${can("edit")}:${can("read")}:${can("edit")}:${can("execute")}`}
      id={id}
      editing
    />
  );
}
export function ScheduleDetailPage() {
  const { id = "" } = useParams();
  const { user, can } = useAuth();
  return (
    <ScheduleObject
      key={`${user?.tenant_id}:${user?.id}:${id}:${can("read")}:${can("edit")}:${can("execute")}`}
      id={id}
    />
  );
}
function ScheduleObject({
  id,
  editing = false,
}: {
  id: string;
  editing?: boolean;
}) {
  const { can } = useAuth();
  const backTo = useReturnTo("/schedules");
  const allowed = can("read") && (!editing || can("edit"));
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        allowed
          ? api.request(
              `/schedules/${encodeURIComponent(id)}`,
              scheduleSchema,
              { signal },
            )
          : Promise.resolve(null),
      [id, allowed],
    ),
  );
  if (!allowed)
    return (
      <TaskPage
        backLabel="返回"
        title={editing ? "编辑计划" : "计划详情"}
        backTo={backTo}
      >
        <p role="status">当前身份无{editing ? "编辑" : "读取"}此计划的权限。</p>
      </TaskPage>
    );
  if (!query.data)
    return (
      <TaskPage backLabel="返回" title="计划" backTo={backTo}>
        <Loading {...query} retry={query.reload} />
      </TaskPage>
    );
  return editing ? (
    <ScheduleTask
      key={`${id}:${query.data.revision}`}
      editing={query.data}
      backTo={backTo}
    />
  ) : (
    <ScheduleOverview
      schedule={query.data}
      reload={query.reloadAsync}
      backTo={backTo}
    />
  );
}
function ScheduleTask({
  editing,
  backTo,
}: {
  editing?: Schedule;
  backTo: string;
}) {
  const { can } = useAuth();
  const navigate = useNavigate();
  const allowed = can("read") && can("edit") && (!!editing || can("execute"));
  const [dirty, setDirty] = useState(false);
  const [destination, setDestination] = useState("");
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  useEffect(() => {
    if (destination && !dirty) navigate(destination, { replace: true });
  }, [destination, dirty, navigate]);
  return (
    <>
      <UnsavedChangesGuard
        dirty={dirty}
        resourceKey={`schedule:${editing?.id ?? "new"}:${editing?.revision ?? 0}`}
        resourceName={editing?.name ?? "新计划"}
      />
      {allowed ? (
        <ScheduleEditor
          workflowOnly
          editing={editing}
          renderLayout={({ navigation, footer, children }) => (
            <TaskPage
              layout="workspace"
              backLabel="返回"
              title={editing ? `编辑 ${editing.name}` : "新建定时任务"}
              backTo={backTo}
              description="目标、时间、版本与预算同次保存；时间预览由服务端计算。"
              navigation={navigation}
              footer={footer}
            >
              {children}
            </TaskPage>
          )}
          onDirtyChange={setDirty}
          onCancel={() => navigate(backTo)}
          onSaved={async (saved) => {
            // 写入成功与权威读取分开；读取失败由编辑器保留提交事实，只允许重读。
            await api.request(
              `/schedules/${encodeURIComponent(saved.id)}`,
              scheduleSchema,
            );
            if (!alive.current) return;
            setDirty(false);
            setDestination(
              withReturnTo(
                `/schedules/${encodeURIComponent(saved.id)}`,
                backTo,
              ),
            );
          }}
        />
      ) : (
        <TaskPage title="计划" backTo={backTo}>
          <p role="status">
            当前身份无保存此计划的权限。新计划需要编辑与执行权限。
          </p>
        </TaskPage>
      )}
    </>
  );
}
function ScheduleOverview({
  schedule,
  reload,
  backTo,
}: {
  schedule: Schedule;
  reload: () => Promise<void>;
  backTo: string;
}) {
  const { can } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const [actionDirty, setActionDirty] = useState(false);
  const [historyVisited, setHistoryVisited] = useState(false);
  const view =
    new URLSearchParams(location.search).get("view") === "history"
      ? "history"
      : "overview";
  useEffect(() => {
    if (view === "history") setHistoryVisited(true);
  }, [view]);
  return (
    <TaskPage
      backLabel="返回"
      title={schedule.name}
      backTo={backTo}
      description={`计划 r${schedule.revision} · ${schedule.timezone}`}
      layout="workspace"
      navigation={
        <Tabs
          label="计划详情"
          value={view}
          items={[
            { value: "overview", label: "概览" },
            { value: "history", label: "运行历史与分析产物" },
          ]}
          onChange={(next) => {
            const search = new URLSearchParams(location.search);
            if (next === "history") search.set("view", "history");
            else search.delete("view");
            navigate({
              pathname: location.pathname,
              search: search.toString(),
            });
          }}
        />
      }
      actions={
        <>
          {can("edit") && (
            <Link
              className="ui-button ui-button--primary"
              to={withReturnTo(
                `/schedules/${encodeURIComponent(schedule.id)}/edit`,
                `${location.pathname}${location.search}`,
              )}
            >
              编辑计划
            </Link>
          )}
          <ScheduleActions
            schedule={schedule}
            reload={reload}
            onDirtyChange={setActionDirty}
          />
        </>
      }
    >
      <UnsavedChangesGuard
        dirty={actionDirty}
        resourceKey={`schedule-actions:${schedule.id}:${schedule.revision}`}
        resourceName={`${schedule.name}执行 / 补跑参数`}
        shouldBlockNavigation={({ currentLocation, nextLocation }) =>
          currentLocation.pathname !== nextLocation.pathname
        }
      />
      <section hidden={view !== "overview"}>
        <Panel title="计划配置">
          <MetadataList
            items={[
              {
                label: "目标",
                value: scheduleTargetLabels[schedule.target_kind],
              },
              { label: "状态", value: schedule.enabled ? "已启用" : "已暂停" },
              {
                label: "时间",
                value:
                  schedule.cron_expression ??
                  formatInterval(schedule.interval_seconds),
              },
              {
                label: "版本策略",
                value:
                  schedule.version_mode === "fixed"
                    ? "固定版本"
                    : "运行时固定当前发布版本",
              },
              { label: "运行时限", value: `${schedule.timeout_seconds} 秒` },
              { label: "最大尝试", value: schedule.max_attempts },
              { label: "下次运行", value: schedule.next_run_at ?? "未安排" },
            ]}
          />
          <Disclosure title="目标与窗口参数">
            <JsonView value={schedule.parameters} />
          </Disclosure>
        </Panel>
      </section>
      {(historyVisited || view === "history") && (
        <section hidden={view !== "history"}>
          <ScheduleHistory
            key={schedule.id}
            scheduleId={schedule.id}
            name={schedule.name}
            onClose={() => {
              const search = new URLSearchParams(location.search);
              search.delete("view");
              navigate({
                pathname: location.pathname,
                search: search.toString(),
              });
            }}
          />
        </section>
      )}
    </TaskPage>
  );
}
