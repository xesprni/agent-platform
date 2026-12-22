/** 计划短操作固定对象与修订；触发重试保留幂等键，写入成功后只重读。 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { z } from "zod";
import { Play } from "lucide-react";
import { api, ApiError, errorMessage } from "../../api/client";
import { ActionMenu, type ActionMenuItem } from "../../components/ActionMenu";
import { FormDialog } from "../../components/overlay/FormDialog";
import {
  ConfirmationDialog,
  Field,
  Feedback,
  JsonView,
  MetadataList,
  Button,
  Input,
} from "../../components/ui";
import { reloadConfirmedState, useMutation } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { localDateTimeToUtc, LocalDateTimeFormat } from "./localDateTime";
import type { Schedule } from "./types";
interface ScheduleActionsProps {
  schedule: Schedule;
  reload: () => Promise<void>;
  onDirtyChange?: (dirty: boolean) => void;
  menuItems?: readonly ActionMenuItem[];
  renderControls?: (controls: {
    toggle: ReactNode;
    menu: ReactNode;
  }) => ReactNode;
}
export function ScheduleActions({
  schedule,
  reload,
  onDirtyChange,
  menuItems = [],
  renderControls,
}: ScheduleActionsProps) {
  const { can, user } = useAuth();
  const [action, setAction] = useState<"state" | "trigger" | null>(null);
  const [windowStart, setWindowStart] = useState("");
  const [windowEnd, setWindowEnd] = useState("");
  const [reason, setReason] = useState("");
  const [result, setResult] = useState<unknown>();
  const [committed, setCommitted] = useState(false);
  const key = useRef(crypto.randomUUID());
  const stateSubmitted = useRef(false);
  const stateUnknown = useRef(false);
  const [statePending, setStatePending] = useState(false);
  const contextKey = `${user?.tenant_id}:${user?.id}:${schedule.id}:${schedule.revision}:${can("edit")}:${can("execute")}`;
  const currentContext = useRef(contextKey);
  currentContext.current = contextKey;
  const mutation = useMutation();
  const dirty =
    action === "trigger" &&
    can("execute") &&
    !committed &&
    !!(windowStart || windowEnd || reason);
  const dirtyCallback = useRef(onDirtyChange);
  dirtyCallback.current = onDirtyChange;
  useEffect(() => {
    dirtyCallback.current?.(dirty);
  }, [dirty]);
  useEffect(
    () => () => {
      dirtyCallback.current?.(false);
    },
    [],
  );
  const open = (next: "state" | "trigger") => {
    key.current = crypto.randomUUID();
    stateSubmitted.current = false;
    stateUnknown.current = false;
    setWindowStart("");
    setWindowEnd("");
    setReason("");
    setResult(undefined);
    setCommitted(false);
    setAction(next);
  };
  const toggle = (
    <Button
      data-action-tone={schedule.enabled ? "warning" : "success"}
      aria-label={`${schedule.enabled ? "停止" : "启用"} ${schedule.name}`}
      disabled={!can("edit") || action !== null}
      loading={statePending}
      onClick={() => open("state")}
    >
      {schedule.enabled ? "停止" : "启用"}
    </Button>
  );
  const menu = (can("execute") || menuItems.length > 0) && (
    <ActionMenu
      label={renderControls ? "更多" : "更多操作"}
      triggerVariant={renderControls ? "label" : "icon"}
      contextLabel={schedule.name}
      items={[
        ...menuItems,
        ...(can("execute")
          ? [
              {
                id: "trigger",
                label: "立即执行 / 补跑",
                icon: <Play size={16} />,
                group: "execute",
                onSelect: () => open("trigger"),
              },
            ]
          : []),
      ]}
    />
  );
  return (
    <>
      {renderControls ? (
        renderControls({ toggle, menu })
      ) : (
        <div className="schedule-state-actions">
          {toggle}
          {menu}
        </div>
      )}
      <ConfirmationDialog
        open={action === "state" && can("edit")}
        contextKey={contextKey}
        title={`${schedule.enabled ? "暂停" : "恢复"}计划`}
        confirmLabel={`确认${schedule.enabled ? "暂停" : "恢复"}`}
        description="仅改变后续调度；已创建的运行不会因暂停撤销。此接口没有修订并发校验，完成后重新读取权威状态。"
        onClose={() => setAction(null)}
        onConfirm={async () => {
          if (!can("edit")) throw new Error("当前身份无管理计划的权限。");
          if (stateUnknown.current)
            throw new Error(
              "上次启停结果未知，本次不会重发。请关闭并刷新计划核对状态。",
            );
          if (!stateSubmitted.current) {
            setStatePending(true);
            try {
              await api.request(
                `/schedules/${encodeURIComponent(schedule.id)}/${schedule.enabled ? "pause" : "resume"}`,
                z.unknown(),
                { method: "POST" },
              );
              stateSubmitted.current = true;
            } catch (cause) {
              if (!(cause instanceof ApiError) || cause.status >= 500) {
                stateUnknown.current = true;
                throw new Error(
                  `启停结果未知，请关闭并刷新计划核对；本次不会重发。${errorMessage(cause)}`,
                );
              }
              throw cause;
            } finally {
              setStatePending(false);
            }
          }
          await reloadConfirmedState(reload);
        }}
      >
        <MetadataList
          items={[
            { label: "计划", value: schedule.name },
            { label: "修订", value: `r${schedule.revision}` },
          ]}
        />
      </ConfirmationDialog>
      <FormDialog
        open={action === "trigger" && can("execute")}
        contextKey={contextKey}
        title="立即执行 / 补跑"
        description={`${schedule.name} · r${schedule.revision} · ${schedule.timezone}`}
        onClose={() => setAction(null)}
        pending={mutation.pending}
        dirty={dirty}
        footer={
          <Button
            form="schedule-trigger"
            type="submit"
            variant="primary"
            disabled={mutation.pending || !can("execute")}
          >
            {committed ? "重新读取执行状态" : "创建独立运行"}
          </Button>
        }
      >
        <form
          id="schedule-trigger"
          className="form-stack"
          onSubmit={(event) => {
            event.preventDefault();
            if (!can("execute") || mutation.pending) return;
            const submittedContext = contextKey;
            void mutation.run(async () => {
              if (!committed) {
                const windowStartUtc = localDateTimeToUtc(
                  windowStart,
                  "窗口起点",
                );
                const windowEndUtc = localDateTimeToUtc(windowEnd, "窗口终点");
                if (
                  windowStartUtc &&
                  windowEndUtc &&
                  windowStartUtc >= windowEndUtc
                )
                  throw new Error("窗口终点必须晚于窗口起点。");
                const receipt = await api.request(
                  `/schedules/${encodeURIComponent(schedule.id)}/trigger`,
                  z.unknown(),
                  {
                    method: "POST",
                    body: {
                      idempotency_key: key.current,
                      ...(windowStartUtc
                        ? { window_start: windowStartUtc }
                        : {}),
                      ...(windowEndUtc ? { window_end: windowEndUtc } : {}),
                      reason,
                    },
                  },
                );
                if (currentContext.current !== submittedContext) return;
                setResult(receipt);
                setCommitted(true);
              }
              await reloadConfirmedState(reload);
            });
          }}
        >
          <fieldset
            disabled={mutation.pending || committed}
            className="form-stack"
          >
            <Field
              label="窗口起点（可选，本地时间）"
              hint="按当前浏览器本地时区解释，提交时转为 UTC；格式 YYYY-MM-DD HH:mm，可精确到秒。"
            >
              <Input
                data-dialog-initial
                type="text"
                placeholder={LocalDateTimeFormat.example}
                autoComplete="off"
                value={windowStart}
                onChange={(event) => {
                  setWindowStart(event.target.value);
                  key.current = crypto.randomUUID();
                }}
              />
            </Field>
            <Field
              label="窗口终点（可选，本地时间）"
              hint="例如 2026-10-26 10:30；不是计划配置的时区。"
            >
              <Input
                type="text"
                placeholder={LocalDateTimeFormat.example}
                autoComplete="off"
                value={windowEnd}
                onChange={(event) => {
                  setWindowEnd(event.target.value);
                  key.current = crypto.randomUUID();
                }}
              />
            </Field>
            <Field label="执行 / 补跑原因">
              <Input
                required
                value={reason}
                onChange={(event) => {
                  setReason(event.target.value);
                  key.current = crypto.randomUUID();
                }}
              />
            </Field>
          </fieldset>
        </form>
        {committed && (
          <p role="status">
            执行请求已提交；再次操作只重新读取状态。新执行请关闭后重新打开。
          </p>
        )}
        {result !== undefined && <JsonView value={result} />}
        <Feedback error={mutation.error} notice={mutation.notice} />
      </FormDialog>
    </>
  );
}
