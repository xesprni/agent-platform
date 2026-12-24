import { useDebugMode, DebugOnly, TraceId } from "../../components/DebugMode";
/** 安全审计只读取脱敏事件；匿名登录尝试不伪造已认证主体。 */
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  PageHeader,
  Panel,
  Field,
  Input,
  Select,
  Button,
  DataTable,
  DateTimeRangePicker,
} from "../../components/ui";
import {
  isoToLocalDateTime,
  localDateTimeToUtc,
} from "../../components/date-time/localDateTime";
import {
  PermissionBoundary,
  useDirectory,
  DirectoryState,
  DirectoryPagination,
  localTime,
} from "../management/shared";
import { eventSchema } from "./contracts";
import { SecurityAuditLabels } from "./auditLabels";
export function SecurityAuditPage() {
  return (
    <PermissionBoundary permission="security.audit.read">
      <Directory />
    </PermissionBoundary>
  );
}
function Directory() {
  const { enabled } = useDebugMode();
  const [params, setParams] = useSearchParams();
  const [action, setAction] = useState(params.get("action") ?? "");
  const [outcome, setOutcome] = useState(params.get("outcome") ?? "");
  const [actorId, setActorId] = useState(params.get("actor_id") ?? "");
  const [applicationId, setApplicationId] = useState(
    params.get("application_id") ?? "",
  );
  const [traceId, setTraceId] = useState(params.get("trace_id") ?? "");
  const readTime = (key: string) => {
    try {
      return isoToLocalDateTime(params.get(key) ?? "");
    } catch {
      return "";
    }
  };
  const [range, setRange] = useState({
    start: readTime("created_from"),
    end: readTime("created_to"),
  });
  const [timeError, setTimeError] = useState("");
  const filter = new URLSearchParams();
  for (const key of [
    "action",
    "outcome",
    ...(enabled ? ["actor_id", "application_id", "trace_id"] : []),
    "created_from",
    "created_to",
  ])
    if (params.get(key)) filter.set(key, params.get(key) ?? "");
  const query = useDirectory("/security/events", eventSchema, `&${filter}`);
  return (
    <div className="management-content">
      <PageHeader
        title="安全审计"
        description="分页查看登录、安全变更与鉴权拒绝。"
      />
      <Panel>
        <form
          className="management-filters filter-bar list-filters"
          onSubmit={(event) => {
            event.preventDefault();
            let start = "",
              end = "";
            try {
              start =
                range.start === readTime("created_from")
                  ? (params.get("created_from") ?? "")
                  : (localDateTimeToUtc(range.start, "发生开始时间") ?? "");
              end =
                range.end === readTime("created_to")
                  ? (params.get("created_to") ?? "")
                  : (localDateTimeToUtc(range.end, "发生结束时间") ?? "");
              if (start && end && Date.parse(start) > Date.parse(end))
                throw new Error("开始时间不能晚于结束时间。");
              setTimeError("");
            } catch (cause) {
              setTimeError(
                cause instanceof Error ? cause.message : "时间范围无效。",
              );
              return;
            }
            const next = new URLSearchParams(params);
            next.delete("page");
            if (action) next.set("action", action);
            else next.delete("action");
            if (outcome) next.set("outcome", outcome);
            else next.delete("outcome");
            for (const [key, value] of Object.entries({
              actor_id: actorId,
              application_id: applicationId,
              trace_id: traceId,
              created_from: start,
              created_to: end,
            })) {
              if (value && (enabled || key.startsWith("created_")))
                next.set(key, value);
              else next.delete(key);
            }
            setParams(next);
          }}
        >
          <Field label="操作">
            <Select
              value={action}
              onChange={(event) => setAction(event.target.value)}
            >
              <option value="">全部操作</option>
              {action && !SecurityAuditLabels.actions[action] && (
                <option value={action}>其他操作（历史筛选）</option>
              )}
              {Object.entries(SecurityAuditLabels.actions).map(
                ([code, label]) => (
                  <option key={code} value={code}>
                    {label}
                  </option>
                ),
              )}
            </Select>
          </Field>
          <DebugOnly>
            <Field label="主体账号 UUID">
              <Input
                value={actorId}
                onChange={(e) => setActorId(e.target.value)}
              />
            </Field>
            <Field label="应用 UUID">
              <Input
                value={applicationId}
                onChange={(e) => setApplicationId(e.target.value)}
              />
            </Field>
            <Field label="Trace ID">
              <Input
                value={traceId}
                onChange={(e) => setTraceId(e.target.value)}
              />
            </Field>
          </DebugOnly>
          <Field label="发生时间（本地时间）" error={timeError}>
            <DateTimeRangePicker value={range} onChange={setRange} />
          </Field>
          <Field label="结果">
            <Select
              value={outcome}
              onChange={(e) => setOutcome(e.target.value)}
            >
              <option value="">全部</option>
              {outcome && !SecurityAuditLabels.outcomes[outcome] && (
                <option value={outcome}>其他结果（历史筛选）</option>
              )}
              {Object.entries(SecurityAuditLabels.outcomes).map(
                ([code, label]) => (
                  <option key={code} value={code}>
                    {label}
                  </option>
                ),
              )}
            </Select>
          </Field>
          <div className="list-filters__actions">
            <Button type="submit">应用筛选</Button>
            <Button onClick={query.reload}>刷新</Button>
          </div>
        </form>
        <DirectoryState query={query} />
        {query.data && (
          <DataTable label="脱敏安全事件">
            <thead>
              <tr>
                <th>时间</th>
                <th>主体</th>
                <th>动作</th>
                <th>结果</th>
                <DebugOnly>
                  <th>对象 / Trace</th>
                </DebugOnly>
              </tr>
            </thead>
            <tbody>
              {query.data.items.map((event) => (
                <tr key={event.id}>
                  <td>{localTime(event.created_at)}</td>
                  <td>
                    {event.actor_id
                      ? (event.actor_name ??
                        (enabled ? event.actor_id : "已登录成员"))
                      : "未认证尝试"}
                    {enabled && event.application_id && (
                      <p>应用：{event.application_id}</p>
                    )}
                  </td>
                  <td>{SecurityAuditLabels.action(event.action)}</td>
                  <td>{SecurityAuditLabels.outcome(event.outcome)}</td>
                  <DebugOnly>
                    <td>
                      {event.resource_id ?? "—"}
                      <p>
                        <TraceId value={event.trace_id} />
                      </p>
                    </td>
                  </DebugOnly>
                </tr>
              ))}
            </tbody>
          </DataTable>
        )}
        <DirectoryPagination query={query} />
      </Panel>
    </div>
  );
}
